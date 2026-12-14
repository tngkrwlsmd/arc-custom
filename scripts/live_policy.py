"""Classify only proven external provisioning rate limits; fail closed otherwise."""
import re

CLOUDFLARE = "CloudflareTunnelIntegrationTest"
NGROK = "NgrokTunnelIntegrationTest"
RATE_LIMIT = "cloudflare_quick_tunnel_http_429"
PROVISIONING_429 = re.compile(
    r"^cloudflared: quick tunnel provisioning failed with status 429(?:[:\s]|$)", re.M | re.I
)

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
            output = cf_suite.findtext("system-out") or ""
            if msg.startswith("org.opentest4j.AssertionFailedError: Tunnel startup failed: Error(message=Cloudflare HTTP 429:") and PROVISIONING_429.search(output):
                return dict(status="external_unavailable", reason=RATE_LIMIT, **counts)
    raise ValueError("Live test failed for a reason not proven to be an external provisioning rate limit")

def verify_live(receipt):
    counts = {k: receipt.get(k) for k in ("tests", "passed", "skipped", "failures")}
    if any(type(v) is not int or v < 0 for v in counts.values()):
        raise ValueError("Invalid live test counts")
    if counts["tests"] != 2 or counts["passed"] + counts["skipped"] + counts["failures"] != 2:
        raise ValueError("Incomplete live test receipt")
    status = receipt.get("status")
    if status == "passed" and counts["failures"] == 0 and counts["passed"] >= 1:
        return dict(scope="external", status=status, **counts)
    if (status == "external_unavailable" and receipt.get("reason") == RATE_LIMIT
            and counts["failures"] == 1):
        return dict(scope="external", status=status, reason=RATE_LIMIT, **counts)
    raise ValueError("Unacceptable live test receipt")
