"""Strict source overlay for the v1.14 port. No device access or publication."""
from pathlib import Path
import xml.etree.ElementTree as ET

NS = Path("app/src/main/kotlin/com/danielealbano/androidremotecontrolmcp")
TEST = Path("app/src/test/kotlin/com/danielealbano/androidremotecontrolmcp")


def edit(root, path, pairs):
    p = root / path
    s = p.read_text(encoding="utf-8")
    for old, new in pairs:
        if s.count(old) != 1:
            raise RuntimeError(f"Unexpected shell overlay anchor: {path}: {old[:100]!r}")
        s = s.replace(old, new, 1)
    p.write_text(s, encoding="utf-8")


def add(root, path, content):
    p = root / path
    if p.exists():
        raise RuntimeError(f"Unexpected existing shell overlay file: {path}")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")


def apply(root):
    edit(root, NS / "privacy/ProtectedApps.kt", [
        ("import kotlinx.serialization.json.JsonObject",
         "import kotlinx.coroutines.flow.MutableStateFlow\nimport kotlinx.coroutines.flow.asStateFlow\nimport kotlinx.serialization.json.JsonObject"),
        ("    @Volatile private var unavailable = false",
         """    @Volatile private var unavailable = false
    // Fail closed until the local protection preferences have been read.
    private val mutableProtectionActive = MutableStateFlow(true)
    val protectionActive = mutableProtectionActive.asStateFlow()"""),
        ("    fun initialize(context: Context) {",
         "    @Synchronized\n    fun initialize(context: Context) {"),
        ("            selected = preferences(context).getStringSet(KEY, emptySet()).orEmpty().toSet()",
         """            selected = preferences(context).getStringSet(KEY, emptySet()).orEmpty().toSet()
            unavailable = false
            mutableProtectionActive.value = selected.isNotEmpty()"""),
        ("            unavailable = true\n        }",
         "            unavailable = true\n            mutableProtectionActive.value = true\n        }"),
        ("    fun save(context: Context, value: Set<String>): Boolean {",
         "    @Synchronized\n    fun save(context: Context, value: Set<String>): Boolean {"),
        ("""        if (!runCatching { preferences(context).edit().putStringSet(KEY, copy).commit() }.getOrDefault(false)) return false
        selected = copy
        return true""",
         """        if (copy.isNotEmpty()) mutableProtectionActive.value = true
        if (!runCatching { preferences(context).edit().putStringSet(KEY, copy).commit() }.getOrDefault(false)) {
            mutableProtectionActive.value = selected.isNotEmpty()
            return false
        }
        selected = copy
        mutableProtectionActive.value = copy.isNotEmpty()
        return true"""),
    ])
    edit(root, NS / "data/model/ShellConfig.kt", [
        ("    val limits: Map<ShellLimit, Int> = emptyMap(),\n) {",
         "    val limits: Map<ShellLimit, Int> = emptyMap(),\n    val enabled: Boolean = false,\n) {"),
    ])
    edit(root, NS / "data/repository/ShellSettings.kt", [
        ("interface ShellSettings {", "interface ShellSettings {\n    suspend fun updateShellEnabled(enabled: Boolean)\n"),
    ])
    edit(root, NS / "data/repository/ShellSettingsImpl.kt", [
        ('internal val SHELL_ELEVATION_ENABLED_KEY =',
         'internal val SHELL_ENABLED_KEY = booleanPreferencesKey("arc_shell_enabled")\ninternal val SHELL_ELEVATION_ENABLED_KEY ='),
        ("    ShellConfig(\n        elevationEnabled",
         "    ShellConfig(\n        enabled = prefs[SHELL_ENABLED_KEY] ?: false,\n        elevationEnabled"),
        ("    ) : ShellSettings {\n        override suspend fun updateShellElevationEnabled",
         """    ) : ShellSettings {
        override suspend fun updateShellEnabled(enabled: Boolean) {
            dataStore.edit { prefs ->
                val old = prefs[SHELL_ENABLED_KEY] ?: false
                prefs[SHELL_ENABLED_KEY] = enabled
                settingsChangeLogger.submitToggle(
                    SHELL_ENABLED_KEY.name, old, enabled,
                    R.string.arc_shell_access, R.string.log_setting_allowed, R.string.log_setting_disallowed,
                )
            }
        }

        override suspend fun updateShellElevationEnabled"""),
    ])
    add(root, NS / "services/shell/ShellAccessPolicy.kt", """package com.danielealbano.androidremotecontrolmcp.services.shell

import com.danielealbano.androidremotecontrolmcp.data.repository.SettingsRepository
import com.danielealbano.androidremotecontrolmcp.mcp.McpToolException
import com.danielealbano.androidremotecontrolmcp.privacy.ProtectedApps
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.distinctUntilChanged

internal object ShellAccessPolicy {
    fun allowed(requested: Boolean, privacy: Boolean, appProtection: Boolean): Boolean =
        requested && !privacy && !appProtection

    fun states(repository: SettingsRepository): Flow<Boolean> =
        combine(repository.serverConfig, ProtectedApps.protectionActive) { config, apps ->
            allowed(config.shellConfig.enabled, config.privacyModeConfig.enabled, apps)
        }.distinctUntilChanged()

    suspend fun current(repository: SettingsRepository): Boolean {
        val config = repository.getServerConfig()
        return allowed(config.shellConfig.enabled, config.privacyModeConfig.enabled, ProtectedApps.protectionActive.value)
    }

    suspend fun requireAllowed(repository: SettingsRepository) {
        if (!current(repository)) {
            throw McpToolException.PermissionDenied(
                "Shell access is disabled. Both protection modes must be off and Shell must be enabled in settings.",
            )
        }
    }

    suspend fun <T> guard(accessAllowed: suspend () -> Boolean, action: suspend () -> T): T {
        suspend fun check() {
            if (!accessAllowed()) throw McpToolException.PermissionDenied(
                "Shell access is disabled. Both protection modes must be off and Shell must be enabled in settings.",
            )
        }
        check()
        val result = action()
        check()
        return result
    }
}
""")
    edit(root, NS / "mcp/tools/ShellTools.kt", [
        ("    val timeSource: TimeSource = TimeSource.Monotonic,\n)",
         "    val timeSource: TimeSource = TimeSource.Monotonic,\n    internal val accessAllowed: suspend () -> Boolean = { ShellAccessPolicy.current(settingsRepository) },\n)"),
        ("import com.danielealbano.androidremotecontrolmcp.services.shell.ShellAuthorizationRequest",
         "import com.danielealbano.androidremotecontrolmcp.services.shell.ShellAccessPolicy\nimport com.danielealbano.androidremotecontrolmcp.services.shell.ShellAuthorizationRequest"),
        ("inputSchema = ShellToolDescriptions.runSchema(background),\n        ) { request -> execute(request.arguments) }",
         "inputSchema = ShellToolDescriptions.runSchema(background),\n        ) { request -> ShellAccessPolicy.guard(context.accessAllowed) { execute(request.arguments) } }"),
        ("inputSchema = ShellToolDescriptions.outputSchema(toolNamePrefix),\n        ) { request -> execute(request.arguments) }",
         "inputSchema = ShellToolDescriptions.outputSchema(toolNamePrefix),\n        ) { request -> ShellAccessPolicy.guard(context.accessAllowed) { execute(request.arguments) } }"),
        ("inputSchema = ShellToolDescriptions.killSchema(),\n        ) { request -> execute(request.arguments) }",
         "inputSchema = ShellToolDescriptions.killSchema(),\n        ) { request -> ShellAccessPolicy.guard(context.accessAllowed) { execute(request.arguments) } }"),
        ("inputSchema = ShellToolDescriptions.emptySchema(),\n        ) { _ -> execute() }",
         "inputSchema = ShellToolDescriptions.emptySchema(),\n        ) { _ -> ShellAccessPolicy.guard(context.accessAllowed) { execute() } }"),
    ])
    edit(root, NS / "services/shell/ShellProcessManager.kt", [
        ("    private val clock: () -> Long,\n) : ShellProcessManager {",
         "    private val clock: () -> Long,\n    private val accessAllowed: suspend () -> Boolean = { true },\n) : ShellProcessManager {"),
        ("        System::currentTimeMillis,\n    )",
         "        System::currentTimeMillis,\n        { ShellAccessPolicy.current(settingsRepository) },\n    )"),
        ("    override fun open() {", "    @Synchronized\n    override fun open() {"),
        ("    override fun shutdown() {", "    @Synchronized\n    override fun shutdown() {"),
        ("        val process = register(launch, config)\n        try {",
         """        if (!accessAllowed()) throw McpToolException.PermissionDenied("Shell access is disabled")
        val process = register(launch, config)
        try {"""),
        ("    private fun register(\n", "    @Synchronized\n    private fun register(\n"),
        ("    private suspend fun spawnAndWatch(process: ShellProcess) {\n        val launch",
         """    private suspend fun spawnAndWatch(process: ShellProcess) {
        if (!accessAllowed() || !accepting || process !in table.all()) {
            process.stop(ShellProcessState.KILLED)
            throw failStart(process, McpToolException.PermissionDenied("Shell access is disabled"))
        }
        val launch"""),
        ("        if (!accepting) process.stop(ShellProcessState.KILLED)",
         "        if (!accessAllowed() || !accepting || process !in table.all()) process.stop(ShellProcessState.KILLED)"),
    ])
    edit(root, NS / "services/shell/ShellLifecycle.kt", [
        ("import com.danielealbano.androidremotecontrolmcp.services.shell.approval.ElevationApprovalCoordinator",
         """import com.danielealbano.androidremotecontrolmcp.data.repository.SettingsRepository
import com.danielealbano.androidremotecontrolmcp.di.IoDispatcher
import com.danielealbano.androidremotecontrolmcp.services.shell.approval.ElevationApprovalCoordinator
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.collect
import kotlinx.coroutines.launch"""),
        ("""class ShellLifecycleImpl
    @Inject
    constructor(
        private val processManager: ShellProcessManager,
        private val approvals: ElevationApprovalCoordinator,
        private val scratchDirectory: ShellScratchDirectory,
    ) : ShellLifecycle {
        override fun onServerStart() {
            scratchDirectory.reset()
            approvals.open()
            processManager.open()
        }

        override fun onServerStopping() {
            approvals.close()
        }

        override fun onServerStop() {
            approvals.close()
            processManager.shutdown()
        }
    }""",
         """class ShellLifecycleImpl internal constructor(
    private val processManager: ShellProcessManager,
    private val approvals: ElevationApprovalCoordinator,
    private val scratchDirectory: ShellScratchDirectory,
    private val access: Flow<Boolean>,
    dispatcher: CoroutineDispatcher,
) : ShellLifecycle {
    @Inject
    constructor(
        processManager: ShellProcessManager,
        approvals: ElevationApprovalCoordinator,
        scratchDirectory: ShellScratchDirectory,
        settingsRepository: SettingsRepository,
        @IoDispatcher dispatcher: CoroutineDispatcher,
    ) : this(processManager, approvals, scratchDirectory, ShellAccessPolicy.states(settingsRepository), dispatcher)

    private val scope = CoroutineScope(SupervisorJob() + dispatcher)
    private var observation: Job? = null
    private var generation = 0L
    private var running = false

    @Synchronized
    override fun onServerStart() {
        observation?.cancel()
        val epoch = ++generation
        running = true
        scratchDirectory.reset()
        approvals.close()
        processManager.shutdown()
        observation = scope.launch {
            try {
                access.collect { allowed -> applyAccess(epoch, allowed) }
            } finally {
                applyAccess(epoch, false)
            }
        }
    }

    @Synchronized
    private fun applyAccess(epoch: Long, allowed: Boolean) {
        if (!running || generation != epoch) return
        if (allowed) {
            approvals.open()
            processManager.open()
        } else {
            approvals.close()
            processManager.shutdown()
        }
    }

    @Synchronized
    override fun onServerStopping() {
        running = false
        generation++
        observation?.cancel()
        observation = null
        approvals.close()
    }

    @Synchronized
    override fun onServerStop() {
        onServerStopping()
        processManager.shutdown()
    }
}"""),
    ])
    edit(root, NS / "ui/viewmodels/ShellSettingsViewModel.kt", [
        ("import com.danielealbano.androidremotecontrolmcp.di.IoDispatcher",
         "import com.danielealbano.androidremotecontrolmcp.di.IoDispatcher\nimport com.danielealbano.androidremotecontrolmcp.privacy.ProtectedApps"),
        ("import kotlinx.coroutines.flow.asStateFlow",
         "import kotlinx.coroutines.flow.asStateFlow\nimport kotlinx.coroutines.flow.combine"),
        ("        private val limitEditor =",
         """        val protectionBlocked: StateFlow<Boolean> =
            combine(settingsRepository.serverConfig, ProtectedApps.protectionActive) { config, apps ->
                config.privacyModeConfig.enabled || apps
            }.stateIn(viewModelScope, SharingStarted.WhileSubscribed(FLOW_TIMEOUT_MS), true)

        fun setShellEnabled(enabled: Boolean) {
            viewModelScope.launch(ioDispatcher) {
                if (enabled && (settingsRepository.getServerConfig().privacyModeConfig.enabled ||
                        ProtectedApps.protectionActive.value)
                ) return@launch
                settingsRepository.updateShellEnabled(enabled)
            }
        }

        private val limitEditor ="""),
    ])
    edit(root, NS / "ui/screens/settings/ShellSettingsScreen.kt", [
        ("import androidx.compose.foundation.layout.Column", "import androidx.compose.foundation.layout.Column\nimport androidx.compose.foundation.layout.Row"),
        ("import androidx.compose.material3.Text", "import androidx.compose.material3.Switch\nimport androidx.compose.material3.Text"),
        ("import androidx.compose.ui.Modifier", "import androidx.compose.ui.Alignment\nimport androidx.compose.ui.Modifier"),
        ("    val config by viewModel.shellConfig.collectAsStateWithLifecycle()",
         "    val config by viewModel.shellConfig.collectAsStateWithLifecycle()\n    val protectionBlocked by viewModel.protectionBlocked.collectAsStateWithLifecycle()"),
        ("            ShellElevationSection(",
         """            Row(
                modifier = Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(
                    stringResource(R.string.arc_shell_access),
                    modifier = Modifier.weight(1f),
                    style = MaterialTheme.typography.titleMedium,
                )
                Switch(
                    checked = config.enabled && !protectionBlocked,
                    onCheckedChange = viewModel::setShellEnabled,
                    enabled = !protectionBlocked,
                )
            }
            Text(
                stringResource(R.string.arc_shell_access_description),
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            Spacer(Modifier.height(4.dp))
            Text(
                stringResource(R.string.arc_shell_access_requirement),
                style = MaterialTheme.typography.bodySmall,
                color = if (protectionBlocked) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant,
            )
            Spacer(Modifier.height(24.dp))
            if (config.enabled && !protectionBlocked) {
            ShellElevationSection("""),
        ("            ShellLimitsSection(fields = fields, onChange = viewModel::updateLimit)\n",
         "            ShellLimitsSection(fields = fields, onChange = viewModel::updateLimit)\n            }\n"),
    ])
    for locale, strings in (
        ("values", {
            "arc_shell_access": "Android shell commands",
            "arc_shell_access_description": "Run commands on this device remotely to inspect system information and manage files.",
            "arc_shell_access_requirement": "Available only when Privacy Mode and App Protection are both off.",
        }),
        ("values-ko", {
            "arc_shell_access": "Android 셸 명령 실행",
            "arc_shell_access_description": "기기에서 원격으로 명령을 실행해 시스템 정보를 확인하고 파일을 관리합니다.",
            "arc_shell_access_requirement": "개인정보 보호 모드와 앱 보호 모드가 모두 꺼져 있어야 사용할 수 있습니다.",
        }),
    ):
        p = root / "app/src/main/res" / locale / "strings.xml"
        tree = ET.parse(p)
        existing = {e.get("name") for e in tree.getroot()}
        if existing.intersection(strings):
            raise RuntimeError("Duplicate shell access resource")
        for name, value in strings.items():
            ET.SubElement(tree.getroot(), "string", {"name": name}).text = value
        ET.indent(tree.getroot(), space="    ")
        tree.write(p, encoding="utf-8", xml_declaration=True)

    add(root, TEST / "services/shell/ShellAccessPolicyTest.kt", """package com.danielealbano.androidremotecontrolmcp.services.shell

import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Test

class ShellAccessPolicyTest {
    @Test
    fun `shell requires opt-in and both protections off`() {
        for (enabled in listOf(false, true)) {
            for (privacy in listOf(false, true)) {
                for (apps in listOf(false, true)) {
                    assertEquals(
                        enabled && !privacy && !apps,
                        ShellAccessPolicy.allowed(enabled, privacy, apps),
                        "enabled=$enabled privacy=$privacy apps=$apps",
                    )
                }
            }
        }
    }
}
""")
    edit(root, TEST / "services/shell/ShellLifecycleTest.kt", [
        ("import org.junit.jupiter.api.DisplayName", """import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import org.junit.jupiter.api.DisplayName"""),
        ('@DisplayName("ShellLifecycleImpl")', '@OptIn(ExperimentalCoroutinesApi::class)\n@DisplayName("ShellLifecycleImpl")'),
        ("    private val lifecycle = ShellLifecycleImpl(processManager, approvals, scratchDirectory)",
         """    private val allowed = MutableStateFlow(true)
    private val lifecycle =
        ShellLifecycleImpl(processManager, approvals, scratchDirectory, allowed, UnconfinedTestDispatcher())"""),
        ("            scratchDirectory.reset()\n            approvals.open()",
         "            scratchDirectory.reset()\n            approvals.close()\n            processManager.shutdown()\n            approvals.open()"),
        ("    fun `stopping closes the approvals only`() {",
         """    fun `changing protection closes approval and stops existing commands`() {
        lifecycle.onServerStart()
        allowed.value = false
        verify(exactly = 2) { approvals.close() }
        verify(exactly = 2) { processManager.shutdown() }
        allowed.value = true
        verify(exactly = 2) { processManager.open() }
        lifecycle.onServerStop()
    }

    @Test
    fun `stopping closes the approvals only`() {"""),
    ])
    edit(root, TEST / "integration/ShellToolsIntegrationTest.kt", [
        ("import com.danielealbano.androidremotecontrolmcp.services.shell.ShellCommandAuthorizerImpl",
         "import com.danielealbano.androidremotecontrolmcp.services.shell.ShellAccessPolicy\nimport com.danielealbano.androidremotecontrolmcp.services.shell.ShellCommandAuthorizerImpl"),
        ("    private var config = ServerConfig()",
         "    private var config = ServerConfig(shellConfig = ShellConfig(enabled = true))\n    @Volatile private var appProtectionActive = false"),
        ('            "/scratch",\n        )\n    private val deps',
         '''            "/scratch",
            accessAllowed = {
                ShellAccessPolicy.allowed(config.shellConfig.enabled, config.privacyModeConfig.enabled, appProtectionActive)
            },
        )
    private val deps'''),
        ("    private companion object {",
         """    @Test
    fun `every shell tool rejects access whenever protection or the master switch blocks it`() =
        runBlocking {
            val tools = listOf("exec", "start", "output", "kill", "list")
            McpIntegrationTestHelper.withTestApplication(deps) { client, _ ->
                for ((enabled, privacy, apps) in listOf(
                    Triple(false, false, false),
                    Triple(true, true, false),
                    Triple(true, false, true),
                    Triple(true, true, true),
                )) {
                    config = config.copy(
                        shellConfig = config.shellConfig.copy(enabled = enabled),
                        privacyModeConfig = config.privacyModeConfig.copy(enabled = privacy),
                    )
                    appProtectionActive = apps
                    for (tool in tools) {
                        val response = client.callTool(name = "android_shell_$tool", arguments = emptyMap())
                        assertEquals(true, response.isError)
                        assertTrue(response.text().contains("Shell access is disabled"), response.text())
                    }
                }
                config = config.copy(
                    shellConfig = config.shellConfig.copy(enabled = true),
                    privacyModeConfig = config.privacyModeConfig.copy(enabled = false),
                )
                appProtectionActive = false
                assertEquals("ok", client.exec("printf ok").json()["output"]?.jsonPrimitive?.content)
            }
        }

    private companion object {"""),
    ])
    edit(root, TEST / "data/repository/ShellSettingsImplTest.kt", [
        ("        assertFalse(config.elevationEnabled)", "        assertFalse(config.enabled)\n        assertFalse(config.elevationEnabled)"),
        ("    fun `syncShizukuProvider applies the stored elevation switch`() =",
         """    fun `master switch is persisted independently of elevation`() =
        testScope.runTest {
            settings.updateShellEnabled(true)
            assertTrue(config().enabled)
            assertFalse(config().elevationEnabled)
            settings.updateShellEnabled(false)
            assertFalse(config().enabled)
        }

    @Test
    fun `syncShizukuProvider applies the stored elevation switch`() ="""),
    ])
