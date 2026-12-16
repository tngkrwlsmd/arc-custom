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
        teardown_test = new / "app/src/test/kotlin/com/danielealbano/androidremotecontrolmcp/services/mcp/McpServerServiceTeardownTest.kt"
        teardown = teardown_test.read_text(encoding="utf8")
        old_call = "registration.registerAll(any(), any(), any(), any(), any())"
        if teardown.count(old_call) != 1:
            raise RuntimeError("Unexpected teardown test registration signature")
        teardown_test.write_text(teardown.replace(old_call, "registration.registerAll(any(), any(), any(), any(), any(), any())"), encoding="utf8")
        apply_shell_protection(new)
        # Keep upstream's 18-language coverage check strict. Custom ARC UI
        # additions are intentionally English/Korean; other languages fall back
        # to English only for the exact reviewed set of 69 custom resources.
        official_en = ET.fromstring(git(new, "show", f"HEAD:{EN}", capture=True).stdout)
        official_names = {e.get("name") for e in official_en}
        added_names = {e.get("name") for e in ET.parse(new / EN).getroot()} - official_names
        allowed_fallback = {
            "arc_control_active", "arc_control_auth_required", "arc_control_disable",
            "arc_control_disabling", "arc_control_enable", "arc_control_enabling",
            "arc_control_inactive", "arc_control_independent", "arc_control_independent_info",
            "arc_control_label", "arc_control_mode", "arc_control_notification",
            "arc_control_register_first", "arc_control_relay", "arc_control_relay_info",
            "arc_control_service_disable", "arc_control_service_enable", "arc_control_start_blocked",
            "arc_control_stop_first", "arc_registration_account", "arc_registration_code",
            "arc_registration_info", "arc_registration_pending", "arc_registration_registered",
            "arc_registration_remove", "arc_registration_removing", "arc_registration_title",
            "arc_registration_unregistered", "arc_shell_access", "arc_shell_access_description",
            "arc_shell_access_requirement", "arc_update_download_percent", "arc_update_install_cancelled",
            "arc_update_install_completed", "arc_update_install_failed", "arc_update_install_status",
            "arc_update_notification_in_progress", "arc_update_open_confirmation",
            "arc_update_preparing", "arc_update_preparing_install", "arc_update_verifying",
            "arc_update_waiting_android", "model_confirm", "model_disable_before_remove",
            "model_download", "model_local_management", "model_management_failed", "model_remove",
            "model_remove_confirm", "permission_accessibility_connecting",
            "permission_accessibility_disconnected", "permission_accessibility_failed",
            "permission_accessibility_ready", "permission_accessibility_required", "permission_manage",
            "permission_not_granted", "protected_app_search_clear", "protected_app_search_no_results",
            "storage_location_allow_read_label", "storage_location_allow_read_on",
            "storage_name_dcim", "storage_name_downloads", "storage_name_movies", "storage_name_music",
            "storage_name_pictures", "storage_name_recordings", "storage_os_access_full",
            "storage_os_access_owned", "storage_os_access_partial",
        }
        if added_names != allowed_fallback:
            raise RuntimeError(f"Unreviewed custom translation keys: {sorted(added_names ^ allowed_fallback)}")
        report["custom_english_fallback_keys"] = sorted(allowed_fallback)
        test_ns = new / "app/src/test/kotlin/com/danielealbano/androidremotecontrolmcp"
        def test_edit(relative, pairs):
            p = test_ns / relative
            content = p.read_text(encoding="utf8")
            for before, after in pairs:
                if content.count(before) != 1:
                    raise RuntimeError(f"v1.14 regression fixture anchor: {relative}: {before}")
                content = content.replace(before, after, 1)
            p.write_text(content, encoding="utf8")
        fallback_lines = "".join(f'                "{name}",\n' for name in sorted(allowed_fallback))
        test_edit("TranslationsTest.kt", [
            ("                    TranslationChecks.problems(\n                        source = source,",
             """                    val translation = TranslationChecks.parse(File(dir, "strings.xml"))
                    // Keep all upstream entries mandatory, and require every custom entry in Korean.
                    // Still validate any supplied custom translation in another language.
                    val expected = if (sourceSet == SourceSet.MAIN && dir.name != "values-ko") {
                        source.filterKeys { it !in ARC_ENGLISH_FALLBACK || it in translation }
                    } else {
                        source
                    }
                    TranslationChecks.problems(
                        source = expected,"""),
            ('translation = TranslationChecks.parse(File(dir, "strings.xml")),', "translation = translation,"),
            ("    private companion object {\n", "    private companion object {\n"
             "        val ARC_ENGLISH_FALLBACK = setOf(\n" + fallback_lines + "        )\n\n"),
        ])
        # The app deliberately replaces the old generic permission message
        # with the actual accessibility connection state. Preserve the
        # scroll-warning and exception-class assertions in the upstream test.
        test_edit("mcp/tools/NodeScreenshotSessionTest.kt", [
            ('            val unavailable = "Accessibility service not enabled or not ready"',
             '            val unavailable = com.danielealbano.androidremotecontrolmcp.services.accessibility.McpAccessibilityService.unavailableReason()'),
        ])
        # Real Android preferences are not present in local JVM stubs. Keep
        # production's local control veto; mock its explicit decisions in the
        # server lifecycle tests instead of changing runtime authorization.
        control_fixture = """        mockkObject(ControlPreferences)
        every { ControlPreferences.readMode(any()) } returns ControlMode.INDEPENDENT
        every { ControlPreferences.setAllowed(any(), any()) } returns true
        every { ControlPreferences.restartAllowed(any(), any()) } returns false
"""
        test_edit("services/mcp/McpServerServiceLanguageTest.kt", [
            ("import io.mockk.mockkConstructor\n", "import io.mockk.mockkConstructor\nimport io.mockk.mockkObject\n"),
            ("    fun setUp() {\n", "    fun setUp() {\n" + control_fixture + """        mockkStatic(NotificationManagerCompat::class)
        every { NotificationManagerCompat.from(any()) } returns mockk(relaxed = true)
"""),
            ("""        val service = spyk(service())
        val configuration = configurationIn("en-US")
        val resources = mockk<Resources> { every { this@mockk.configuration } returns configuration }
        every { service.resources } returns resources
        coEvery { service["startServer"]() } returns Unit

        service.onStartCommand(intent(McpServerService.ACTION_START), 0, 1)
        assertTrue(service.notificationLanguages.isRegistered)

        service.onStartCommand(intent(McpServerService.ACTION_STOP), 0, 2)
        assertFalse(service.notificationLanguages.isRegistered)

        service.onStartCommand(intent(McpServerService.ACTION_START), 0, 3)
        assertTrue(service.notificationLanguages.isRegistered)""",
             """        val configuration = configurationIn("en-US")
        val resources = mockk<Resources> { every { this@mockk.configuration } returns configuration }
        fun newService(): McpServerService = spyk(service()).also {
            every { it.resources } returns resources
            coEvery { it["startServer"](any<ControlSession>()) } returns Unit
        }

        val first = newService()
        try {
            first.onStartCommand(intent(McpServerService.ACTION_ENABLE_LOCAL), 0, 1)
            assertTrue(first.notificationLanguages.isRegistered)
            first.onStartCommand(intent(McpServerService.ACTION_STOP), 0, 2)
            assertFalse(first.notificationLanguages.isRegistered)
            first.onStartCommand(intent(McpServerService.ACTION_START), 0, 3)
            assertFalse(first.notificationLanguages.isRegistered)
        } finally {
            first.onDestroy()
        }

        // A stopped Android Service instance cannot be reused to bypass the local stop veto.
        val restarted = newService()
        try {
            restarted.onStartCommand(intent(McpServerService.ACTION_ENABLE_LOCAL), 0, 4)
            assertTrue(restarted.notificationLanguages.isRegistered)
        } finally {
            restarted.onDestroy()
        }"""),
        ])
        test_edit("services/mcp/McpServerServiceTeardownTest.kt", [
            ("    fun setUp() {\n", "    fun setUp() {\n" + control_fixture),
            ('        val start = mockk<Intent> { every { action } returns McpServerService.ACTION_START }\n\n        try {',
             '        val start = mockk<Intent> { every { action } returns McpServerService.ACTION_ENABLE_LOCAL }\n\n        try {'),
            ('        val start = mockk<Intent> { every { action } returns McpServerService.ACTION_START }\n        service.onStartCommand',
             '        val start = mockk<Intent> { every { action } returns McpServerService.ACTION_ENABLE_LOCAL }\n        service.onStartCommand'),
        ])
        # Each service lifecycle test owns the shared process status only for
        # its duration. The custom service intentionally retains a startup
        # Error on teardown; it must not contaminate unrelated ViewModel tests.
        test_edit("services/mcp/McpServerServiceTestDoubles.kt", [
            ("import io.mockk.mockk\n",
             """import com.danielealbano.androidremotecontrolmcp.data.model.ServerStatus
import io.mockk.mockk
import kotlinx.coroutines.flow.MutableStateFlow

/** Restore the process-global status after exercising the real service lifecycle. */
@Suppress("UNCHECKED_CAST")
internal fun resetMcpServerStatusForTest() {
    val field = McpServerService::class.java.getDeclaredField("_serverStatus")
    field.isAccessible = true
    (field.get(null) as MutableStateFlow<ServerStatus>).value = ServerStatus.Stopped
}
"""),
        ])
        for lifecycle_test in ("McpServerServiceLanguageTest.kt", "McpServerServiceTeardownTest.kt"):
            test_edit("services/mcp/" + lifecycle_test, [
                ("    fun tearDown() = unmockkAll()",
                 """    fun tearDown() {
        unmockkAll()
        resetMcpServerStatusForTest()
    }"""),
            ])
        test_edit("services/mcp/McpServerServiceTeardownTest.kt", [
            ("// Waits for the start to end and leaves the shared status at Stopped for the next tests, even on a failure",
             "// Wait for the start to end; the test fixture restores the shared status after teardown."),
        ])
        # Keep a failed precondition from leaving a blocked coroutine behind.
        test_edit("services/mcp/McpServerServiceTeardownTest.kt", [
            ("        assertTrue(busy.await(START_TIMEOUT_MS, TimeUnit.MILLISECONDS))",
             """        if (!busy.await(START_TIMEOUT_MS, TimeUnit.MILLISECONDS)) {
            goOn.countDown()
            service.onDestroy()
            assertTrue(false, "Start did not reach the listener validation")
        }"""),
        ])
        report["shell_interlock_overlay"] = "applied"
        # v1.14.0.1: an external activity (e.g. PackageInstaller) may open on
        # a separate MuMu display. Follow the verified foreground on fresh
        # reads, not the package that happened to launch ARC previously.
        main_ns = new / "app/src/main/kotlin/com/danielealbano/androidremotecontrolmcp"
        service_file = main_ns / "services/accessibility/McpAccessibilityService.kt"
        service = service_file.read_text(encoding="utf8")
        def replace_exact(source, before, after):
            if source.count(before) != 1:
                raise RuntimeError("Display focus migration anchor missing or ambiguous: " + before[:120])
            return source.replace(before, after, 1)
        start = "    // Only use a different display when a matching accessible application window exists.\n"
        end = "    /** Global actions cannot target a display through the public Android API. */"
        if service.count(start) != 1 or service.count(end) != 1:
            raise RuntimeError("Display selector anchors changed")
        first = service.index(start)
        last = service.index(end, first)
        service = service[:first] + """    /**
     * The OS can expose multiple independently focused displays. Use the
     * active root only to disambiguate those candidates; do not guess a
     * background app or a default display when foreground is unknown.
     */
    private fun foregroundWindow(
        all: android.util.SparseArray<out List<AccessibilityWindowInfo>>,
        pendingPackage: String? = null,
    ): ForegroundWindow {
        val candidates = buildList {
            for (index in 0 until all.size()) {
                val displayId = all.keyAt(index)
                for (window in all.valueAt(index)) {
                    if (window.type == AccessibilityWindowInfo.TYPE_APPLICATION ||
                        window.type == AccessibilityWindowInfo.TYPE_SYSTEM
                    ) {
                        add(ForegroundWindow(
                            displayId, window.id, window.root?.packageName?.toString(),
                            window.isFocused, window.isActive,
                        ))
                    }
                }
            }
        }
        return chooseForegroundWindow(candidates, rootInActiveWindow?.windowId, pendingPackage)
            ?: throw IllegalStateException("Foreground display is unavailable or ambiguous; read the screen again")
    }

    @Synchronized
    private fun resolveDisplayId(): Int {
        if (!isMultiDisplay()) {
            updateSelectedDisplay(Display.DEFAULT_DISPLAY)
            requestedPackage = null
            return Display.DEFAULT_DISPLAY
        }
        return acceptForeground(foregroundWindow(getWindowsOnAllDisplays(), requestedPackage))
    }

    private fun acceptForeground(window: ForegroundWindow): Int {
        check(displayManager().getDisplay(window.displayId) != null) { "Foreground display disappeared" }
        updateSelectedDisplay(window.displayId)
        // A launch is a one-shot assertion, not a permanent package pin.
        requestedPackage = null
        return window.displayId
    }

""" + service[last:]
        service = replace_exact(service, "    // An explicit launch pins the package, not a transient MuMu display number.",
            "    // An explicit launch must be observed once before normal foreground following resumes.")
        service = replace_exact(service, """        if (isMultiDisplay() && requestedPackage != null) {
            val target = requestedPackage
            val present = getWindowsOnAllDisplays().get(id)?.any {
                it.type == AccessibilityWindowInfo.TYPE_APPLICATION && it.root?.packageName?.toString() == target
            } == true
            if (!present) throw IllegalStateException("Target app moved or closed; read the screen again")
        }""", """        if (isMultiDisplay()) {
            val foreground = foregroundWindow(getWindowsOnAllDisplays(), requestedPackage)
            // A coordinate/action/capture must not silently jump to another display.
            check(foreground.displayId == id) { "Foreground display changed; read the screen again" }
        }""")
        service = replace_exact(service, """        else getAccessibilityWindows().let { list ->
            (list.firstOrNull { it.isFocused } ?: list.firstOrNull { it.isActive }
                ?: list.firstOrNull { it.type == AccessibilityWindowInfo.TYPE_APPLICATION })?.root
        }""", """        else {
            val all = getWindowsOnAllDisplays()
            val foreground = foregroundWindow(all, requestedPackage)
            check(foreground.displayId == getSelectedDisplayId()) { "Foreground display changed; read the screen again" }
            all.get(foreground.displayId)?.firstOrNull { it.id == foreground.windowId }?.root
        }""")
        service = replace_exact(service, """    fun getAccessibilityWindows(): List<AccessibilityWindowInfo> =
        try {
            if (!isMultiDisplay()) {
                updateSelectedDisplay(Display.DEFAULT_DISPLAY)
                windows ?: emptyList()
            } else {
                val id = resolveDisplayId()
                getWindowsOnAllDisplays().get(id) ?: emptyList()
            }""", """    @Synchronized
    fun getAccessibilityWindows(): List<AccessibilityWindowInfo> =
        try {
            if (!isMultiDisplay()) {
                updateSelectedDisplay(Display.DEFAULT_DISPLAY)
                requestedPackage = null
                windows ?: emptyList()
            } else {
                val all = getWindowsOnAllDisplays()
                val id = acceptForeground(foregroundWindow(all, requestedPackage))
                all.get(id).orEmpty()
            }""")
        service = replace_exact(service, """        else getWindowsOnAllDisplays().get(getSelectedDisplayId())
            ?.firstOrNull { it.type == AccessibilityWindowInfo.TYPE_APPLICATION &&
                (requestedPackage == null || it.root?.packageName?.toString() == requestedPackage) }
            ?.root?.packageName?.toString()""", """        else getRootNode()?.packageName?.toString()""")
        service = replace_exact(service, "    fun getCurrentPackageName(): String? =",
            """    // The protection check must not re-target a pending gesture. Inspect
    // the actual foreground without changing selected display or its cache.
    @Synchronized
    internal fun protectionWindows(): List<AccessibilityWindowInfo> {
        if (!isMultiDisplay()) return windows.orEmpty()
        val all = getWindowsOnAllDisplays()
        val foreground = foregroundWindow(all)
        return all.get(foreground.displayId).orEmpty()
    }

    fun getCurrentPackageName(): String? =""")
        service_file.write_text(service, encoding="utf8")
        protection_file = main_ns / "privacy/ProtectedApps.kt"
        protection = protection_file.read_text(encoding="utf8")
        protection = replace_exact(protection, """            val visible = service.getAccessibilityWindows()
                .filter { it.type == AccessibilityWindowInfo.TYPE_APPLICATION }
                .map { it.root?.packageName?.toString() }
            val active = service.getRootNode()?.packageName?.toString()""", """            val windows = service.protectionWindows()
            val visible = windows
                .filter { it.type == AccessibilityWindowInfo.TYPE_APPLICATION }
                .map { it.root?.packageName?.toString() }
            val active = (windows.firstOrNull { it.isFocused } ?: windows.firstOrNull { it.isActive })
                ?.root?.packageName?.toString()""")
        protection_file.write_text(protection, encoding="utf8")
        # A small pure selector makes focus rules testable without emulating
        # framework window objects or requiring a device.
        focus_path = main_ns / "services/accessibility/ForegroundWindow.kt"
        if focus_path.exists():
            raise RuntimeError("ForegroundWindow.kt already exists")
        focus_path.write_text("""package com.danielealbano.androidremotecontrolmcp.services.accessibility

internal data class ForegroundWindow(
    val displayId: Int,
    val windowId: Int,
    val packageName: String?,
    val focused: Boolean,
    val active: Boolean,
)

/**
 * Never filter to the requested package first: that would mistake a
 * background window for the current foreground. A pending launch may be
 * confirmed only after its foreground is visible and identifiable.
 */
internal fun chooseForegroundWindow(
    windows: List<ForegroundWindow>,
    activeRootId: Int?,
    pendingPackage: String? = null,
): ForegroundWindow? {
    val focused = windows.filter { it.focused }
    val candidates = focused.ifEmpty { windows.filter { it.active } }
    val chosen = candidates.singleOrNull()
        ?: candidates.singleOrNull { it.windowId == activeRootId }
        ?: return null
    return chosen.takeIf {
        !it.packageName.isNullOrBlank() && (pendingPackage == null || pendingPackage == it.packageName)
    }
}
""", encoding="utf8")
        focus_test = test_ns / "services/accessibility/ForegroundWindowTest.kt"
        if focus_test.exists():
            raise RuntimeError("ForegroundWindowTest.kt already exists")
        focus_test.write_text("""package com.danielealbano.androidremotecontrolmcp.services.accessibility

import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Assertions.assertNull
import org.junit.jupiter.api.Test

class ForegroundWindowTest {
    private val arc = ForegroundWindow(3, 81, "arc", true, true)
    private val installer = ForegroundWindow(5, 82, "com.android.packageinstaller", true, true)
    private val home = ForegroundWindow(0, 12, "launcher", false, false)

    @Test
    fun confirmedLaunchDoesNotPermanentlyPinPackage() {
        assertEquals(arc, chooseForegroundWindow(listOf(home, arc), 81, "arc"))
        val background = arc.copy(focused = false, active = false)
        assertEquals(installer, chooseForegroundWindow(listOf(home, background, installer), 82))
    }

    @Test
    fun pendingLaunchDoesNotTargetBackgroundApp() {
        assertNull(chooseForegroundWindow(listOf(arc.copy(focused = false, active = false), installer), 82, "arc"))
    }

    @Test
    fun pendingLaunchDoesNotFallBackToHome() {
        assertNull(chooseForegroundWindow(listOf(home.copy(focused = true, active = true)), 12, "arc"))
    }

    @Test
    fun installerClosesAndOriginalAppRegainsFocus() {
        assertEquals(arc, chooseForegroundWindow(listOf(home, arc), 81))
    }

    @Test
    fun activeRootDisambiguatesMultipleFocusedDisplays() {
        assertEquals(installer, chooseForegroundWindow(listOf(arc, installer), 82))
    }

    @Test
    fun ambiguousFocusWithoutMatchingRootFailsClosed() {
        assertNull(chooseForegroundWindow(listOf(arc, installer), null))
        assertNull(chooseForegroundWindow(listOf(arc, installer), 99))
    }

    @Test
    fun uniqueActiveWindowIsUsedWhenNoFocusedWindowExists() {
        val activeInstaller = installer.copy(focused = false)
        assertEquals(activeInstaller, chooseForegroundWindow(listOf(home, activeInstaller), 82))
    }

    @Test
    fun inaccessibleForegroundDoesNotExposeBackground() {
        val inaccessible = installer.copy(packageName = null)
        assertNull(chooseForegroundWindow(listOf(arc.copy(focused = false), inaccessible), 82))
    }

    @Test
    fun noForegroundNeverFallsBackToAnArbitraryDisplay() {
        assertNull(chooseForegroundWindow(listOf(home), 12))
        assertNull(chooseForegroundWindow(emptyList(), null))
    }
}
""", encoding="utf8")
        report["display_focus_overlay"] = "applied"
        # Quick Tunnel creation can succeed before its new public DNS record
        # becomes visible. Keep the HTTP response and tunnel teardown checks
        # mandatory, but allow bounded propagation time on busy CI runners.
        test_edit("integration/CloudflareTunnelIntegrationTest.kt", [
            ("private const val FETCH_MAX_RETRIES = 5", "private const val FETCH_MAX_RETRIES = 10"),
            ("""                if (e is UnknownHostException) {
                    dnsFailures++
                }
""", """                if (e is UnknownHostException) {
                    dnsFailures++
                    // Independently resolve the newly issued public hostname.
                    // Only a real, certificate-verified HTTPS response can
                    // satisfy the existing response assertion.
                    fetchWithIndependentDns(url)?.let { return it }
                }
"""),
            ("""    companion object {
        private const val EXPECTED_RESPONSE_BODY = "tunnel-test-ok"
""", """    private fun fetchWithIndependentDns(url: String): String? {
        val uri = URI(url)
        require(uri.scheme == "https" && uri.host.endsWith(".trycloudflare.com"))
        return try {
            val process = ProcessBuilder(
                "curl", "--fail", "--silent", "--show-error", "--proto", "=https",
                "--connect-timeout", "8", "--max-time", "15",
                "--doh-url", "https://dns.google/dns-query", url,
            ).redirectErrorStream(true).start()
            try {
                if (!process.waitFor(20, TimeUnit.SECONDS)) return null
                val output = process.inputStream.bufferedReader().use { it.readText() }
                if (process.exitValue() == 0) {
                    System.err.println("Live HTTPS verified using independent DNS resolver")
                    output
                } else {
                    System.err.println("Independent DNS/HTTPS check failed: curl exit " + process.exitValue())
                    null
                }
            } finally {
                if (process.isAlive) process.destroyForcibly()
            }
        } catch (e: java.io.IOException) {
            System.err.println("Independent DNS check unavailable")
            null
        }
    }

    companion object {
        private const val EXPECTED_RESPONSE_BODY = "tunnel-test-ok"
"""),
            ("private const val DNS_PROPAGATION_DELAY_MS = 30_000L", "private const val DNS_PROPAGATION_DELAY_MS = 90_000L"),
            ("private const val TUNNEL_TEST_TIMEOUT_SECONDS = 360L", "private const val TUNNEL_TEST_TIMEOUT_SECONDS = 600L"),
        ])
        # Retrying a hostname that was never published cannot repair its
        # DNS record. Replace that Quick Tunnel once, while retaining the
        # end-to-end HTTPS and teardown assertions for a successful run.
        test_edit("integration/CloudflareTunnelIntegrationTest.kt", [
            ("""            // Start the tunnel and wait for it to report Connected status
            val connected = startTunnelWithRetry(localPort)
            val tunnelUrl = connected.endpoints.single().url
            assertTrue(tunnelUrl.startsWith("https://"))
            assertTrue(tunnelUrl.contains(".trycloudflare.com"))
            assertEquals(TunnelProviderType.CLOUDFLARE, connected.providerType)

            // Wait for Cloudflare DNS to propagate the new subdomain record.
            // Without this delay the first lookup may get NXDOMAIN, which the
            // JVM negative-caches, causing all subsequent retries to fail too.
            delay(DNS_PROPAGATION_DELAY_MS)

            // Make an HTTP GET request through the tunnel
            val response = fetchUrlWithRetry(tunnelUrl)
            assertTrue(
                response.contains(EXPECTED_RESPONSE_BODY),
                "Expected response to contain '$EXPECTED_RESPONSE_BODY' but got: $response",
            )

            // Stop the tunnel and verify status returns to Disconnected
            provider.stop()
            assertEquals(TunnelStatus.Disconnected, provider.status.value)
""", """            // A missing DNS record may be specific to one newly issued
            // Quick Tunnel. Close it before requesting a replacement.
            for (attempt in 1..2) {
                val connected = startTunnelWithRetry(localPort)
                val tunnelUrl = connected.endpoints.single().url
                assertTrue(tunnelUrl.startsWith("https://"))
                assertTrue(tunnelUrl.contains(".trycloudflare.com"))
                assertEquals(TunnelProviderType.CLOUDFLARE, connected.providerType)
                delay(DNS_PROPAGATION_DELAY_MS)
                try {
                    val response = fetchUrlWithRetry(tunnelUrl)
                    assertTrue(
                        response.contains(EXPECTED_RESPONSE_BODY),
                        "Expected response to contain '$EXPECTED_RESPONSE_BODY' but got: $response",
                    )
                    return@runBlocking
                } catch (e: UnpublishedTunnelDns) {
                    System.err.println("Quick Tunnel DNS unavailable on allocation $attempt: " + e.message)
                    if (attempt == 2) throw e
                } finally {
                    provider.stop()
                    assertEquals(TunnelStatus.Disconnected, provider.status.value)
                }
                provider = CloudflareTunnelProvider(binaryResolver = binaryResolver)
            }
            fail<Unit>("No Quick Tunnel passed end-to-end HTTPS verification")
"""),
            ("""            abort<Unit>("$summary (the DNS name of the tunnel never resolved)")""",
             """            throw UnpublishedTunnelDns("$summary (the DNS name of the tunnel never resolved)")"""),
            ("""    private fun fetchWithIndependentDns(url: String): String? {""",
             """    private class UnpublishedTunnelDns(message: String) : java.io.IOException(message)

    private fun fetchWithIndependentDns(url: String): String? {"""),
            ("private const val FETCH_MAX_RETRIES = 10", "private const val FETCH_MAX_RETRIES = 6"),
            ("private const val DNS_PROPAGATION_DELAY_MS = 90_000L", "private const val DNS_PROPAGATION_DELAY_MS = 45_000L"),
            ("private const val TUNNEL_TEST_TIMEOUT_SECONDS = 600L", "private const val TUNNEL_TEST_TIMEOUT_SECONDS = 1000L"),
        ])
        # Do not infer a provider outage from curl exit 6 alone. Verify the
        # exact newly allocated hostname against two independent HTTPS DNS
        # resolvers, with a positive control, while the tunnel is still live.
        test_edit("integration/CloudflareTunnelIntegrationTest.kt", [
            ("import kotlinx.coroutines.withTimeoutOrNull\n",
             """import kotlinx.coroutines.withTimeoutOrNull
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
"""),
            ("""                    System.err.println("Quick Tunnel DNS unavailable on allocation $attempt: " + e.message)
                    if (attempt == 2) throw e""",
             """                    System.err.println("Quick Tunnel DNS unavailable on allocation $attempt: " + e.message)
                    val host = URI(tunnelUrl).host
                    if (!confirmUnpublishedDns(host)) {
                        throw AssertionError("DNS publication failure could not be independently proven", e)
                    }
                    System.err.println("Quick Tunnel DNS publication proof allocation=$attempt host=$host cloudflare=3 google=3 control=ok")
                    if (attempt == 2) throw e"""),
            ("""                } finally {
                    provider.stop()
                    assertEquals(TunnelStatus.Disconnected, provider.status.value)
                }
                provider = CloudflareTunnelProvider(binaryResolver = binaryResolver)""",
             """                } finally {
                    provider.stop()
                    assertEquals(TunnelStatus.Disconnected, provider.status.value)
                    System.err.println("Quick Tunnel allocation stopped=$attempt")
                }
                provider = CloudflareTunnelProvider(binaryResolver = binaryResolver)"""),
            ("""    private class UnpublishedTunnelDns(message: String) : java.io.IOException(message)
""",
             """    private class UnpublishedTunnelDns(message: String) : java.io.IOException(message)

    private fun confirmUnpublishedDns(host: String): Boolean {
        if (!host.matches(Regex("[a-z0-9-]+[.]trycloudflare[.]com"))) return false
        val control = "region1.v2.argotunnel.com"
        val resolvers = listOf(
            "https://cloudflare-dns.com/dns-query",
            "https://dns.google/resolve",
        )
        return resolvers.all { resolver ->
            queryDns(resolver, control) == 0 && queryDns(resolver, host) == 3
        }
    }

    // Return only a verified positive A answer or an explicit NXDOMAIN.
    // Transport errors, malformed responses, SERVFAIL, and mismatched
    // questions are not evidence that a DNS record was never published.
    private fun queryDns(resolver: String, host: String): Int? {
        return try {
            val process = ProcessBuilder(
                "curl", "--fail", "--silent", "--show-error", "--proto", "=https",
                "--connect-timeout", "8", "--max-time", "15", "--get",
                "--header", "Accept: application/dns-json",
                "--data-urlencode", "name=$host",
                "--data-urlencode", "type=A", resolver,
            ).redirectError(ProcessBuilder.Redirect.DISCARD).start()
            try {
                if (!process.waitFor(20, TimeUnit.SECONDS) || process.exitValue() != 0) return null
                val body = process.inputStream.bufferedReader().use { it.readText() }
                val result = Json.parseToJsonElement(body).jsonObject
                val question = result["Question"]?.jsonArray?.singleOrNull()?.jsonObject ?: return null
                if (question["name"]?.jsonPrimitive?.contentOrNull?.trimEnd('.') != host ||
                    question["type"]?.jsonPrimitive?.intOrNull != 1
                ) return null
                val status = result["Status"]?.jsonPrimitive?.intOrNull ?: return null
                val answers = result["Answer"]?.jsonArray.orEmpty()
                when {
                    status == 3 && answers.isEmpty() -> 3
                    status == 0 && answers.any { it.jsonObject["type"]?.jsonPrimitive?.intOrNull == 1 } -> 0
                    else -> null
                }
            } finally {
                if (process.isAlive) process.destroyForcibly()
            }
        } catch (e: java.io.IOException) {
            null
        } catch (e: IllegalArgumentException) {
            null
        } catch (e: IllegalStateException) {
            null
        }
    }
"""),
        ])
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
