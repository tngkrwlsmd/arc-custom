"""In-app private-release download/install flow and unified About UI."""
from pathlib import Path
import sys
import re
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape
from apply_patch import edit, NS

def write_new(path, content):
    if path.exists():
        raise RuntimeError(f"Unexpected existing source: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8", newline="\n")

def set_existing_string(root, locale, name, value):
    path = root/"app/src/main/res"/locale/"strings.xml"
    text = path.read_text(encoding="utf-8")
    pattern = re.compile(r'(<string name="' + re.escape(name) + r'">).*?(</string>)', re.S)
    text, count = pattern.subn(lambda match: match.group(1) + escape(value) + match.group(2), text, count=1)
    if count != 1:
        raise RuntimeError(f"Expected one existing {locale} string: {name}")
    if locale == "values" and name == "update_banner_text":
        text = text.replace(
            'What a screen reader speaks for update_banner_text, which adds its own "double tap to open in browser"',
            'What a screen reader speaks for update_banner_text; the banner opens the in-app update controls',
        )
    path.write_text(text, encoding="utf-8", newline="\n")

def main(root):
    edit(root, NS/"services/update/GithubReleaseChecker.kt", [
        ('import javax.inject.Inject','import android.content.Context\nimport dagger.hilt.android.qualifiers.ApplicationContext\nimport javax.inject.Inject',"context import",1),
        ('        // One OkHttp-backed client reused across checks','        @Inject\n        @ApplicationContext\n        lateinit var updateContext: Context\n\n        // One OkHttp-backed client reused across checks',"token context",1),
        ('                            header(HttpHeaders.UserAgent, USER_AGENT)','                            header(HttpHeaders.UserAgent, USER_AGENT)\n                            if (::updateContext.isInitialized) {\n                                PrivateUpdateAccess.read(updateContext)?.let { header(HttpHeaders.Authorization, "Bearer $it") }\n                            }',"repository read authorization",1),
        ('            HttpClient(OkHttp) {','            HttpClient(OkHttp) {\n                followRedirects = false',"disable API redirects",1),
        ('https://api.github.com/repos/danielealbano/android-remote-control-mcp/releases/latest','https://api.github.com/repos/tngkrwlsmd/arc-custom/releases/latest',"custom release endpoint",1),
        ('Logger.w(TAG, "Update check failed: \u0024{e.message}")','Logger.w(TAG, "Update check failed")',"terse update error",1),
    ])

    edit(root, NS/"ui/screens/AboutScreen.kt", [
        ('import android.net.Uri','import android.net.Uri\nimport android.provider.Settings',"install settings imports",1),
        ('import androidx.annotation.StringRes','import androidx.activity.compose.rememberLauncherForActivityResult\nimport androidx.activity.result.contract.ActivityResultContracts\nimport androidx.annotation.StringRes\nimport androidx.compose.foundation.text.KeyboardOptions',"activity result imports",1),
        ('import androidx.compose.material3.CircularProgressIndicator','import androidx.compose.material3.AlertDialog\nimport androidx.compose.material3.CircularProgressIndicator\nimport androidx.compose.material3.FilledTonalButton\nimport androidx.compose.material3.LocalContentColor\nimport androidx.compose.material3.OutlinedTextField\nimport androidx.compose.material3.TextButton',"update access dialog imports",1),
        ('import androidx.compose.runtime.getValue','import androidx.compose.runtime.getValue\nimport androidx.compose.runtime.mutableStateOf\nimport androidx.compose.runtime.remember\nimport androidx.compose.runtime.setValue\nimport androidx.compose.ui.text.input.KeyboardType\nimport androidx.compose.ui.text.input.PasswordVisualTransformation',"dialog state imports",1),
        ('import com.danielealbano.androidremotecontrolmcp.ui.viewmodels.UpdateViewModel','import com.danielealbano.androidremotecontrolmcp.services.update.PrivateUpdateAccess\nimport com.danielealbano.androidremotecontrolmcp.ui.viewmodels.UpdateInstallUiState\nimport com.danielealbano.androidremotecontrolmcp.ui.viewmodels.UpdateViewModel',"install state import",1),
        ('''            UpdateSettingsSection(
                viewModel = updateViewModel,
                onOpenUrl = { url ->
                    // No-op if the device has no browser to handle ACTION_VIEW (never crash).
                    runCatching { context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url))) }
                },
            )''','''            UpdateSettingsSection(viewModel = updateViewModel)''',"native update section",1),
        ('''private fun UpdateSettingsSection(
    viewModel: UpdateViewModel,
    onOpenUrl: (String) -> Unit,
) {''','''private fun UpdateSettingsSection(
    viewModel: UpdateViewModel,
) {''',"remove external update navigation",1),
        ('    val checkState by viewModel.checkState.collectAsStateWithLifecycle()\n','''    val checkState by viewModel.checkState.collectAsStateWithLifecycle()
    val availableUpdate by viewModel.availableUpdate.collectAsStateWithLifecycle()
    val installState by viewModel.installState.collectAsStateWithLifecycle()
    val context = LocalContext.current
    val installPermissionLauncher =
        rememberLauncherForActivityResult(ActivityResultContracts.StartActivityForResult()) {
            if (context.packageManager.canRequestPackageInstalls()) {
                val pending = (viewModel.checkState.value as? UpdateCheckUiState.UpdateFound)?.update
                    ?: viewModel.availableUpdate.value
                pending?.let(viewModel::installUpdate)
            }
        }
''',"update state and permission launcher",1),
        ('''    Spacer(Modifier.height(8.dp))
    OutlinedButton(
        onClick = viewModel::checkNow,
        enabled = checkState !is UpdateCheckUiState.Checking,
    ) {
        if (checkState is UpdateCheckUiState.Checking) {
            val checking = stringResource(R.string.about_update_checking)
            CircularProgressIndicator(
                modifier = Modifier.size(18.dp).semantics { contentDescription = checking },
                strokeWidth = 2.dp,
            )
        } else {
            Text(stringResource(R.string.about_check_updates_button))
        }
    }''','''    Spacer(Modifier.height(8.dp))
    Row(
        modifier = Modifier.fillMaxWidth(),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Column(modifier = Modifier.weight(1f)) {
            Text(
                stringResource(R.string.about_check_updates_button),
                style = MaterialTheme.typography.bodyLarge,
            )
            Text(
                stringResource(R.string.arc_update_check_summary),
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
        Spacer(Modifier.size(8.dp))
        OutlinedButton(
            onClick = viewModel::checkNow,
            enabled = checkState !is UpdateCheckUiState.Checking,
        ) {
            if (checkState is UpdateCheckUiState.Checking) {
                val checking = stringResource(R.string.about_update_checking)
                CircularProgressIndicator(
                    modifier = Modifier.size(18.dp).semantics { contentDescription = checking },
                    strokeWidth = 2.dp,
                )
            } else {
                Text(stringResource(R.string.arc_update_check_action))
            }
        }
    }''',"manual check row",1),
        ('''    UpdateCheckStatusText(state = checkState, onOpenUrl = onOpenUrl)
}''','''    UpdateCheckStatusText(state = checkState)

    val updateToInstall = (checkState as? UpdateCheckUiState.UpdateFound)?.update ?: availableUpdate
    if (updateToInstall != null) {
        Spacer(Modifier.height(8.dp))
        Row(
            modifier = Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Column(modifier = Modifier.weight(1f)) {
                Text(
                    stringResource(R.string.arc_update_install_title, updateToInstall.versionName),
                    style = MaterialTheme.typography.bodyLarge,
                )
                Text(
                    stringResource(R.string.arc_update_install_summary),
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
            Spacer(Modifier.size(8.dp))
            FilledTonalButton(
                onClick = {
                    if (!context.packageManager.canRequestPackageInstalls()) {
                        installPermissionLauncher.launch(
                            Intent(
                                Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                                Uri.parse("package:${context.packageName}"),
                            ),
                        )
                    } else {
                        viewModel.installUpdate(updateToInstall)
                    }
                },
                enabled = installState != UpdateInstallUiState.Downloading,
            ) {
                if (installState == UpdateInstallUiState.Downloading) {
                    CircularProgressIndicator(
                        modifier = Modifier.size(18.dp),
                        color = LocalContentColor.current,
                        strokeWidth = 2.dp,
                    )
                } else {
                    Text(
                        stringResource(
                            if (installState == UpdateInstallUiState.PermissionRequired) {
                                R.string.arc_update_install_permission
                            } else {
                                R.string.arc_update_install_button
                            },
                        ),
                    )
                }
            }
        }
        when (installState) {
            UpdateInstallUiState.Downloading -> Text(
                stringResource(R.string.arc_update_downloading),
                style = MaterialTheme.typography.bodyMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            UpdateInstallUiState.PermissionRequired -> Text(
                stringResource(R.string.arc_update_permission_required),
                style = MaterialTheme.typography.bodyMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            UpdateInstallUiState.AwaitingConfirmation -> Text(
                stringResource(R.string.arc_update_awaiting_confirmation),
                style = MaterialTheme.typography.bodyMedium,
                color = MaterialTheme.colorScheme.primary,
            )
            UpdateInstallUiState.Failed -> Text(
                stringResource(R.string.arc_update_failed),
                style = MaterialTheme.typography.bodyMedium,
                color = MaterialTheme.colorScheme.error,
            )
            UpdateInstallUiState.Idle -> Unit
        }
    }

    Spacer(Modifier.height(8.dp))
    PrivateReleaseAccessSection()
}''',"in-app install action",1),
        ('''private fun UpdateCheckStatusText(
    state: UpdateCheckUiState,
    onOpenUrl: (String) -> Unit,
) {''','''private fun UpdateCheckStatusText(
    state: UpdateCheckUiState,
) {''',"status without browser action",1),
        ('''    val openLink = stringResource(R.string.a11y_action_open_link)
    Box(
        modifier =
            Modifier
                .then(
                    if (found != null) {
                        Modifier.clickable(onClickLabel = openLink) { onOpenUrl(found.update.releaseUrl) }
                    } else {
                        Modifier
                    },
                ).clearAndSetSemantics {''','''    Box(
        modifier = Modifier.clearAndSetSemantics {''',"remove release page click",1),
    ])

    edit(root, NS/"ui/screens/AboutScreen.kt", [
        ("""    // node's content on any content change from it. The click goes before the clearing modifier: semantics are
    // collected from the end of the chain back, and clearAndSetSemantics drops what comes after it.""", """    // node's content on any content change from it; the status itself is informational, not a navigation link.""", "status semantics comment", 1),
    ])

    section_file = Path(__file__).with_name("PrivateReleaseAccessSection.kt.txt")
    with (root/NS/"ui/screens/AboutScreen.kt").open("a", encoding="utf-8") as stream:
        stream.write(section_file.read_text(encoding="utf-8"))

    edit(root, NS/"ui/screens/MainScreen.kt", [
        ('import android.content.Intent\n','',"remove browser intent",1),
        ('import android.net.Uri\n','',"remove browser URI",1),


        ('''                    onClick = {
                        // No-op if the device has no browser to handle ACTION_VIEW (never crash).
                        runCatching { context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(update.releaseUrl))) }
                    },''','''                    onClick = { selectedTabRoute = TopLevelRoute.About.route },''',"banner opens native update controls",1),
    ])

    edit(root, NS/"ui/components/UpdateAvailableBanner.kt", [
        ('import androidx.compose.material.icons.automirrored.filled.OpenInNew','import androidx.compose.material.icons.automirrored.filled.KeyboardArrowRight',"native navigation icon",1),
        ('val openLink = stringResource(R.string.a11y_action_open_link)','val openLink = stringResource(R.string.arc_update_banner_action)',"banner action label",1),
        ('Icons.AutoMirrored.Filled.OpenInNew','Icons.AutoMirrored.Filled.KeyboardArrowRight',"remove external link icon",1),
        ('opens the release page in the default browser','opens the in-app update controls',"banner behavior documentation",1),
    ])

    edit(root, NS/"ui/components/UpdateAvailableBanner.kt", [
        ('import androidx.compose.material3.Surface','import androidx.compose.material3.ElevatedCard',"use the app's elevated card surface",1),
        ('Compact, full-width band shown at the top of the screen','Compact, full-width card shown at the top of the screen',"banner description",1),
        ('''    Surface(
        onClick = onClick,
        color = MaterialTheme.colorScheme.primaryContainer,
        contentColor = MaterialTheme.colorScheme.onPrimaryContainer,''','''    ElevatedCard(
        onClick = onClick,''',"match the main screen card styling",1),
    ])

    edit(root, NS/"services/update/UpdateNotifier.kt", [
        ('import android.net.Uri\n','',"remove browser URI",1),
        ('import com.danielealbano.androidremotecontrolmcp.R','import com.danielealbano.androidremotecontrolmcp.R\nimport com.danielealbano.androidremotecontrolmcp.ui.MainActivity',"open app from notification",1),
        ('''        override fun notifyUpdateAvailable(
            versionName: String,
            releaseUrl: String,
        ) {''','''        @Suppress("UNUSED_PARAMETER")
        override fun notifyUpdateAvailable(
            versionName: String,
            releaseUrl: String,
        ) {''',"unused release page URL",1),
        ('''                Intent(Intent.ACTION_VIEW, Uri.parse(releaseUrl)).apply {
                    addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                }''','''                Intent(context, MainActivity::class.java).apply {
                    addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP)
                }''',"notification opens app",1),
    ])

    edit(root, NS/"services/update/UpdateNotifier.kt", [
        ('Posts the "update available" notification whose tap opens the release page in the default browser.',
         'Posts the "update available" notification that opens the app for in-app updates.', "notification behavior documentation", 1),
        ('Opens the release page in whatever browser handles it — NOT an in-app WebView.',
         'Opens the app so the user can continue with the in-app update controls.', "notification click documentation", 1),
    ])

    edit(root, NS/"ui/viewmodels/UpdateViewModel.kt", [
        ('import com.danielealbano.androidremotecontrolmcp.services.update.AppVersionProvider','import com.danielealbano.androidremotecontrolmcp.services.update.AppVersionProvider\nimport com.danielealbano.androidremotecontrolmcp.services.update.GithubUpdateInstaller\nimport com.danielealbano.androidremotecontrolmcp.services.update.UpdateInstallResult',"installer imports",1),
        ('''}

/**
 * Backs the in-app update banner''','''}

sealed interface UpdateInstallUiState {
    data object Idle : UpdateInstallUiState
    data object Downloading : UpdateInstallUiState
    data object PermissionRequired : UpdateInstallUiState
    data object AwaitingConfirmation : UpdateInstallUiState
    data object Failed : UpdateInstallUiState
}

/**
 * Backs the in-app update banner''',"install UI state",1),
        ('        versionProvider: AppVersionProvider,\n','        versionProvider: AppVersionProvider,\n        private val installer: GithubUpdateInstaller,\n',"inject APK installer",1),
        ('        val checkState: StateFlow<UpdateCheckUiState> = _checkState.asStateFlow()\n','''        val checkState: StateFlow<UpdateCheckUiState> = _checkState.asStateFlow()

        private val _installState = MutableStateFlow<UpdateInstallUiState>(UpdateInstallUiState.Idle)
        val installState: StateFlow<UpdateInstallUiState> = _installState.asStateFlow()
''',"install state flow",1),
        ('''        companion object {
            private const val TAG = "MCP:UpdateViewModel"''','''        fun installUpdate(update: AvailableUpdate) {
            if (_installState.value == UpdateInstallUiState.Downloading) return
            _installState.value = UpdateInstallUiState.Downloading
            viewModelScope.launch {
                _installState.value =
                    try {
                        when (installer.downloadAndInstall(update.versionName)) {
                            UpdateInstallResult.PermissionRequired -> UpdateInstallUiState.PermissionRequired
                            UpdateInstallResult.ConfirmationRequested -> UpdateInstallUiState.AwaitingConfirmation
                        }
                    } catch (@Suppress("TooGenericExceptionCaught") e: Exception) {
                        Logger.w(TAG, "Update download or installation failed")
                        UpdateInstallUiState.Failed
                    }
            }
        }

        companion object {
            private const val TAG = "MCP:UpdateViewModel"''',"download and install action",1),
    ])

    edit(root, NS/"services/update/SemanticVersion.kt", [
        ('    val preRelease: String = "",','    val preRelease: String = "",\n    val revision: Int = 0,',"patch revision field",1),
        ('compareValuesBy(this, other, { it.major }, { it.minor }, { it.patch })','compareValuesBy(this, other, { it.major }, { it.minor }, { it.patch }, { it.revision })',"revision ordering",1),
        ('fun toCoreString(): String = "$major.$minor.$patch"','fun toCoreString(): String = if (revision == 0) "$major.$minor.$patch" else "$major.$minor.$patch.$revision"',"preserve patch revision",1),
        ('Regex("""^v?(\\d+)\\.(\\d+)\\.(\\d+)(?:-([0-9A-Za-z.-]+))?(?:\\+([0-9A-Za-z.-]+))?$""")','Regex("""^v?(\\d+)\\.(\\d+)\\.(\\d+)(?:\\.(\\d+))?(?:-([0-9A-Za-z.-]+))?(?:\\+([0-9A-Za-z.-]+))?$""")',"four component version regex",1),
        ('            val patch = match.groupValues[3].toIntOrNull()\n            return if (major != null && minor != null && patch != null) {\n                SemanticVersion(major, minor, patch, preRelease = match.groupValues[4])','''            val patch = match.groupValues[3].toIntOrNull()
            val revision = if (match.groupValues[4].isEmpty()) 0 else match.groupValues[4].toIntOrNull()
            return if (major != null && minor != null && patch != null && revision != null) {
                SemanticVersion(major, minor, patch, preRelease = match.groupValues[5], revision = revision)''',"parse patch revision",1),
    ])
    edit(root, Path("app/src/test/kotlin/com/danielealbano/androidremotecontrolmcp/services/update/SemanticVersionTest.kt"), [
        ('''    @Test
    fun `ignores build metadata for parsing`() {''','''    @Test
    fun `parses an app patch revision`() {
        assertEquals(SemanticVersion(1, 13, 0, revision = 1), SemanticVersion.parse("v1.13.0.1"))
    }

    @Test
    fun `app patch revision sorts below the next upstream patch`() {
        assertTrue(SemanticVersion.parse("1.13.0.1")!! < SemanticVersion.parse("1.13.1")!!)
    }

    @Test
    fun `ignores build metadata for parsing`() {''',"patch revision tests",1),
        ('''    @Test
    fun `toCoreString drops prefix and suffixes`() {
        assertEquals("1.11.0", SemanticVersion.parse("v1.11.0-dev.3+abc")!!.toCoreString())
    }''','''    @Test
    fun `toCoreString drops prefix and suffixes`() {
        assertEquals("1.11.0", SemanticVersion.parse("v1.11.0-dev.3+abc")!!.toCoreString())
        assertEquals("1.13.0.1", SemanticVersion.parse("v1.13.0.1+build")!!.toCoreString())
    }''',"revision string test",1),
    ])

    edit(root, Path("app/src/test/kotlin/com/danielealbano/androidremotecontrolmcp/ui/viewmodels/UpdateViewModelTest.kt"), [
        ('import com.danielealbano.androidremotecontrolmcp.services.update.AppVersionProvider','import com.danielealbano.androidremotecontrolmcp.services.update.AppVersionProvider\nimport com.danielealbano.androidremotecontrolmcp.services.update.GithubUpdateInstaller\nimport com.danielealbano.androidremotecontrolmcp.services.update.UpdateInstallResult',"installer test imports",1),
        ('    private lateinit var versionProvider: AppVersionProvider\n','    private lateinit var versionProvider: AppVersionProvider\n    private lateinit var installer: GithubUpdateInstaller\n',"installer test mock",1),
        ('        versionProvider = mockk()\n','        versionProvider = mockk()\n        installer = mockk()\n',"installer mock setup",1),
        ('viewModel = UpdateViewModel(settings, coordinator, versionProvider)','viewModel = UpdateViewModel(settings, coordinator, versionProvider, installer)',"view model constructor",1),
        ('val vm = UpdateViewModel(settings, coordinator, versionProvider)','val vm = UpdateViewModel(settings, coordinator, versionProvider, installer)',"secondary view model constructor",1),
        ('''    @Test
    fun `availableUpdate reflects the repository value`() =''','''    @Test
    fun `installUpdate maps a completed download to the system confirmation state`() =
        runTest {
            val update = AvailableUpdate("1.11.0", releaseUrl)
            coEvery { installer.downloadAndInstall("1.11.0") } returns UpdateInstallResult.ConfirmationRequested
            viewModel.installUpdate(update)
            assertEquals(UpdateInstallUiState.AwaitingConfirmation, viewModel.installState.value)
        }

    @Test
    fun `installUpdate maps missing install permission`() =
        runTest {
            val update = AvailableUpdate("1.11.0", releaseUrl)
            coEvery { installer.downloadAndInstall("1.11.0") } returns UpdateInstallResult.PermissionRequired
            viewModel.installUpdate(update)
            assertEquals(UpdateInstallUiState.PermissionRequired, viewModel.installState.value)
        }

    @Test
    fun `availableUpdate reflects the repository value`() =''',"installer state tests",1),
    ])

    edit(root, Path("app/build.gradle.kts"), [
        ('''dependencies {
    // ngrok-java host native library packaged as JAR for classpath-based loading.
    // Runtime.load() uses Class.getResourceAsStream() to extract the .so/.dylib,
    // so the native library must be inside a JAR on the classpath (not a loose directory).
    testRuntimeOnly(files("../vendor/ngrok-java/ngrok-java-native/target/ngrok-java-native-host.jar"))
}''', '''// Native tunnel host-runtime integration is not exercised by the Android JVM unit tests.''', "omit host-native integration runtime from JVM unit tests", 1),
    ])

    manifest=root/"app/src/main/AndroidManifest.xml"
    m=manifest.read_text(encoding="utf-8")
    anchor='<uses-permission android:name="android.permission.INTERNET" />'
    if m.count(anchor)!=1: raise RuntimeError("Manifest network permission anchor changed")
    m=m.replace(anchor,anchor+'\n    <uses-permission android:name="android.permission.REQUEST_INSTALL_PACKAGES" />')
    anchor='''        <!-- Main Activity -->
        <activity'''
    if m.count(anchor)!=1: raise RuntimeError("Manifest activity anchor changed")
    m=m.replace(anchor,'''        <receiver
            android:name=".services.update.UpdateInstallReceiver"
            android:exported="false" />

        <!-- Main Activity -->
        <activity''')
    manifest.write_text(m,encoding="utf-8",newline="\n")

    resources = {
        "values": {
            "arc_update_access": "Update access",
            "arc_update_access_summary": "Manage private update access",
            "arc_update_access_help": "To use in-app updates, enter a fine-grained GitHub token limited to tngkrwlsmd/arc-custom with Contents: Read-only permission. The token is encrypted on this device.",
            "arc_update_access_label": "Read-only token",
            "arc_update_access_save": "Save",
            "arc_update_access_remove": "Remove token",
            "arc_update_access_cancel": "Cancel",
            "arc_update_access_error": "Could not save the token. Check that it is a fine-grained GitHub token.",
            "arc_update_check_summary": "Check whether a newer version is available.",
            "arc_update_check_action": "Check",
            "arc_update_install_title": "Install v%1$s",
            "arc_update_install_summary": "Downloads the update and verifies its signature before Android asks you to confirm.",
            "arc_update_install_button": "Install",
            "arc_update_install_permission": "Allow",
            "arc_update_downloading": "Downloading and verifying the update…",
            "arc_update_awaiting_confirmation": "Approve the update in the Android installation dialog.",
            "arc_update_permission_required": "Allow this app to install updates from this device.",
            "arc_update_failed": "The update could not be downloaded or verified. Check update access and your network.",
            "arc_update_banner_action": "Open update options",
        },
        "values-ko": {
            "arc_update_access": "업데이트 접근 권한",
            "arc_update_access_summary": "비공개 업데이트 저장소 연결 관리",
            "arc_update_access_help": "GitHub 세부 권한 토큰을 입력하세요. tngkrwlsmd/arc-custom 저장소만 선택하고 Contents 권한은 읽기 전용으로 설정해야 합니다. 토큰은 이 기기에서 암호화해 보관합니다.",
            "arc_update_access_label": "읽기 전용 토큰",
            "arc_update_access_save": "저장",
            "arc_update_access_remove": "토큰 제거",
            "arc_update_access_cancel": "취소",
            "arc_update_access_error": "토큰을 저장할 수 없습니다. GitHub 세부 권한 토큰인지 확인하세요.",
            "arc_update_check_summary": "새 버전이 있는지 확인합니다.",
            "arc_update_check_action": "확인",
            "arc_update_install_title": "v%1$s 업데이트 설치",
            "arc_update_install_summary": "업데이트를 내려받고 서명과 무결성을 확인한 뒤 Android 설치 확인 화면을 엽니다.",
            "arc_update_install_button": "설치",
            "arc_update_install_permission": "허용",
            "arc_update_downloading": "업데이트를 내려받고 무결성을 확인하는 중입니다…",
            "arc_update_awaiting_confirmation": "Android 설치 확인 화면에서 업데이트 설치를 승인하세요.",
            "arc_update_permission_required": "이 앱이 업데이트를 설치할 수 있도록 권한을 허용하세요.",
            "arc_update_failed": "업데이트를 내려받거나 검증하지 못했습니다. 접근 권한과 네트워크를 확인하세요.",
            "arc_update_banner_action": "업데이트 옵션 열기",
        }
    }
    set_existing_string(root, "values", "about_update_found", "Version %1$s is available")
    set_existing_string(root, "values-ko", "about_update_found", "v%1$s 업데이트를 사용할 수 있습니다.")
    set_existing_string(root, "values", "notification_update_available_body", "Update v%1$s is available. Open the app to install it.")
    set_existing_string(root, "values", "update_banner_text", "Update v%1$s is available — tap to open update options")
    set_existing_string(root, "values-ko", "notification_update_available_body", "v%1$s 업데이트를 사용할 수 있습니다. 앱을 열어 설치하세요.")
    set_existing_string(root, "values-ko", "update_banner_text", "v%1$s 업데이트를 설치할 수 있습니다 · 눌러서 진행")

    for locale, strings in resources.items():
        target = root/"app/src/main/res"/locale/"arc_custom_update.xml"
        if target.exists(): raise RuntimeError(f"Unexpected custom resources: {target}")
        r=ET.Element("resources")
        for name,value in strings.items(): ET.SubElement(r,"string",name=name).text=value
        ET.indent(r,space="    ")
        ET.ElementTree(r).write(target,encoding="utf-8",xml_declaration=True)

    base = Path(__file__).parent
    write_new(root/NS/"services/update/PrivateUpdateAccess.kt",
              (base/"PrivateUpdateAccess.kt").read_text(encoding="utf-8"))
    write_new(root/NS/"services/update/GithubUpdateInstaller.kt",
              (base/"GithubUpdateInstaller.kt").read_text(encoding="utf-8"))
    write_new(root/NS/"services/update/UpdateInstallReceiver.kt",
              (base/"UpdateInstallReceiver.kt").read_text(encoding="utf-8"))
    print("In-app authenticated update download, signature verification, Android install prompt and native UI applied.")

if __name__=="__main__":
    main(Path(sys.argv[1]).resolve())
