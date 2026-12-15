"""Strict source patcher for ARC FOSS. Unrecognized upstream changes stop the build."""
from pathlib import Path
import re, sys, xml.etree.ElementTree as ET, copy, json

BASE = Path(__file__).resolve().parent
NS = Path("app/src/main/kotlin/com/danielealbano/androidremotecontrolmcp")
OLD = "com.danielealbano.androidremotecontrolmcp"
NEW = OLD + ".ko"

def replace(s, old, new, label, count=1):
    if s.count(old) != count:
        raise RuntimeError(f"{label}: expected {count} anchors, found {s.count(old)}")
    return s.replace(old,new)

def edit(root, path, edits):
    p=root/path
    s=p.read_text(encoding="utf-8")
    for old,new,label,count in edits:
        s=replace(s,old,new,label,count)
    p.write_text(s,encoding="utf-8",newline="\n")

def apply_translation(root):
    # The original text must be unchanged, not just the resource key.
    en=ET.parse(BASE/"baseline-en.xml").getroot()
    ko=ET.parse(BASE/"baseline-ko.xml").getroot()
    current=ET.parse(root/"app/src/main/res/values/strings.xml").getroot()
    def key(e): return (e.tag,e.get("name"))
    def value(e): return (e.text or "",tuple((x.tag,tuple(sorted(x.attrib.items())),value(x)) for x in e))
    enmap={key(e):e for e in en}; komap={key(e):e for e in ko}
    by_value={}
    for k,e in enmap.items():
        if k in komap:
            by_value.setdefault((e.tag,value(e)),[]).append(komap[k])
    output=ET.Element("resources")
    missing=[]
    for e in current:
        k=key(e)
        if e.get("translatable")=="false":
            continue
        ref=enmap.get(k); tr=komap.get(k)
        if ref is None or tr is None or value(ref)!=value(e):
            hits=by_value.get((e.tag,value(e)),[])
            if hits and all(value(t)==value(hits[0]) for t in hits):
                tr=hits[0]
            else:
                missing.append({"name":e.get("name"),"type":e.tag,"source":ET.tostring(e,encoding="unicode")})
                continue
        t=copy.deepcopy(tr); t.set("name",e.get("name"))
        if e.get("name") in ("app_name","share_target_label"):
            t.text="Android Remote Control MCP (KO)"
        output.append(t)
    report=root/"translation-review.json"
    report.write_text(json.dumps(missing,ensure_ascii=False,indent=2),encoding="utf-8")
    if missing: raise RuntimeError(f"{len(missing)} new/changed resource(s); review {report}")
    ET.indent(output,space="    ")
    dest=root/"app/src/main/res/values-ko/strings.xml"
    if dest.exists(): raise RuntimeError("Upstream now contains Korean resources; merge review required")
    dest.parent.mkdir(parents=True,exist_ok=True)
    ET.ElementTree(output).write(dest,encoding="utf-8",xml_declaration=True)
    # Different launcher name even if the phone language is not Korean.
    edit(root,Path("app/src/main/res/values/strings.xml"),[
       ('<string name="app_name">Android Remote Control MCP</string>','<string name="app_name">Android Remote Control MCP (KO)</string>',"app label",1),
       ('<string name="share_target_label">Android Remote Control MCP</string>','<string name="share_target_label">Android Remote Control MCP (KO)</string>',"share label",1)])
    # Keep the upstream baseline intact; override the model-specific text after translation validation.
    edit(root,Path("app/src/main/res/values/strings.xml"),[
       ('<string name="privacy_consent_message">Privacy Mode needs a ~154 MB detection model, downloaded once from Hugging Face (the open-source ai4privacy model) and verified by checksum. Continue?</string>',
        '<string name="privacy_consent_message">Privacy Mode needs the Newmean PII Large Q4 model and tokenizer (~21.5 MB total), downloaded once from Hugging Face and verified by checksum. Continue?</string>',"privacy consent text",1)])
    print(f"Korean resource entries: {len(output)}")

def apply_display(root):
    a=NS/"services/accessibility/McpAccessibilityService.kt"
    edit(root,a,[
      ("import android.graphics.PixelFormat","import android.graphics.PixelFormat\nimport android.hardware.display.DisplayManager\nimport android.util.DisplayMetrics", "imports",1),
      ("    private var currentActivityName: String? = null","""    private var currentActivityName: String? = null

    // Keep the tree, geometry, screenshot and gesture on the same logical display.
    // An explicit launch pins the package, not a transient MuMu display number.
    @Volatile private var requestedPackage: String? = null
    @Volatile private var selectedDisplayId: Int? = null
    @Volatile private var displayGeneration: Long = 0L

    @Synchronized
    fun selectTargetPackage(packageId: String) {
        requestedPackage = packageId
        selectedDisplayId = null
        displayGeneration++
        invalidateCache(nodeCache)
    }

    private fun displayManager(): DisplayManager =
        getSystemService(Context.DISPLAY_SERVICE) as DisplayManager

    private fun isMultiDisplay(): Boolean = displayManager().displays.size > 1

    // Only use a different display when a matching accessible application window exists.
    // Never fall back to display 0 for a missing pinned app in multi-display mode.
    @Synchronized
    private fun resolveDisplayId(): Int {
        if (!isMultiDisplay()) {
            updateSelectedDisplay(Display.DEFAULT_DISPLAY)
            return Display.DEFAULT_DISPLAY
        }
        val all = getWindowsOnAllDisplays()
        val candidates = mutableListOf<Pair<Int, AccessibilityWindowInfo>>()
        for (i in 0 until all.size()) {
            val id = all.keyAt(i)
            for (window in all.valueAt(i)) {
                if (window.type == AccessibilityWindowInfo.TYPE_APPLICATION) {
                    candidates.add(id to window)
                }
            }
        }
        val target = requestedPackage
        val eligible = if (target == null) candidates else
            candidates.filter { (_, window) -> window.root?.packageName?.toString() == target }
        val chosen = eligible.firstOrNull { (_, w) -> w.isFocused }
            ?: eligible.firstOrNull { (_, w) -> w.isActive }
            ?: eligible.firstOrNull { (id, _) -> id == selectedDisplayId }
            ?: eligible.singleOrNull()
            ?: if (target == null) eligible.firstOrNull { (id, _) -> id == Display.DEFAULT_DISPLAY } else null
        val id = chosen?.first ?: throw IllegalStateException("Target display is unavailable; open the target app again")
        updateSelectedDisplay(id)
        return id
    }

    private fun updateSelectedDisplay(id: Int) {
        if (selectedDisplayId != id) {
            selectedDisplayId = id
            displayGeneration++
            invalidateCache(nodeCache)
        }
    }

    @Synchronized
    fun getSelectedDisplayId(): Int {
        val id = selectedDisplayId ?: return resolveDisplayId()
        if (displayManager().getDisplay(id) == null) {
            throw IllegalStateException("Selected display disappeared; read the screen again")
        }
        if (isMultiDisplay() && requestedPackage != null) {
            val target = requestedPackage
            val present = getWindowsOnAllDisplays().get(id)?.any {
                it.type == AccessibilityWindowInfo.TYPE_APPLICATION && it.root?.packageName?.toString() == target
            } == true
            if (!present) throw IllegalStateException("Target app moved or closed; read the screen again")
        }
        return id
    }
""","display selector",1),
      ("    fun getRootNode(): AccessibilityNodeInfo? = rootInActiveWindow", """    fun getRootNode(): AccessibilityNodeInfo? =
        if (!isMultiDisplay()) rootInActiveWindow
        else getAccessibilityWindows().let { list ->
            (list.firstOrNull { it.isFocused } ?: list.firstOrNull { it.isActive }
                ?: list.firstOrNull { it.type == AccessibilityWindowInfo.TYPE_APPLICATION })?.root
        }""","root on selected display",1),
      ("            windows ?: emptyList()", """            if (!isMultiDisplay()) {
                updateSelectedDisplay(Display.DEFAULT_DISPLAY)
                windows ?: emptyList()
            } else {
                val id = resolveDisplayId()
                getWindowsOnAllDisplays().get(id) ?: emptyList()
            }""","window enumeration",1),
      ("    fun getCurrentPackageName(): String? = currentPackageName", """    fun getCurrentPackageName(): String? =
        if (!isMultiDisplay()) currentPackageName
        else getWindowsOnAllDisplays().get(getSelectedDisplayId())
            ?.firstOrNull { it.type == AccessibilityWindowInfo.TYPE_APPLICATION &&
                (requestedPackage == null || it.root?.packageName?.toString() == requestedPackage) }
            ?.root?.packageName?.toString()""","package metadata",1),
      ("    fun getCurrentActivityName(): String? = currentActivityName", """    fun getCurrentActivityName(): String? =
        if (!isMultiDisplay() || getCurrentPackageName() == currentPackageName) currentActivityName else null""","activity metadata",1),
      ("    fun getScreenInfo(): ScreenInfo {\n        val windowManager", """    @Suppress("DEPRECATION")
    fun getScreenInfo(): ScreenInfo {
        val selected = getSelectedDisplayId()
        if (selected != Display.DEFAULT_DISPLAY) {
            val display = displayManager().getDisplay(selected)
                ?: throw IllegalStateException("Selected display disappeared")
            val metrics = DisplayMetrics()
            display.getRealMetrics(metrics)
            return ScreenInfo(metrics.widthPixels, metrics.heightPixels, metrics.densityDpi,
                if (metrics.widthPixels > metrics.heightPixels) ScreenInfo.ORIENTATION_LANDSCAPE
                else ScreenInfo.ORIENTATION_PORTRAIT, selected, displayGeneration)
        }
        val windowManager""","geometry",1),
      ("            orientation = orientation,\n        )","            orientation = orientation,\n            displayId = selected,\n            displayGeneration = displayGeneration,\n        )","screen metadata",1),
      ("takeScreenshot(Display.DEFAULT_DISPLAY, executor, callback)","takeScreenshot(getSelectedDisplayId(), executor, callback)","screenshot target",1)
    ])
    edit(root,NS/"services/accessibility/ScreenInfo.kt",[
       ("    val orientation: String,\n","    val orientation: String,\n    val displayId: Int = 0,\n    val displayGeneration: Long = 0L,\n","screen identity",1)])
    edit(root,NS/"services/accessibility/ActionExecutorImpl.kt",[
       ("                    .Builder()\n                    .addStroke(","                    .Builder()\n                    .setDisplayId(service.getSelectedDisplayId())\n                    .addStroke(","gesture builder",2),
       ("""            val builder = GestureDescription.Builder()

            for ((pathIndex, points) in paths.withIndex()) {
                if (points.size < 2) {
                    return Result.failure(
                        IllegalArgumentException(
                            "Path $pathIndex must have at least 2 points, has ${points.size}",
                        ),
                    )
                }

                for (point in points) {
                    validateCoordinates(point.x, point.y)?.let { return it }
                }
""","""            // Validate every path before accessing the Android gesture builder or display.
            for ((pathIndex, points) in paths.withIndex()) {
                if (points.size < 2) {
                    return Result.failure(
                        IllegalArgumentException(
                            "Path $pathIndex must have at least 2 points, has ${points.size}",
                        ),
                    )
                }
            }
            for (points in paths) {
                for (point in points) {
                    validateCoordinates(point.x, point.y)?.let { return it }
                }
            }

            val builder = GestureDescription.Builder().setDisplayId(service.getSelectedDisplayId())
            for (points in paths) {
""","custom gestures validate before constructing",1)])
    edit(root,Path("app/src/test/kotlin/com/danielealbano/androidremotecontrolmcp/services/accessibility/ActionExecutorImplTest.kt"),[
       ("""                val result = executor.customGesture(singlePointPath)

                // Assert
                assertTrue(result.isFailure)
                assertTrue(result.exceptionOrNull() is IllegalArgumentException)
            }
""","""                val result = executor.customGesture(singlePointPath)

                // Assert
                assertTrue(result.isFailure)
                assertTrue(result.exceptionOrNull() is IllegalArgumentException)
                verify(exactly = 0) { mockService.getSelectedDisplayId() }
            }

        @Test
        fun customGestureRejectsShortLaterPathBeforeResolvingDisplay() =
            runTest {
                setServiceInstance(mockService)
                val paths = listOf(
                    listOf(GesturePoint(100f, 100f, 0L), GesturePoint(200f, 200f, 100L)),
                    listOf(GesturePoint(100f, 100f, 0L)),
                )
                val result = executor.customGesture(paths)
                assertTrue(result.isFailure)
                assertTrue(result.exceptionOrNull() is IllegalArgumentException)
                verify(exactly = 0) { mockService.getSelectedDisplayId() }
            }
""","custom gesture regression checks",1)])
    edit(root,NS/"services/apps/AppManagerImpl.kt",[
       ("import android.util.Log","import android.util.Log\nimport com.danielealbano.androidremotecontrolmcp.services.accessibility.McpAccessibilityService","app target import",1),
       ("                context.startActivity(intent)\n","                context.startActivity(intent)\n                McpAccessibilityService.instance?.selectTargetPackage(packageId)\n","launch target",1)])
    # Reject a screenshot if the display identity/geometry changed since the tree read.
    edit(root,NS/"mcp/tools/ScreenIntrospectionTools.kt",[
       ("            val bitmapResult =\n                screenCaptureProvider.captureScreenshotBitmap(","""            if (accessibilityServiceProvider.getScreenInfo() != screenInfo) {
                throw McpToolException.ActionFailed("Display changed; read the screen again")
            }
            val bitmapResult =
                screenCaptureProvider.captureScreenshotBitmap(""","screenshot precondition",1),
       ("            // Paint opaque boxes over flagged node bounds BEFORE annotation","""            if (accessibilityServiceProvider.getScreenInfo() != screenInfo) {
                resizedBitmap.recycle()
                throw McpToolException.ActionFailed("Display changed during capture; read the screen again")
            }
            // Paint opaque boxes over flagged node bounds BEFORE annotation""","screenshot postcondition",1)])
    print("MuMu multi-display source patch applied (package selection, screen, screenshot, gestures).")

def main():
    root=Path(sys.argv[1]).resolve()
    apply_translation(root)
    apply_display(root)
    edit(root,Path("app/build.gradle.kts"),[
        ('applicationId = "com.danielealbano.androidremotecontrolmcp"','applicationId = "com.danielealbano.androidremotecontrolmcp.ko"',"separate release ID",1)])
    print("Source patch complete.")
if __name__=="__main__": main()
