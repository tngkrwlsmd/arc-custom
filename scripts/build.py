"""Build ARC FOSS from a verified upstream release on a GitHub-hosted Linux runner."""
import hashlib, json, os, re, shutil, subprocess, sys, time, urllib.error, urllib.request, zipfile
import xml.etree.ElementTree as ET
from live_policy import classify
from pathlib import Path
from sdk import install

ROOT=Path(__file__).resolve().parents[1]
UPSTREAM="danielealbano/android-remote-control-mcp"
PACKAGE="com.danielealbano.androidremotecontrolmcp.ko"
# Local signed releases through 1.13.0.16 used codes through 20012688.
# The 1.13.0.17 release must match the verified local build (20012689).
LAST_LOCAL_VERSION_CODE=20012688

def next_version_code(upstream, previous):
    code=max(int(upstream)+2,int(previous)+1,LAST_LOCAL_VERSION_CODE+1)
    if not 0 < code <= 2100000000:
        raise ValueError("Android versionCode outside supported range")
    return code

def run(args,cwd=None,capture=False):
    return subprocess.run([str(a) for a in args],cwd=cwd,check=True,text=True,
                          stdout=subprocess.PIPE if capture else None).stdout
def digest(p):
    with p.open("rb") as f:return hashlib.file_digest(f,"sha256").hexdigest()
def download(url,dest,sha=None):
    """Retry transient transport failures, but never accept an unverified asset."""
    if not url.startswith("https://"):raise ValueError("HTTPS required")
    dest=Path(dest)
    partial=dest.with_name(dest.name+".part")
    try:
        for attempt in range(4):
            delay=10*(2**attempt)
            try:
                with urllib.request.urlopen(url,timeout=120) as inp,partial.open("wb") as out:
                    shutil.copyfileobj(inp,out)
            except urllib.error.HTTPError as exc:
                status=exc.code
                retry_after=exc.headers.get("Retry-After","") if exc.headers else ""
                exc.close()
                if status not in (408,429,500,502,503,504) or attempt==3:raise
                if retry_after.isascii() and retry_after.isdecimal():
                    delay=max(delay,int(retry_after))
                # A long server-mandated delay is a failed build, not a reason to
                # retry early or to silently drop dependency verification.
                if delay>120:raise
                print(f"Transient HTTP {status}; retrying download in {delay}s",flush=True)
            except (urllib.error.URLError,TimeoutError,ConnectionError):
                if attempt==3:raise
                print(f"Transient download connection failure; retrying in {delay}s",flush=True)
            else:
                if sha and digest(partial)!=sha:raise ValueError("Upstream checksum mismatch")
                partial.replace(dest)
                return
            partial.unlink(missing_ok=True)
            time.sleep(delay)
    finally:
        partial.unlink(missing_ok=True)
# SHA-256 from the Apache Camel Quarkus 3.16.0 release SBOM; its SHA-1
# also matches the Wikimedia Maven Central mirror. Review any new version
# explicitly rather than trusting a checksum downloaded with the binary.
SLF4J_SHA256={"2.0.6":"2f2a92d410b268139d7d63b75ed25e21995cfe4100c19bf23577cfdbc8077bda"}
MAVEN_CENTRAL_ENDPOINTS=(
    "https://maven-central.storage-download.googleapis.com/maven2",
    "https://repo.maven.apache.org/maven2",
    "https://repo1.maven.org/maven2",
)

def resolve_slf4j(version,dest):
    """Use a verified existing JAR, or fetch exact pinned bytes via HTTPS."""
    expected=SLF4J_SHA256.get(version)
    if expected is None:
        raise ValueError("Unreviewed SLF4J version: "+version)
    dest=Path(dest)
    name=f"slf4j-api-{version}.jar"
    if dest.name!=name:
        raise ValueError("Unexpected SLF4J destination")
    coordinate=f"org/slf4j/slf4j-api/{version}/{name}"
    gradle_home=Path(os.environ.get("GRADLE_USER_HOME",str(Path.home()/".gradle")))
    gradle_cache=gradle_home/"caches/modules-2/files-2.1/org.slf4j/slf4j-api"/version
    local_maven=Path.home()/".m2/repository"/coordinate
    # A dedicated content-addressed cache avoids touching Gradle's internal
    # metadata, and lets a reused runner build even without Maven connectivity.
    cache=gradle_home/"caches/arc-verified-dependencies"/expected/name
    candidates=[dest,cache,local_maven,*sorted(gradle_cache.glob(f"*/{name}"))]
    for candidate in candidates:
        if candidate.is_file() and digest(candidate)==expected:
            if candidate!=dest:
                partial=dest.with_name(dest.name+".part")
                try:
                    shutil.copyfile(candidate,partial)
                    if digest(partial)!=expected:
                        raise ValueError("SLF4J cache checksum mismatch")
                    partial.replace(dest)
                finally:
                    partial.unlink(missing_ok=True)
            print("SLF4J SHA256 verified from local cache",flush=True)
            break
    else:
        errors=[]
        for central in MAVEN_CENTRAL_ENDPOINTS:
            try:
                download(f"{central}/{coordinate}",dest,expected)
                print("SLF4J SHA256 verified",central,flush=True)
                break
            except (urllib.error.URLError,TimeoutError,ConnectionError) as error:
                errors.append(f"{central}: {error}")
        else:
            raise RuntimeError("Maven dependency unavailable: "+"; ".join(errors))
    if not cache.is_file() or digest(cache)!=expected:
        cache.parent.mkdir(parents=True,exist_ok=True)
        import tempfile
        with tempfile.NamedTemporaryFile(dir=cache.parent,prefix=name+".",suffix=".part",delete=False) as handle:
            temporary=Path(handle.name)
        try:
            shutil.copyfile(dest,temporary)
            if digest(temporary)!=expected:
                raise ValueError("SLF4J cache checksum mismatch")
            temporary.replace(cache)
        finally:
            temporary.unlink(missing_ok=True)
    return dest

def main():
    release_tag,mode=sys.argv[1:]
    if mode not in ("test","build","external"):raise ValueError("Invalid CI stage")
    source_tag=os.environ.get("UPSTREAM_TAG",release_tag)
    if not re.fullmatch(r"v\d+\.\d+\.\d+(?:\.\d+)?",release_tag):raise ValueError("Invalid app release tag")
    if not re.fullmatch(r"v\d+\.\d+\.\d+",source_tag):raise ValueError("Invalid upstream stable tag")
    work=Path(os.environ["RUNNER_TEMP"])/"arc-build"
    work.mkdir()
    src=work/"source"
    # ci_policy pins a single stable release and its asset digest before any build.
    # Use that exact artifact on all runners, without a second unauthenticated API lookup.
    checksum="sha256:"+os.environ["UPSTREAM_SHA256"]
    if not re.fullmatch(r"sha256:[a-f0-9]{64}",checksum):raise ValueError("Official digest missing")
    official=work/"official.apk"
    asset_name=f"android-remote-control-mcp-{source_tag}-foss-release.apk"
    download(f"https://github.com/{UPSTREAM}/releases/download/{source_tag}/{asset_name}",official,checksum[7:])
    run(["git","clone","--depth","1","--branch",source_tag,f"https://github.com/{UPSTREAM}.git",src])
    commit=run(["git","rev-parse","HEAD"],src,True).strip()
    if commit!=os.environ["UPSTREAM_COMMIT"]:raise ValueError("Upstream commit changed after check")
    patch=ROOT/"patches/reverse-integration.patch"
    ci_patch=ROOT/"patches/ci-tests.patch"
    accessibility_patch=ROOT/"patches/accessibility-control.patch"
    navigation_patch=ROOT/"patches/navigation-verification.patch"
    host_navigation_patch=ROOT/"patches/host-navigation-sync.patch"
    portable_regression_patch=ROOT/"patches/portable-regression.patch"
    update_install_notification_patch=ROOT/"patches/update-install-notification.patch"
    privacy_model_patch=ROOT/"patches/privacy-model-migration.patch"
    model_management_patch=ROOT/"patches/model-management-sync.patch"
    port_candidate=os.environ.get("ARC_PORT_CANDIDATE")
    port_digest=None
    if port_candidate and (source_tag!="v1.14.0" or os.environ.get("GITHUB_REF_NAME")!="dev/arc-v1.14.0"):
        raise ValueError("Supplied migration artifact is allowed only on the v1.14 development branch")
    if source_tag=="v1.14.0":
        if port_candidate:
            candidate_dir=Path(port_candidate)
        else:
            # Release stages independently regenerate from the exact pinned source;
            # no artifact from a development branch is trusted for publication.
            candidate_dir=work/"port-candidate"
            run([sys.executable,ROOT/"migration/port_v114.py",candidate_dir])
        candidate=candidate_dir/"candidate.patch"
        report=json.loads((candidate_dir/"report.json").read_text(encoding="utf8"))
        if report.get("clean") is not True or report.get("file_conflicts") or report.get("resource_conflicts"):
            raise ValueError("Unresolved migration conflicts")
        if report.get("upstream",{}).get(source_tag)!=commit:
            raise ValueError("Migration upstream mismatch")
        port_digest=digest(candidate)
        if port_digest!=report.get("candidate_patch_sha256"):
            raise ValueError("Migration candidate digest mismatch")
        run(["git","apply","--check","--whitespace=error",candidate],src)
        run(["git","apply","--whitespace=error",candidate],src)
    else:
        run([sys.executable,ROOT/"patches/apply_patch.py",src])
        run([sys.executable,ROOT/"patches/update_access.py",src])
        run(["git","apply","--check","--whitespace=error",patch],src)
        run(["git","apply","--whitespace=error",patch],src)
        run(["git","apply","--check","--whitespace=error",ci_patch],src)
        run(["git","apply","--whitespace=error",ci_patch],src)
        run(["git","apply","--check","--whitespace=error",accessibility_patch],src)
        run(["git","apply","--whitespace=error",accessibility_patch],src)
        run(["git","apply","--check","--whitespace=error",navigation_patch],src)
        run(["git","apply","--whitespace=error",navigation_patch],src)
        run(["git","apply","--check","--whitespace=error",host_navigation_patch],src)
        run(["git","apply","--whitespace=error",host_navigation_patch],src)
        run(["git","apply","--check","--whitespace=error",portable_regression_patch],src)
        run(["git","apply","--whitespace=error",portable_regression_patch],src)
        run(["git","apply","--check","--whitespace=error",update_install_notification_patch],src)
        run(["git","apply","--whitespace=error",update_install_notification_patch],src)
        run(["git","apply","--check","--whitespace=error",privacy_model_patch],src)
        run(["git","apply","--whitespace=error",privacy_model_patch],src)
        run(["git","apply","--check","--whitespace=error",model_management_patch],src)
        run(["git","apply","--whitespace=error",model_management_patch],src)
    sdk=Path(os.environ["ANDROID_HOME"])
    gradle=src/"app/build.gradle.kts"
    build=gradle.read_text(encoding="utf-8")
    m=re.search(r"compileSdk\s*=\s*(\d+)",build)
    if not m:raise ValueError("Unknown Android compileSdk")
    major=m[1]
    tools=sdk/"build-tools"/(major+".0.0")
    install(f"platforms;android-{major}.0",f"build-tools;{major}.0.0")
    b=run([tools/"aapt2","dump","badging",official],capture=True)
    identity=re.search(r"package: name='([^']+)' versionCode='(\d+)'",b)
    if not identity or identity[1]!=PACKAGE.removesuffix(".ko"):raise ValueError("Unexpected upstream package")
    previous=int(os.environ.get("PREVIOUS_CODE","20012671"))
    code=next_version_code(identity[2],previous)
    run(["git","submodule","update","--init","--depth","1","vendor/ngrok-java"],src)
    vendor=src/"vendor/ngrok-java"
    slf_ver=re.search(r"<slf4j.version>([\d.]+)</slf4j.version>",(vendor/"pom.xml").read_text())[1]
    slf=work/f"slf4j-api-{slf_ver}.jar"
    resolve_slf4j(slf_ver,slf)
    api=vendor/"ngrok-java"
    native=vendor/"ngrok-java-native"
    api_jar=api/"target/ngrok-java-1.2.0-SNAPSHOT.jar"
    for project,cp,jar in ((api,None,api_jar),(native,os.pathsep.join(map(str,[api_jar,slf])),native/"target/ngrok-java-native-classes.jar")):
        classes=project/"target/classes"
        classes.mkdir(parents=True)
        sources=sorted(project.glob("src/main/java/**/*.java"))
        if not sources:raise ValueError("Missing ngrok wrapper sources")
        args=["javac","--release","11","-encoding","UTF-8","-d",classes]
        if cp:args+=["-cp",cp]
        run(args+sources)
        run(["jar","cf",jar,"-C",classes,"."])
    with zipfile.ZipFile(official) as z:
        for abi in ("arm64-v8a","x86_64"):
            for lib in ("libcloudflared.so","libngrok_java.so"):
                dst=src/"app/src/main/jniLibs"/abi/lib
                dst.parent.mkdir(parents=True,exist_ok=True)
                with z.open(f"lib/{abi}/{lib}") as inp,dst.open("wb") as out:shutil.copyfileobj(inp,out)
        db=src/"app/src/main/assets/geo/location-db.bin"
        if db.exists():raise ValueError("Upstream asset layout changed")
        db.parent.mkdir(parents=True,exist_ok=True)
        with z.open("assets/geo/location-db.bin") as inp,db.open("wb") as out:shutil.copyfileobj(inp,out)
    anchor="variant.sources.assets?.addGeneratedSourceDirectory(generateLocationDb, GenerateLocationDbTask::outputDir)"
    if build.count(anchor)!=1:raise ValueError("Unknown generated asset configuration")
    gradle.write_text(build.replace(anchor,"// Use the verified official release database."),encoding="utf-8")
    version=release_tag[1:]
    common=["bash","gradlew","--no-daemon","--build-cache","--max-workers=1","--console=plain",
            "-Pkotlin.incremental=false","-PVERSION_NAME="+version,"-PVERSION_CODE="+str(code)]
    provenance={"tag":release_tag,"upstreamTag":source_tag,"sourceCommit":commit,"upstreamSha256":checksum[7:],
                "customCommit":run(["git","rev-parse","HEAD"],ROOT,True).strip(),
                "customPatchSha256":digest(patch),"ciPatchSha256":digest(ci_patch),"accessibilityPatchSha256":digest(accessibility_patch),"navigationPatchSha256":digest(navigation_patch),"hostNavigationPatchSha256":digest(host_navigation_patch),"portableRegressionPatchSha256":digest(portable_regression_patch),"updateNotificationPatchSha256":digest(update_install_notification_patch),"privacyModelPatchSha256":digest(privacy_model_patch),
                "versionCode":code,"versionName":version,"package":PACKAGE}
    provenance["modelManagementPatchSha256"]=digest(model_management_patch)
    if port_digest is not None:
        provenance["migrationCandidateSha256"]=port_digest
        provenance["migrationScriptsSha256"]={p.name:digest(p) for p in sorted((ROOT/"migration").glob("*.py"))}
    if mode in ("test","external"):
        scope="required" if mode=="test" else "external"
        if mode=="external":
            if not shutil.which("cloudflared"):raise RuntimeError("Host cloudflared required for live integration")
            run(["cloudflared","--version"])
        exit_code=0
        try:
            run(common+[":app:testFossDebugUnitTest","-PARC_TEST_SCOPE="+scope],src)
        except subprocess.CalledProcessError as e:
            if mode!="external":
                raise
            exit_code=e.returncode
        reports=src/"app/build/test-results/testFossDebugUnitTest"
        report=[ET.parse(p).getroot() for p in reports.glob("TEST-*.xml")]
        cases=[c for suite in report for c in suite.findall("testcase")]
        failed=[c for c in cases if c.find("failure") is not None or c.find("error") is not None]
        skipped=[c for c in cases if c.find("skipped") is not None]
        live=[c for c in cases if c.get("classname","").endswith(("CloudflareTunnelIntegrationTest","NgrokTunnelIntegrationTest"))]
        if not cases:raise ValueError("Test results absent")
        if mode=="test" and failed:raise ValueError("Required tests failed")
        if mode=="test" and live:raise ValueError("External tests leaked into required tests")
        if mode=="test" and (skipped or not all(any(c.get("classname","").endswith(name) for c in cases) for name in ("CloudflareTunnelProviderTest","CloudflareRateLimitTest"))):
            raise ValueError("Required test coverage incomplete")
        if mode=="external":
            live_result=classify(report,exit_code)
        out=ROOT/"out"
        out.mkdir(exist_ok=False)
        receipt={**provenance,"scope":scope,"tests":len(cases),"passed":len(cases)-len(skipped),"skipped":len(skipped),"failures":0}
        if mode=="external":
            receipt.update(live_result)
            summary=os.environ.get("GITHUB_STEP_SUMMARY")
            if summary:
                with open(summary,"a",encoding="utf8") as f:
                    f.write("### Live tunnel verification\n\n" + json.dumps(live_result) + "\n")
        (out/"test.json").write_text(json.dumps(receipt,indent=2)+"\n")
        print("Test receipt",json.dumps(receipt))
        return
    run(common+[":app:assembleFossRelease"],src)
    apk=src/"app/build/outputs/apk/foss/release/app-foss-release-unsigned.apk"
    out=ROOT/"out"
    out.mkdir(exist_ok=False)
    shutil.copyfile(apk,out/"unsigned.apk")
    b=run([tools/"aapt2","dump","badging",apk],capture=True)
    if f"name='{PACKAGE}' versionCode='{code}' versionName='{version}'" not in b:raise ValueError("APK identity mismatch")
    if "application-label-ko:'Android Remote Control MCP (KO)'" not in b:raise ValueError("Korean resources missing")
    with zipfile.ZipFile(official) as z,zipfile.ZipFile(apk) as a:
        for p in ["assets/geo/location-db.bin"]+[f"lib/{abi}/{lib}" for abi in ("arm64-v8a","x86_64") for lib in ("libcloudflared.so","libngrok_java.so")]:
            if hashlib.sha256(z.read(p)).digest()!=hashlib.sha256(a.read(p)).digest():raise ValueError("Official payload mismatch: "+p)
    # Preserve source provenance without including credentials or build caches.
    meta={**provenance,"unsignedSha256":digest(out/"unsigned.apk"),"buildTools":major+".0.0",
          "validation":"source-build, resource/identity/native/asset checks; independent required JVM test receipt verified at publication; no MuMu runtime test"}
    (out/"build.json").write_text(json.dumps(meta,indent=2)+"\n")
    print("Unsigned APK verified",release_tag,"from upstream",source_tag,code)
if __name__=="__main__":main()
