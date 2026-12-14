"""Finish a verified draft by immutable release ID, not its unpublished tag."""
import json,os,re,subprocess,sys
REPO="tngkrwlsmd/arc-custom"
def api(path,env,args=()):
    return json.loads(subprocess.run(["gh","api",path,*args],check=True,stdout=subprocess.PIPE,text=True,env=env).stdout)
def require_public(env):
    repo=api(f"repos/{REPO}",env)
    if repo.get("full_name")!=REPO or repo.get("visibility")!="public" or repo.get("private") is not False:
        raise RuntimeError("Repository identity or expected public visibility changed; publication refused")
def find_draft(tag,commit,env):
    require_public(env)
    # GET /releases/tags/{tag} cannot reliably resolve an unpublished draft.
    raw=subprocess.run(["gh","api","--paginate","--slurp",f"repos/{REPO}/releases?per_page=100"],check=True,stdout=subprocess.PIPE,text=True,env=env)
    matches=[r for page in json.loads(raw.stdout) for r in page if r["tag_name"]==tag]
    if len(matches)!=1 or not matches[0]["draft"] or matches[0]["prerelease"] or matches[0]["target_commitish"]!=commit:
        raise RuntimeError("Expected unique draft with matching source commit")
    return matches[0]
def finish(draft,expected,env):
    require_public(env)
    rid=int(draft["id"])
    url=f"repos/{REPO}/releases/{rid}"
    current=api(url,env)
    if not current["draft"] or current["prerelease"] or current["tag_name"]!=draft["tag_name"] or current["target_commitish"]!=draft["target_commitish"]:
        raise RuntimeError("Draft changed before publication")
    assets=api(url+"/assets",env)
    if len(assets)!=len(expected) or any(a["state"]!="uploaded" for a in assets) or {a["name"]:a.get("digest") for a in assets}!=expected:
        raise RuntimeError("Uploaded asset hashes or upload state do not match")
    require_public(env)
    published=api(url,env,("--method","PATCH","-F","draft=false","-f","make_latest=true"))
    if published["draft"] or published["id"]!=rid or published["tag_name"]!=draft["tag_name"]:
        raise RuntimeError("Publication not confirmed")
    latest=api(f"repos/{REPO}/releases/latest",env)
    if latest["id"]!=rid or latest["draft"]:
        raise RuntimeError("Latest-release endpoint does not resolve published release")
    print("Published public release:",published["html_url"],flush=True)
    print("Release ID:",rid,"Verified asset digests:",json.dumps(expected),flush=True)
