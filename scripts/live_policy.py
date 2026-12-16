"""Classify independently proven provider provisioning outages; fail closed otherwise."""
import re

CLOUDFLARE = "CloudflareTunnelIntegrationTest"
NGROK = "NgrokTunnelIntegrationTest"
RATE_LIMIT = "cloudflare_quick_tunnel_http_429"
DNS_UNPUBLISHED = "cloudflare_quick_tunnel_dns_unpublished"
PROVISIONING_429 = re.compile(
    r"^cloudflared: quick tunnel provisioning failed with status 429(?:[:\s]|$)", re.M | re.I
)


DNS_HOST = r"[a-z0-9-]+\.trycloudflare\.com"
DNS_PROOF = re.compile(
    rf"^Quick Tunnel DNS publication proof allocation=([12]) host=({DNS_HOST}) cloudflare=3 google=3 control=ok$",
    re.M,
)
DNS_FAILURE = re.compile(
    rf"^[\w.]+\.CloudflareTunnelIntegrationTest\$UnpublishedTunnelDns: Failed to fetch tunnel URL after 6 attempts: ({DNS_HOST}) \(the DNS name of the tunnel never resolved\)$"
)

def proven_unpublished_dns(message, output):
    failure = DNS_FAILURE.fullmatch(message)
    proofs = list(DNS_PROOF.finditer(output))
    if not failure or len(proofs) != 2:
        return False
    if [p.group(1) for p in proofs] != ["1", "2"]:
        return False
    hosts = [p.group(2) for p in proofs]
    if hosts[0] == hosts[1] or hosts[1] != failure.group(1):
        return False
    start = 0
    for index, proof in enumerate(proofs, 1):
        before = output[start:proof.start()]
        if not re.search(r'"message"\s*:\s*"Registered tunnel connection"', before):
            return False
        if "Your quick Tunnel has been created!" not in before:
            return False
        if len(re.findall(r"^Independent DNS/HTTPS check failed: curl exit 6$", before, re.M)) != 6:
            return False
        if not re.search(
            rf"^Quick Tunnel DNS unavailable on allocation {index}: Failed to fetch tunnel URL after 6 attempts: {re.escape(hosts[index-1])} \(the DNS name of the tunnel never resolved\)$",
            before, re.M,
        ):
            return False
        limit = proofs[index].start() if index < len(proofs) else len(output)
        stopped = re.search(rf"^Quick Tunnel allocation stopped={index}$", output[proof.end():limit], re.M)
        if not stopped:
            return False
        start = proof.end() + stopped.end()
    return True


def classify(suites, exit_code):
    cases = [(suite, c) for suite in suites for c in suite.findall("testcase")]
    names = [c.get("classname", "").rsplit(".", 1)[-1] for _, c in cases]
    if sorted(names) != sorted([CLOUDFLARE, NGROK]):
        raise ValueError("Incomplete or unexpected live test coverage")
    failed = [(s, c) for s, c in cases if c.find("failure") is not None or c.find("error") is not None]
    skipped = [c for _, c in cases if c.find("skipped") is not None]
    counts = dict(tests=len(cases), passed=len(cases)-len(failed)-len(skipped),
                  failures=len(failed), skipped=len(skipped))
    cf_suite, cf_case = next((s, c) for s, c in cases if c.get("classname", "").endswith("." + CLOUDFLARE))
    if exit_code == 0 and not failed and cf_case.find("skipped") is None:
        return dict(status="passed", **counts)
    if exit_code == 1 and len(failed) == 1 and failed[0][1] is cf_case:
        failure = cf_case.find("failure")
        if failure is not None and cf_case.find("error") is None and cf_case.find("skipped") is None:
            msg = failure.get("message", "")
            output = "\n".join(cf_suite.findtext(name) or "" for name in ("system-out", "system-err"))
            if msg.startswith("org.opentest4j.AssertionFailedError: Tunnel startup failed: Error(message=Cloudflare HTTP 429:") and PROVISIONING_429.search(output):
                return dict(status="external_unavailable", reason=RATE_LIMIT, **counts)
            if proven_unpublished_dns(msg, output):
                return dict(status="external_unavailable", reason=DNS_UNPUBLISHED, **counts)
    raise ValueError("Live test failed for a reason not proven to be an external provisioning outage")

def verify_live(receipt):
    counts = {k: receipt.get(k) for k in ("tests", "passed", "skipped", "failures")}
    if any(type(v) is not int or v < 0 for v in counts.values()):
        raise ValueError("Invalid live test counts")
    if counts["tests"] != 2 or counts["passed"] + counts["skipped"] + counts["failures"] != 2:
        raise ValueError("Incomplete live test receipt")
    status = receipt.get("status")
    if status == "passed" and counts["failures"] == 0 and counts["passed"] >= 1:
        return dict(scope="external", status=status, **counts)
    if (status == "external_unavailable" and receipt.get("reason") in (RATE_LIMIT, DNS_UNPUBLISHED)
            and counts["failures"] == 1):
        return dict(scope="external", status=status, reason=receipt["reason"], **counts)
    raise ValueError("Unacceptable live test receipt")
