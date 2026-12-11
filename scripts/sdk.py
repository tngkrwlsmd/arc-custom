"""Locate the hosted runner's Android SDK manager without depending on PATH."""
import os, shutil, subprocess
from pathlib import Path
def install(*packages):
    sdk=Path(os.environ["ANDROID_HOME"])
    preferred=sdk/"cmdline-tools/latest/bin/sdkmanager"
    candidates=[preferred,*sorted(sdk.glob("cmdline-tools/*/bin/sdkmanager"),reverse=True),sdk/"tools/bin/sdkmanager"]
    path=next((str(p) for p in candidates if p.is_file()),shutil.which("sdkmanager"))
    if not path:
        raise RuntimeError(f"Android command-line tools missing in {sdk}")
    env={k:v for k,v in os.environ.items() if k not in ("ARC_KEYSTORE_B64","ARC_KEY_PASS")}
    if env.get("JAVA_HOME_21_X64"):
        env["JAVA_HOME"]=env["JAVA_HOME_21_X64"]
        env["PATH"]=str(Path(env["JAVA_HOME"])/"bin")+os.pathsep+env["PATH"]
    subprocess.run([path,"--sdk_root="+str(sdk),*packages],env=env,check=True)
