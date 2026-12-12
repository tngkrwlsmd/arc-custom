"""Manual recovery of a complete signed draft from a previous successful build.
No signing secrets needed; incomplete or invalid drafts are never published.
"""
import hashlib,json,os,re,subprocess,tempfile
from pathlib import Path
from finish_release import find_draft,finish,api,REPO
from sdk import install
EXPECTED="e503c0e6f78cab80a1e0e88a09cf54c2ff25903a7ebe94070bebc94dd9513b87"
PACKAGE="com.danielealbano.androidremotecontrolmcp.ko"
def sha(p):
    with p.open("rb") as f:return hashlib.file_digest(f,"sha256").hexdigest()
def main():
    env={k:v for k,v in os.environ.items() if k not in ("ARC_KEYSTORE_B64","ARC_KEY_PASS")}
    tag=env["RELEASE_TAG"]
    if env["GITHUB_REPOSITORY"]!=REPO or not re.fullmatch(r"v\d+\.\d+\.\d+(?:\.\d+)?",tag):raise ValueError("Unexpected recovery target")
    rid=int(env["DRAFT_ID"])
    draft=api(f"repos/{REPO}/releases/{rid}",env)
    if draft["tag_name"]!=tag or not draft["draft"] or draft["prerelease"]:raise ValueError("Draft identity mismatch")
    commit=draft["target_commitish"]
    if not re.fullmatch(r"[a-f0-9]{40}",commit):raise ValueError("Draft source commit missing")
    draft=find_draft(tag,commit,env)
    if draft["id"]!=rid:raise ValueError("Draft ID changed")
    subprocess.run(["git","merge-base","--is-ancestor",commit,"HEAD"],check=True,env=env)
    with tempfile.TemporaryDirectory(dir=env["RUNNER_TEMP"],prefix="arc-recover-") as d:
        dest=Path(d)
        assets=api(f"repos/{REPO}/releases/{rid}/assets",env)
        names={a["name"] for a in assets}
        if len(assets)!=3 or not {"release.json","SHA256SUMS.txt"}.issubset(names):raise ValueError("Draft incomplete")
        apk_names=[n for n in names if re.fullmatch(r"arc-v\d+\.\d+\.\d+(?:\.\d+)?-foss-ko-\d+\.apk",n)]
        if len(apk_names)!=1:raise ValueError("Unexpected APK name")
        for a in assets:
            if a["name"] not in ("release.json","SHA256SUMS.txt",apk_names[0]) or a["state"]!="uploaded":raise ValueError("Unexpected asset")
            p=dest/a["name"]
            with p.open("wb") as f:
                subprocess.run(["gh","api","-H","Accept: application/octet-stream",f"repos/{REPO}/releases/assets/{a['id']}"],check=True,stdout=f,env=env)
            if a["digest"]!="sha256:"+sha(p):raise ValueError("Downloaded draft digest mismatch")
        data=json.loads((dest/"release.json").read_text())
        apk=dest/apk_names[0]
        version=tag[1:]
        code=data["versionCode"]
        if type(code) is not int or code<=20012671 or data["tag"]!=tag or data["versionName"]!=version or data["package"]!=PACKAGE or data["sha256"]!=sha(apk) or data["signerSha256"]!=EXPECTED or apk.name!=f"arc-{tag}-foss-ko-{code}.apk":
            raise ValueError("Draft APK metadata mismatch")
        if (dest/"SHA256SUMS.txt").read_text().strip()!=f"{sha(apk)}  {apk.name}":raise ValueError("SHA256SUMS mismatch")
        bt=data["buildTools"]
        if not re.fullmatch(r"\d+\.0\.0",bt):raise ValueError("Invalid build-tools")
        install(f"build-tools;{bt}")
        tools=Path(env["ANDROID_HOME"])/"build-tools"/bt
        cert=subprocess.check_output([str(tools/"apksigner"),"verify","--verbose","--print-certs",str(apk)],text=True,env=env)
        if EXPECTED not in cert.lower():raise ValueError("Signing certificate mismatch")
        subprocess.run([str(tools/"zipalign"),"-c","-P","16","4",str(apk)],check=True,env=env)
        b=subprocess.check_output([str(tools/"aapt2"),"dump","badging",str(apk)],text=True,env=env)
        if f"name='{PACKAGE}' versionCode='{code}' versionName='{version}'" not in b or "application-label-ko:'Android Remote Control MCP (KO)'" not in b:raise ValueError("APK identity or Korean label mismatch")
        expected={p.name:"sha256:"+sha(p) for p in dest.iterdir()}
        finish(draft,expected,env)
if __name__=="__main__":main()
