"""Verify, sign, and publish one public release. Signing credentials are never printed."""
import hashlib,json,os,re,shutil,subprocess,tempfile
from pathlib import Path
from sdk import install
from live_policy import verify_live
from finish_release import require_public
ROOT=Path(__file__).resolve().parents[1]
EXPECTED="e503c0e6f78cab80a1e0e88a09cf54c2ff25903a7ebe94070bebc94dd9513b87"
REPO="tngkrwlsmd/arc-custom"
def run(args,capture=False,env=None):
    if env is None:env={k:v for k,v in os.environ.items() if k not in ('ARC_KEYSTORE_B64','ARC_KEY_PASS')}
    return subprocess.run([str(a) for a in args],check=True,text=True,stdout=subprocess.PIPE if capture else None,env=env).stdout
def sha(p):
    with p.open("rb") as f:return hashlib.file_digest(f,"sha256").hexdigest()
def main():
    import base64
    data=json.loads((ROOT/"out/build.json").read_text())
    tag=data["tag"]
    if data.get("customCommit")!=os.environ["GITHUB_SHA"]:
        raise ValueError("Custom source commit mismatch")
    patches={"customPatchSha256":"reverse-integration.patch", "ciPatchSha256":"ci-tests.patch",
             "accessibilityPatchSha256":"accessibility-control.patch", "navigationPatchSha256":"navigation-verification.patch",
             "hostNavigationPatchSha256":"host-navigation-sync.patch", "portableRegressionPatchSha256":"portable-regression.patch",
             "updateNotificationPatchSha256":"update-install-notification.patch","privacyModelPatchSha256":"privacy-model-migration.patch",
             "modelManagementPatchSha256":"model-management-sync.patch"}
    for field, name in patches.items():
        if data.get(field)!=sha(ROOT/"patches"/name):
            raise ValueError("Patch checksum mismatch: "+name)
    fields=("tag","upstreamTag","sourceCommit","upstreamSha256","customCommit",
            *patches,"versionCode","versionName","package")
    if data.get("upstreamTag")=="v1.14.0":
        if not re.fullmatch(r"[a-f0-9]{64}",data.get("migrationCandidateSha256","")):
            raise ValueError("Missing verified v1.14 migration candidate digest")
        expected_scripts={p.name:sha(p) for p in sorted((ROOT/"migration").glob("*.py"))}
        if not expected_scripts or data.get("migrationScriptsSha256")!=expected_scripts:
            raise ValueError("Migration scripts checksum mismatch")
        fields+=("migrationCandidateSha256","migrationScriptsSha256")
    def verify_receipt(path,scope):
        receipt=json.loads(path.read_text(encoding="utf8"))
        if any(receipt.get(k)!=data.get(k) for k in fields):
            raise ValueError("Test receipt provenance mismatch: "+scope)
        if receipt.get("scope")!=scope:
            raise ValueError("Test receipt scope mismatch: "+scope)
        if scope=="external":
            return verify_live(receipt)
        if receipt.get("failures")!=0 or receipt.get("passed",0)<=0:
            raise ValueError("Required test receipt invalid")
        if scope=="required" and (receipt["skipped"]!=0 or receipt["tests"]!=receipt["passed"]):
            raise ValueError("Required tests incomplete")
        return {k:receipt[k] for k in ("scope","tests","passed","skipped","failures")}
    data["requiredTests"]=verify_receipt(ROOT/"verified-tests/test.json","required")
    if os.environ["REQUIRE_LIVE"]=="true":
        data["liveTests"]=verify_receipt(ROOT/"verified-live/test.json","external")
    elif os.environ["REQUIRE_LIVE"]=="false":
        data["liveTests"]={"status":"independent","reason":"upstream and tunnel implementation unchanged; live test is a separate run"}
    else:
        raise ValueError("Missing live-test gate decision")
    if data["versionCode"]<=20012688:
        raise ValueError("APK cannot update existing local releases")

    if not re.fullmatch(r"v\d+\.\d+\.\d+(?:\.\d+)?",tag) or tag!=os.environ["RELEASE_TAG"]:raise ValueError("Release tag mismatch")
    if os.environ["GITHUB_REPOSITORY"]!=REPO:raise ValueError("Unexpected repository")
    safe_env={k:v for k,v in os.environ.items() if k not in ("ARC_KEYSTORE_B64","ARC_KEY_PASS")}
    require_public(safe_env)
    unsigned=ROOT/"out/unsigned.apk"
    if sha(unsigned)!=data["unsignedSha256"]:raise ValueError("Artifact hash mismatch")
    bt=data["buildTools"]
    if not re.fullmatch(r"\d+\.0\.0",bt):raise ValueError("Unexpected SDK tools")
    install(f"build-tools;{bt}")
    tools=Path(os.environ["ANDROID_HOME"])/"build-tools"/bt
    final=ROOT/"out"/f"arc-{tag}-foss-ko-{data['versionCode']}.apk"
    with tempfile.TemporaryDirectory(dir=os.environ["RUNNER_TEMP"],prefix="arc-sign-") as d:
        key=Path(d)/"signing.p12"
        key.write_bytes(base64.b64decode(os.environ["ARC_KEYSTORE_B64"].strip(),validate=True))
        key.chmod(0o600)
        aligned=Path(d)/"aligned.apk"
        env=dict(os.environ)
        env.pop("ARC_KEYSTORE_B64",None)
        env.pop("GH_TOKEN",None)
        env["ARC_KEY_PASS"]=env["ARC_KEY_PASS"].strip()
        run([tools/"zipalign","-P","16","-f","4",unsigned,aligned])
        run([tools/"apksigner","sign","--ks",key,"--ks-key-alias","arc-ko-test","--ks-pass","env:ARC_KEY_PASS","--key-pass","env:ARC_KEY_PASS","--out",final,aligned],env=env)
    env=dict(os.environ)
    env.pop("ARC_KEYSTORE_B64",None);env.pop("ARC_KEY_PASS",None)
    cert=run([tools/"apksigner","verify","--verbose","--print-certs",final],True,env)
    if EXPECTED not in cert.lower():raise ValueError("Signing certificate mismatch")
    run([tools/"zipalign","-c","-P","16","4",final],env=env)
    b=run([tools/"aapt2","dump","badging",final],True,env)
    if f"name='{data['package']}' versionCode='{data['versionCode']}' versionName='{data['versionName']}'" not in b:raise ValueError("Signed APK identity mismatch")
    data["sha256"]=sha(final);data["signerSha256"]=EXPECTED
    metadata=ROOT/"out/release.json"
    metadata.write_text(json.dumps(data,indent=2)+"\n")
    sha_file=ROOT/"out/SHA256SUMS.txt"
    sha_file.write_text(f"{data['sha256']}  {final.name}\n")
    # Draft first: a failed upload never makes an incomplete release available.
    notes=f"Upstream {data.get('upstreamTag',tag)} ({data['sourceCommit']}). Korean resources and MuMu display patch. Signed with the existing KO certificate. Required JVM tests, APK identity and integrity checks passed. Live tunnel test policy and results are recorded in release.json. MuMu and physical-phone runtime tests are not performed by CI. Source and patch scripts: https://github.com/{REPO}/tree/{os.environ['GITHUB_SHA']} ."
    if data["liveTests"].get("status")=="external_unavailable":
        reason = {"cloudflare_quick_tunnel_http_429": "external HTTP 429 provisioning limit",
                  "cloudflare_quick_tunnel_dns_unpublished": "two independently confirmed unpublished Quick Tunnel DNS names"}[data["liveTests"]["reason"]]
        notes += f"\n\nLive Cloudflare Quick Tunnel was NOT verified: {reason}. Required tests passed; no claim of successful external connectivity."
    require_public(env)
    run(["gh","release","create",tag,"--repo",REPO,"--draft","--target",os.environ["GITHUB_SHA"],"--title",f"ARC KO {tag}","--notes",notes],env=env)
    run(["gh","release","upload",tag,final,metadata,sha_file,"--repo",REPO],env=env)
    raw=run(["gh","release","view",tag,"--repo",REPO,"--json","assets,isDraft"],True,env)
    check=json.loads(raw)
    if not check["isDraft"] or {a["name"] for a in check["assets"]}!={final.name,metadata.name,sha_file.name}:raise ValueError("Draft assets incomplete")
    from finish_release import find_draft, finish
    draft=find_draft(tag,os.environ["GITHUB_SHA"],env)
    expected={p.name:"sha256:"+sha(p) for p in (final,metadata,sha_file)}
    finish(draft,expected,env)
if __name__=="__main__":main()
