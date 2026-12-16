"""One-off, read-only-upstream port diagnostic. Never publish or modify a checkout in place."""
from pathlib import Path
from collections import Counter
import copy
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from resolutions import resolve
from shell_protection import apply as apply_shell_protection

ROOT = Path(__file__).resolve().parents[1]
UPSTREAM = "https://github.com/danielealbano/android-remote-control-mcp.git"
TAGS = {"v1.13.0": "ed77c267c76b54826b9a033301ac68f111ca079e",
        "v1.14.0": "7d8b4f62871c6d95d5685631bd3b208a1b147ed9"}
PATCHES = ("reverse-integration", "ci-tests", "accessibility-control",
           "navigation-verification", "host-navigation-sync", "portable-regression",
           "update-install-notification", "privacy-model-migration", "model-management-sync")
EN = "app/src/main/res/values/strings.xml"
KO = "app/src/main/res/values-ko/strings.xml"
FORMAT = re.compile(r"%(?:\d+\$)?[-#+ 0,(<]*\d*(?:\.\d+)?[tT]?[a-zA-Z%]")


def git(cwd, *args, capture=False, check=True):
    return subprocess.run(["git", *args], cwd=cwd, check=check,
                          stdout=subprocess.PIPE if capture else None,
                          stderr=subprocess.PIPE if capture else None)


def clone(tag, path):
    git(path.parent, "clone", "--depth", "1", "--branch", tag, UPSTREAM, str(path))
    sha = git(path, "rev-parse", "HEAD", capture=True).stdout.decode().strip()
    if sha != TAGS[tag]:
        raise RuntimeError(f"Unexpected upstream commit for {tag}: {sha}")


def resource_map(path):
    result = {}
    for element in ET.parse(path).getroot():
        key = (element.tag, element.get("name"))
        if key in result or not key[1]:
            raise ValueError(f"Duplicate or invalid resource: {path} {key}")
        result[key] = element
    return result


def value(e):
    if e is None:
        return None
    return (tuple(sorted(e.attrib.items())), e.text or "",
            tuple((value(x), x.tail or "") for x in e))


def format_set(e):
    if e is None:
        return set()
    return set(FORMAT.findall("".join(e.itertext())))


def verify_translation(en, ko, label):
    expected = {k for k, e in en.items() if e.get("translatable") != "false"}
    actual = set(ko)
    missing, extra = sorted(expected - actual), sorted(actual - expected)
    mismatch = sorted(k for k in expected & actual if format_set(en[k]) != format_set(ko[k]))
    report = {"translatable": len(expected), "translated": len(actual),
              "missing": missing, "extra": extra, "format_mismatch": mismatch}
    print(label, json.dumps(report, ensure_ascii=False), flush=True)
    if missing or extra or mismatch:
        raise RuntimeError(f"Translation coverage or format mismatch: {label}")
    return report


def save_xml(path, entries):
    root = ET.Element("resources")
    root.extend(copy.deepcopy(e) for e in entries.values())
    ET.indent(root, space="    ")
    path.parent.mkdir(parents=True, exist_ok=True)
    ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)


def merge_xml(base_en, base_ko, customized, upstream, target, report):
    old = resource_map(base_en)
    old_ko = resource_map(base_ko)
    custom_en = resource_map(customized / EN)
    custom_ko = resource_map(customized / KO)
    new_en = resource_map(upstream / EN)
    new_ko = resource_map(upstream / KO)
    report["official_main_translation"] = verify_translation(new_en, new_ko, "official main Korean")
    # Keep unchanged, previously reviewed Korean text; take new/changed keys from
    # the pinned upstream's official Korean resource. Never overwrite newly
    # changed upstream source with an unrelated old custom string.
    merged_en, merged_ko = dict(new_en), dict(new_ko)
    for k in new_en.keys() & old.keys() & old_ko.keys():
        if value(new_en[k]) == value(old[k]) and k in new_ko:
            merged_ko[k] = old_ko[k]
    conflicts = []
    for k in sorted(set(old) | set(custom_en)):
        before, after, current = old.get(k), custom_en.get(k), new_en.get(k)
        if value(before) == value(after):
            continue
        # Upstream made the same change, or has not changed the resource.
        # app_name/share_target_label gained translatable=false upstream:
        # preserve that metadata while retaining the custom application label.
        if k[1] in ("app_name", "share_target_label") and current is not None and after is not None:
            updated = copy.deepcopy(current)
            updated.text = after.text
            merged_en[k] = updated
            continue
        if value(current) not in (value(before), value(after)):
            conflicts.append({"locale": "en", "key": k, "reason": "upstream and custom changed"})
            continue
        if after is None:
            merged_en.pop(k, None)
            merged_ko.pop(k, None)
        else:
            merged_en[k] = after
    for k, after in custom_ko.items():
        before = old_ko.get(k)
        if value(before) == value(after):
            continue
        # The old patcher intentionally added these translations. In v1.14
        # Android falls back to the non-translatable English launcher label.
        if k[1] in ("app_name", "share_target_label"):
            continue
        if k in old and k in new_en and value(old[k]) != value(new_en[k]):
            conflicts.append({"locale": "ko", "key": k, "reason": "source meaning or metadata changed"})
            continue
        if k not in merged_en:
            conflicts.append({"locale": "ko", "key": k, "reason": "missing English resource"})
            continue
        merged_ko[k] = after
    # No silently missing or obsolete custom translations.
    report["resource_conflicts"] = conflicts
    report["resource_counts"] = {"old_en": len(old), "old_ko": len(old_ko),
                                 "new_en": len(new_en), "new_ko": len(new_ko),
                                 "candidate_en": len(merged_en), "candidate_ko": len(merged_ko)}
    report["candidate_translation"] = verify_translation(merged_en, merged_ko, "candidate main Korean")
    save_xml(target / EN, merged_en)
    save_xml(target / KO, merged_ko)


def copy_or_remove(src, dst):
    if src.exists():
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
    elif dst.exists():
        dst.unlink()


def main():
    out = Path(sys.argv[1]).resolve()
    out.mkdir(parents=True, exist_ok=True)
    report = {"upstream": TAGS, "file_conflicts": [], "resource_conflicts": [], "reviewed_resolutions": []}
    with tempfile.TemporaryDirectory(prefix="arc-port-") as tmp:
        work = Path(tmp)
        old, new = work / "old", work / "new"
        clone("v1.13.0", old)
        clone("v1.14.0", new)
        # Preserve the exact raw English base before the legacy patcher.
        old_en = work / "old-en.xml"
        shutil.copy2(old / EN, old_en)
        subprocess.run([sys.executable, str(ROOT / "patches/apply_patch.py"), str(old)], check=True)
        old_ko = work / "old-ko.xml"
        shutil.copy2(old / KO, old_ko)
        subprocess.run([sys.executable, str(ROOT / "patches/update_access.py"), str(old)], check=True)
        for name in PATCHES:
            patch = ROOT / "patches" / f"{name}.patch"
            git(old, "apply", "--check", "--whitespace=error", str(patch))
            git(old, "apply", "--whitespace=error", str(patch))
        (old / "translation-review.json").unlink(missing_ok=True)
        git(old, "add", "-A")
        changed = git(old, "diff", "--cached", "--name-only", "-z", capture=True).stdout.decode().split("\0")
        changed = [p for p in changed if p]
        report["custom_changed_paths"] = changed
        # The candidate tree is a disposable checkout, and new is left untouched
        # until the English/Korean semantic merge has read both originals.
        merge_xml(old_en, old_ko, old, new, new, report)
        for path in changed:
            if path in (EN, KO):
                continue
            old_raw = git(old, "show", f"HEAD:{path}", capture=True, check=False)
            before = old_raw.stdout if old_raw.returncode == 0 else None
            after = (old / path).read_bytes() if (old / path).is_file() else None
            current = (new / path).read_bytes() if (new / path).is_file() else None
            if before == after:
                continue
            if current == after:
                continue
            if current == before:
                copy_or_remove(old / path, new / path)
                continue
            if before is None or after is None or current is None or any(b"\x00" in x for x in (before, after, current)):
                report["file_conflicts"].append({"path": path, "reason": "add/delete/binary conflict"})
                continue
            base, custom, upstream = (work / "merge-base", work / "merge-custom", work / "merge-upstream")
            base.write_bytes(before)
            custom.write_bytes(after)
            upstream.write_bytes(current)
            merge = git(work, "merge-file", "-p", "--diff3", "-L", "UPSTREAM_1.14", "-L",
                        "BASE_1.13", "-L", "CUSTOM_1.13", str(upstream), str(base), str(custom),
                        capture=True, check=False)
            if merge.returncode == 0:
                (new / path).write_bytes(merge.stdout)
            else:
                resolved = resolve(path, merge.stdout)
                if resolved is not None:
                    (new / path).write_bytes(resolved)
                    report["reviewed_resolutions"].append(path)
                    continue
                conflict_path = out / "conflicts" / path
                conflict_path.parent.mkdir(parents=True, exist_ok=True)
                conflict_path.write_bytes(merge.stdout or merge.stderr)
                # Keep the new upstream file unchanged on conflict; do not use partial merges.
                report["file_conflicts"].append({"path": path, "reason": "three-way merge conflict",
                                                 "hunks": merge.stdout.count(b"<<<<<<< ")})
        # v1.14 migrated user-visible logs/errors to typed, localized UiText
        # and requires the active OAuth/public URL fields in Running status.
        ns = new / "app/src/main/kotlin/com/danielealbano/androidremotecontrolmcp"
        def compat_edit(relative, pairs):
            p = ns / relative
            content = p.read_text(encoding="utf8")
            for before, after in pairs:
                if content.count(before) != 1:
                    raise RuntimeError("v1.14 compile compatibility anchor: " + relative + ": " + before)
                content = content.replace(before, after, 1)
            p.write_text(content, encoding="utf8")
        compat_edit("data/repository/SettingsRepositoryImpl.kt", [
            ("import com.danielealbano.androidremotecontrolmcp.utils.uiText",
             "import com.danielealbano.androidremotecontrolmcp.utils.uiText\nimport com.danielealbano.androidremotecontrolmcp.utils.textAsReceived"),
            ("""                        "Storage location '$description' read access ${if (n.toBoolean()) "allowed" else "revoked"}" """.rstrip(),
             """                        textAsReceived("Storage location '$description' read access ${if (n.toBoolean()) "allowed" else "revoked"}")"""),
            ("""                    "Storage location '$locationId' read access ${if (n.toBoolean()) "allowed" else "revoked"}" """.rstrip(),
             """                    textAsReceived("Storage location '$locationId' read access ${if (n.toBoolean()) "allowed" else "revoked"}")"""),
        ])
        compat_edit("ui/viewmodels/MainViewModel.kt", [
            ("import com.danielealbano.androidremotecontrolmcp.utils.UiText",
             "import com.danielealbano.androidremotecontrolmcp.utils.UiText\nimport com.danielealbano.androidremotecontrolmcp.utils.textAsReceived"),
            ('_storageError.tryEmit("Failed to update read permission: ${e.message}")',
             '_storageError.tryEmit(textAsReceived("Failed to update read permission: ${e.message}"))'),
        ])
        compat_edit("services/mcp/McpServerService.kt", [
            ('ServerStatus.Running(port = 0, bindingAddress = "ARC Relay", relayOnly = true)',
             'ServerStatus.Running(port = 0, bindingAddress = "ARC Relay", oauthEnabled = false, publicUrlOverride = "", relayOnly = true)'),
        ])
        teardown_test = new / "app/src/test/kotlin/com/danielealbano/androidremotecontrolmcp/services/mcp/McpServerServiceTeardownTest.kt"
        teardown = teardown_test.read_text(encoding="utf8")
        old_call = "registration.registerAll(any(), any(), any(), any(), any())"
        if teardown.count(old_call) != 1:
            raise RuntimeError("Unexpected teardown test registration signature")
        teardown_test.write_text(teardown.replace(old_call, "registration.registerAll(any(), any(), any(), any(), any(), any())"), encoding="utf8")
        # v1.14 localized logging and storage errors require UiText, not String.
        from shell_protection import edit, NS
        for file, pairs in (
            ("data/repository/SettingsRepositoryImpl.kt", [
                ("""                        "Storage location '$description' read access ${if (n.toBoolean()) "allowed" else "revoked"}"
""", """                        com.danielealbano.androidremotecontrolmcp.utils.textAsReceived("Storage location '$description' read access ${if (n.toBoolean()) "allowed" else "revoked"}")
"""),
                ("""                    "Storage location '$locationId' read access ${if (n.toBoolean()) "allowed" else "revoked"}"
""", """                    com.danielealbano.androidremotecontrolmcp.utils.textAsReceived("Storage location '$locationId' read access ${if (n.toBoolean()) "allowed" else "revoked"}")
"""),
            ]),
            ("ui/viewmodels/MainViewModel.kt", [
                ('_storageError.tryEmit("Failed to update read permission: ${e.message}")',
                 '_storageError.tryEmit(com.danielealbano.androidremotecontrolmcp.utils.textAsReceived("Failed to update read permission: ${e.message}"))'),
            ]),
        ):
            edit(new, NS / file, pairs)
        apply_shell_protection(new)
        report["shell_interlock_overlay"] = "applied"
        report["candidate_translation"] = verify_translation(
            resource_map(new / EN), resource_map(new / KO), "candidate Korean including shell settings"
        )
        git(new, "add", "-A")
        candidate = git(new, "diff", "--cached", "--binary", capture=True).stdout
        (out / "candidate.patch").write_bytes(candidate)
        report["candidate_patch_sha256"] = hashlib.sha256(candidate).hexdigest()
        report["candidate_patch_bytes"] = len(candidate)
        report["clean"] = not report["resource_conflicts"] and not report["file_conflicts"]
        (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf8")
        print("PORT_REPORT", json.dumps({k: v for k, v in report.items() if k != "custom_changed_paths"},
                                      ensure_ascii=False), flush=True)
        print("Touched files:", len(changed), "conflicts:", len(report["file_conflicts"]), flush=True)
        if not report["clean"]:
            raise SystemExit("Migration has unresolved conflicts; candidate must not be built or released.")


if __name__ == "__main__":
    main()
