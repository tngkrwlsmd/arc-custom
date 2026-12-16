"""Pin upstream inputs and require live checks if tunnel code or upstream changes."""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UPSTREAM = "danielealbano/android-remote-control-mcp"

def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True, encoding="utf8").strip()

def prior_file(ref, path):
    result = subprocess.run(["git", "show", f"{ref}:{path}"], cwd=ROOT,
                            capture_output=True, text=True, encoding="utf8")
    if result.returncode == 0:
        return result.stdout
    # A missing path in an existing previous release is expected for new patches.
    paths = git("ls-tree", "-r", "--name-only", ref).splitlines()
    if path not in paths:
        return ""
    raise RuntimeError(f"Cannot read previous release path: {path}")

def tunnel_sections(patch):
    sections = re.split(r"(?=^diff --git )", patch, flags=re.M)
    result = []
    for section in sections:
        header = section.splitlines()[0] if section else ""
        path = header.partition(" b/")[2]
        if "/src/main/" in path and re.search(r"services/tunnel/|Tunnel|ServerConfig|Cloudflared|Ngrok|McpServerService|ControlSession|ControlPreferences|LoggedToolRegistration|McpToolRegistration|BrcReverseConnection", path, re.I):
            result.append(section.strip())
    return result

def tunnel_changed(previous):
    for path in ("patches/apply_patch.py", "patches/update_access.py"):
        if prior_file(previous, path).rstrip() != (ROOT/path).read_text(encoding="utf8").rstrip():
            return True
    # The former loopback policy changed both direct binding and tunnel activation.
    # Removing or editing it changes the effective external connection policy.
    policy = ROOT / "patches/apply_localhost.py"
    current = policy.read_text(encoding="utf8") if policy.is_file() else ""
    if prior_file(previous, "patches/apply_localhost.py").rstrip() != current.rstrip():
        return True
    # A changed port resolver can change control or tunnel code without changing a legacy patch.
    for name in ("port_v114.py", "resolutions.py", "shell_protection.py"):
        path = f"migration/{name}"
        current = (ROOT/path).read_text(encoding="utf8") if (ROOT/path).is_file() else ""
        if prior_file(previous, path).rstrip() != current.rstrip():
            return True
    for name in ("reverse-integration", "ci-tests", "accessibility-control", "navigation-verification", "host-navigation-sync", "portable-regression", "update-install-notification", "privacy-model-migration", "model-management-sync"):
        path = f"patches/{name}.patch"
        current = (ROOT/path).read_text(encoding="utf8") if (ROOT/path).is_file() else ""
        if tunnel_sections(prior_file(previous, path)) != tunnel_sections(current):
            return True
    return False

def requires_live(previous, tag, commit, digest):
    if not previous:
        return True
    if (previous.get("upstreamTag"), previous.get("sourceCommit"), previous.get("upstreamSha256")) != (tag, commit, digest):
        return True
    old_tag = previous.get("tag", "")
    if not re.fullmatch(r"v\d+\.\d+\.\d+(?:\.\d+)?", old_tag):
        return True
    git("rev-parse", "--verify", f"refs/tags/{old_tag}^{{commit}}")
    return tunnel_changed(f"refs/tags/{old_tag}")

def main():
    tag = sys.argv[1]
    if not re.fullmatch(r"v\d+\.\d+\.\d+", tag):
        raise ValueError("Invalid upstream tag")
    refs = git("ls-remote", f"https://github.com/{UPSTREAM}.git", f"refs/tags/{tag}", f"refs/tags/{tag}^{{}}")
    commits = dict((ref, sha) for sha, ref in (line.split() for line in refs.splitlines()))
    commit = commits.get(f"refs/tags/{tag}^{{}}", commits.get(f"refs/tags/{tag}"))
    if not commit or not re.fullmatch(r"[a-f0-9]{40}", commit):
        raise ValueError("Cannot pin upstream source")
    data = json.loads(subprocess.check_output(["gh", "api", f"repos/{UPSTREAM}/releases/tags/{tag}"]))
    assets = [a for a in data["assets"] if a["name"] == f"android-remote-control-mcp-{tag}-foss-release.apk"]
    if data["tag_name"] != tag or data["draft"] or data["prerelease"] or len(assets) != 1:
        raise ValueError("Invalid upstream release")
    digest = assets[0].get("digest","")
    if not re.fullmatch(r"sha256:[a-f0-9]{64}", digest):
        raise ValueError("Missing verified upstream digest")
    digest = digest[7:]
    target_path = Path(os.environ["RUNNER_TEMP"])/"arc-network-target/release.json"
    if target_path.exists():
        target = json.loads(target_path.read_text(encoding="utf8"))
        if (target.get("upstreamTag"), target.get("sourceCommit"), target.get("upstreamSha256")) != (tag, commit, digest):
            raise ValueError("Published release upstream inputs no longer match")
    previous_path = Path(os.environ["RUNNER_TEMP"])/"arc-previous/release.json"
    previous = json.loads(previous_path.read_text(encoding="utf8")) if previous_path.exists() else None
    required = requires_live(previous, tag, commit, digest)
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf8") as out:
        out.write(f"source_commit={commit}\nupstream_sha256={digest}\nrequire_live={str(required).lower()}\n")
    print("Pinned", tag, commit, digest, "require live:", required)

if __name__ == "__main__":
    main()
