"""Reviewed conflict resolutions for the pinned two upstream revisions.

Do not auto-select a side for unreviewed conflicts. Every decision is tied to
the exact diff3 file fingerprint so a changed conflict fails the migration.
"""
import hashlib
import re
from pathlib import PurePosixPath

BLOCK = re.compile(r"^<<<<<<< UPSTREAM_1\.14\n(.*?)^\|\|\|\|\|\|\| BASE_1\.13\n(.*?)^=======\n(.*?)^>>>>>>> CUSTOM_1\.13\n", re.M | re.S)

# The hash identifies the complete merged file, not merely the conflict marker.
# U = upstream, C = customized, B = both non-overlapping additions.
REVIEWS = {
    "McpApplication.kt": ("b6abf0ce86781141e0fef14972476eb310eb2c615bd26dcd90849829f9c3197d", ["B", "B", "channels", "U"]),
    "ServerStatus.kt": ("16428329ea6f8cb27bc73519cc31fb5e65662c6dc2a21a468959928b9d9e1a3d", ["B"]),
    "StorageLocation.kt": ("5f0ee9c9b2bdfa0a4df01a43afc9bcd8ca73d861da1c31204f238443cf76630f", ["B"]),
    "AppModule.kt": ("96ab3bc5f09134809cb17cf295e528254cbcb44ecdccebae4f56a03c998ebce9", ["model_store"]),
    "PrivacyModeManager.kt": ("7ef35cf60de262c27f779af05526240b7776c391740b168a0d3788e1242c8005", ["runner_import"]),
    "PrivacyModeManagerTest.kt": ("4ed8918d616512d13ba3a1f2981cb26a37ee84668bd9ba1e5689a778df028504", ["runner_import"]),
    "PrivacyModelDownloader.kt": ("0e9da6a9c3a5a3227451498bf96ed5cc2fffd863649c7da243c0166fb34d5a35", ["C"]),
    "ActionExecutorImpl.kt": ("a9ff75474c3041a455e2f7b7585cf458e21e42fcd8e500c54a52ffa993a8e241", ["B"]),
    "AboutScreen.kt": ("eef5a4f562ce7335594be56427db49436ff38ffcd412a4f4673f2d250374859e", ["B"]),
    "PermissionsSettingsScreen.kt": ("1517dff83339bf04916a98900f32748520ca1a1340791281b4a5dce676fde62f", ["U"]),
    "PrivacySettingsScreen.kt": ("c5ff8caa66cbcd848ca88cfa0b301e6739865de2c0627a2420df88117f2c72f6", ["C", "privacy_ui_imports", "C", "rate_helper"]),
    "ServerLogRepositoryImplTest.kt": ("34b6c7e04059b52f52386a461916a807eac634e501b1cd9f18946132eedbf7f2", ["log_repo", "log_rotate"]),
    "ActionExecutorImplTest.kt": ("6ac8dd9df1791867e8f8899cd41a49a028c3d5d052faf7a18ea6854b25581e86", ["B"]),
    "CloudflareTunnelProviderTest.kt": ("e73726d1e0832fb2b61a9166aba738436983523b388e74be5574cbee052a2690", ["B", "U"]),
}

def replace_once(text, old, new):
    if text.count(old) != 1:
        raise ValueError("Reviewed source anchor changed: " + old[:100])
    return text.replace(old, new, 1)

def choose(action, upstream, base, custom):
    if action == "U":
        return upstream
    if action == "C":
        return custom
    if action == "B":
        return upstream + custom
    if action == "channels":
        # v1.14 centralizes localized channels. Restore the custom updater and
        # protected-app preferences after the official channels exist.
        return upstream + "\n".join(line for line in custom.splitlines()
                                      if "createNotificationChannels()" not in line) + "\n"
    if action == "model_store":
        return replace_once(upstream, "PrivacyModelStore(context.filesDir)", "PrivacyModelStore(context.filesDir, PrivacyModelAssets.NEWMEAN_LARGE)")
    if action == "runner_import":
        return custom.replace("import kotlinx.coroutines.CancellationException\n", "") + "import com.danielealbano.androidremotecontrolmcp.utils.uiText\n" + ("import kotlinx.coroutines.CancellationException\n" if "CancellationException" in custom else "")
    if action == "privacy_ui_imports":
        return upstream.replace("import java.text.Collator\n", "") + custom
    if action == "rate_helper":
        # Keep the upstream generic formatter and its unit test. Remove the
        # stale hard-coded measured-rate table and its screen, not the test.
        start = upstream.index("/** [percent]")
        return "\n" + upstream[start:]
    if action == "log_repo":
        return upstream.replace('ServerLogSegmentedStore(File(tempDir, "logs"))', "newStore()")
    if action == "log_rotate":
        return upstream.replace('ServerLogSegmentedStore(File(tempDir, "logs"), 3, 2)', "newStore(3, 2)")
    raise ValueError("Unknown resolution " + action)

def dedupe_imports(text):
    seen = set()
    out = []
    for line in text.splitlines(keepends=True):
        if line.startswith("import "):
            if line in seen:
                continue
            seen.add(line)
        out.append(line)
    return "".join(out)

def resolve(path, data):
    name = PurePosixPath(path).name
    if name not in REVIEWS:
        return None
    expected, actions = REVIEWS[name]
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError("Reviewed conflict fingerprint changed: " + path)
    text = data.decode("utf8")
    matches = list(BLOCK.finditer(text))
    if len(matches) != len(actions):
        raise ValueError("Unexpected conflict count: " + path)
    action_iter = iter(actions)
    text = BLOCK.sub(lambda m: choose(next(action_iter), *m.groups()), text)
    if name == "PermissionsSettingsScreen.kt":
        # Retain the upstream adaptive narrow-screen/RTL layout. Insert our
        # actual status display and pending-state icon inside its slots.
        text = replace_once(text,
            "imageVector = if (isEnabled) Icons.Default.CheckCircle else Icons.Default.Error,",
            """imageVector = when {
                            isEnabled -> Icons.Default.CheckCircle
                            pending -> Icons.Default.Warning
                            else -> Icons.Default.Error
                        },""")
        text = replace_once(text,
            "tint = if (isEnabled) enabledColor() else disabledColor(),",
            """tint = when {
                            isEnabled -> enabledColor()
                            pending -> MaterialTheme.colorScheme.tertiary
                            else -> disabledColor()
                        },""")
        text = replace_once(text,
            "                        Text(text = label, style = MaterialTheme.typography.bodyLarge)\n",
            """                        Text(text = label, style = MaterialTheme.typography.bodyLarge)
                        if (statusText != null) {
                            Text(
                                text = statusText,
                                style = MaterialTheme.typography.bodySmall,
                                color = if (isEnabled) enabledColor() else MaterialTheme.colorScheme.onSurfaceVariant,
                            )
                        }
""")
    if name == "PrivacyModelDownloader.kt":
        # The legacy custom downloader's atomic move must happen only once.
        # Keep upstream's translated failure for an IOException from that move.
        text = replace_once(text,
            """                    Files.move(part.toPath(), target.toPath(), StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING)
                    Result.success(Unit)""",
            """                    try {
                        Files.move(part.toPath(), target.toPath(), StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING)
                        Result.success(Unit)
                    } catch (e: java.io.IOException) {
                        part.delete()
                        Result.failure(
                            ModelFileException(
                                "rename failed for ${asset.fileName}",
                                uiText(R.string.privacy_reason_save_failed, asset.fileName),
                            ).apply { initCause(e) },
                        )
                    }""")
    text = dedupe_imports(text)
    if "<<<<<<< " in text or "||||||| " in text or ">>>>>>> " in text:
        raise ValueError("Unresolved marker: " + path)
    return text.encode("utf8")
