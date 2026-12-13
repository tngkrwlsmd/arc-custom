"""Restrict the custom ARC MCP listener to loopback, including old saved settings."""
from pathlib import Path
import sys

root = Path(sys.argv[1]).resolve()
main = root / "app/src/main/kotlin/com/danielealbano/androidremotecontrolmcp"
test = root / "app/src/test/kotlin/com/danielealbano/androidremotecontrolmcp"
changes = {}

def read(path):
    return changes.get(path, path.read_text(encoding="utf-8"))

def replace(path, old, new):
    text = read(path)
    if text.count(old) != 1:
        raise ValueError(f"Unexpected source: {path.name}: {old[:90]}")
    changes[path] = text.replace(old, new)

def cut(path, start, end, new=""):
    text = read(path)
    if text.count(start) != 1 or text.count(end) != 1:
        raise ValueError(f"Unexpected source: {path.name}: {start[:90]}")
    left = text.index(start)
    right = text.index(end, left)
    changes[path] = text[:left] + new + text[right:]

p = main / "data/repository/SettingsRepositoryImpl.kt"
replace(p, '    val bindingAddressName = prefs[BINDING_ADDRESS_KEY] ?: BindingAddress.LOCALHOST.name\n', '')
replace(p, '''        bindingAddress =
            BindingAddress.entries.firstOrNull { it.name == bindingAddressName }
                ?: BindingAddress.LOCALHOST,
        specificBindAddress = prefs[SPECIFIC_BIND_ADDRESS_KEY] ?: "",''',
'''        bindingAddress = BindingAddress.LOCALHOST,
        specificBindAddress = "",''')
replace(p, '                initTunnelLocalPort(prefs, existingInstall)', '''                initTunnelLocalPort(prefs, existingInstall)
                // Run legacy tunnel migration first, then discard obsolete listener settings.
                prefs[BINDING_ADDRESS_KEY] = BindingAddress.LOCALHOST.name
                prefs.remove(SPECIFIC_BIND_ADDRESS_KEY)''')
replace(p, '                bindingAddress.name,\n', '                BindingAddress.LOCALHOST.name,\n')
replace(p, 'logScalarChange(SPECIFIC_BIND_ADDRESS_KEY, "specific_bind_address", address, "")',
           'logScalarChange(SPECIFIC_BIND_ADDRESS_KEY, "specific_bind_address", "", "")')

# Defensive enforcement at the service boundary, even if a caller supplies stale settings.
p = main / "services/mcp/McpServerService.kt"
replace(p, '            val config = settingsRepository.getServerConfig()',
           '''            val config =
                settingsRepository.getServerConfig().copy(
                    bindingAddress = BindingAddress.LOCALHOST,
                    specificBindAddress = "",
                )''')

p = main / "ui/screens/settings/GeneralSettingsScreen.kt"
for line in (
    '    val specificBindAddressInput by viewModel.specificBindAddressInput.collectAsStateWithLifecycle()\n',
    '    val listenerCheck by viewModel.listenerCheck.collectAsStateWithLifecycle()\n',
):
    replace(p, line, '')
cut(p, '    // All networks and a specific IP expose the server beyond the device:', '    Column(modifier = modifier.fillMaxSize())')
cut(p, '            // Binding Address Selector', '            // Port Input')
cut(p, '/** Whether choosing [address] asks for the exposure warning first:', 'internal fun bindingNeedsExposureWarning(address: BindingAddress): Boolean = address != BindingAddress.LOCALHOST\n')
replace(p, 'internal fun bindingNeedsExposureWarning(address: BindingAddress): Boolean = address != BindingAddress.LOCALHOST\n', '')
for imp in (
    "androidx.compose.foundation.layout.IntrinsicSize",
    "androidx.compose.foundation.layout.fillMaxHeight",
    "androidx.compose.material3.AlertDialog",
    "androidx.compose.material3.SegmentedButton",
    "androidx.compose.material3.SegmentedButtonDefaults",
    "androidx.compose.material3.SingleChoiceSegmentedButtonRow",
    "androidx.compose.material3.TextButton",
    "androidx.compose.runtime.mutableStateOf",
    "androidx.compose.runtime.remember",
    "androidx.compose.runtime.setValue",
    "com.danielealbano.androidremotecontrolmcp.data.model.BindingAddress",
):
    replace(p, f"import {imp}\n", "")

p = main / "ui/screens/ServerScreen.kt"
# Remove the Wi-Fi exposure action, not the existing tunnel provider UI.
replace(p, '''                    onEnableWifi = {
                        viewModel.updateBindingAddress(BindingAddress.NETWORK)
                        onNavigateToNetworkSettings()
                    },
''', '')
replace(p, '    onEnableWifi: () -> Unit,\n', '')
replace(p, '''        TextButton(onClick = onEnableWifi, enabled = enabled) {
            Text(stringResource(R.string.server_network_access_suggestion_wifi))
        }
''', '')

# Remove the now-unused navigation callback from the server screen and its callers.
replace(main / "ui/screens/ServerScreen.kt", '    onNavigateToNetworkSettings: () -> Unit,\n', '')
p = main / "ui/screens/ServerTabScreen.kt"
replace(p, '    onNavigateToNetworkSettings: () -> Unit,\n', '')
replace(p, '                onNavigateToNetworkSettings = onNavigateToNetworkSettings,\n', '')
p = main / "ui/screens/MainScreen.kt"
text = read(p)
callback = '''                    onNavigateToNetworkSettings = {
                        pendingSettingsRoute = SettingsRoute.General.route
                        selectedTabRoute = TopLevelRoute.Settings.route
                    },
'''
if text.count(callback) != 2:
    raise ValueError("Unexpected network navigation callbacks")
changes[p] = text.replace(callback, '')

# Preserve the legacy ADB extra, but reject exposure instead of reporting success.
p = main / "services/mcp/AdbConfigHandler.kt"
cut(p, '    /**\n     * `127.0.0.1` selects Localhost,', '    private suspend fun applyPort(intent: Intent)', '''    /** Compatibility with existing automation: only the fixed loopback address is accepted. */
    private suspend fun applyBindingAddress(intent: Intent) {
        val value = intent.getStringExtra(EXTRA_BINDING_ADDRESS)?.trim() ?: return
        when {
            value == BindingAddress.LOCALHOST.address -> {
                settingsRepository.updateBindingAddress(BindingAddress.LOCALHOST)
                Log.i(TAG, "Binding address is fixed to localhost")
            }

            isIpLiteral(value.substringBefore('%')) ->
                Log.w(TAG, "Ignoring non-loopback binding_address; ARC uses localhost only")

            else -> Log.w(TAG, "Ignoring invalid binding_address; ARC uses localhost only")
        }
    }

''')
p = test / "services/mcp/AdbConfigHandlerTest.kt"
text = read(p)
old = 'coVerify { settingsRepository.updateBindingAddress(BindingAddress.NETWORK) }'
if text.count(old) != 2:
    raise ValueError("Unexpected ADB network expectations")
changes[p] = text.replace(old, 'coVerify(exactly = 0) { settingsRepository.updateBindingAddress(any()) }')
replace(p, '@DisplayName("binding_address 0.0.0.0 maps to NETWORK")', '@DisplayName("binding_address 0.0.0.0 is rejected")')
replace(p, '@DisplayName("binding_address with another IP literal selects SPECIFIC with that address")', '@DisplayName("binding_address with another IP literal is rejected")')
replace(p, '@DisplayName("binding_address with a zone index selects SPECIFIC as given, for the start to refuse")', '@DisplayName("binding_address with a zone index is rejected")')
replace(p, '''                    coVerifyOrder {
                        settingsRepository.updateSpecificBindAddress(literal)
                        settingsRepository.updateBindingAddress(BindingAddress.SPECIFIC)
                    }''', '''                    coVerify(exactly = 0) { settingsRepository.updateSpecificBindAddress(any()) }
                    coVerify(exactly = 0) { settingsRepository.updateBindingAddress(any()) }''')
replace(p, '''                coVerifyOrder {
                    settingsRepository.updateSpecificBindAddress("2001:db8::20%wlan0")
                    settingsRepository.updateBindingAddress(BindingAddress.SPECIFIC)
                }''', '''                coVerify(exactly = 0) { settingsRepository.updateSpecificBindAddress(any()) }
                coVerify(exactly = 0) { settingsRepository.updateBindingAddress(any()) }''')
if read(p).count('coVerifyOrder') == 1 and 'import io.mockk.coVerifyOrder\n' in read(p):
    replace(p, 'import io.mockk.coVerifyOrder\n', '')

p = test / "data/repository/SettingsRepositoryImplTest.kt"
replace(p, 'fun `updates binding address to NETWORK`()', 'fun `network request retains loopback`()')
replace(p, 'assertEquals(BindingAddress.NETWORK, config.bindingAddress)', 'assertEquals(BindingAddress.LOCALHOST, config.bindingAddress)')
replace(p, 'fun `SPECIFIC binds to the specific address, saved as typed`()', 'fun `specific address request retains loopback`()')
replace(p, '''                assertEquals(BindingAddress.SPECIFIC, config.bindingAddress)
                assertEquals(" 192.168.1.20", config.specificBindAddress)
                assertEquals("192.168.1.20", config.bindHost)''',
'''                assertEquals(BindingAddress.LOCALHOST, config.bindingAddress)
                assertEquals("", config.specificBindAddress)
                assertEquals("127.0.0.1", config.bindHost)''')
replace(p, 'fun `emits updated config after binding address change`()', 'fun `legacy network preference never exposes listener`()')
replace(p, '''                    repository.updateBindingAddress(BindingAddress.NETWORK)
                    val updated = awaitItem()
                    assertEquals(BindingAddress.NETWORK, updated.bindingAddress)''',
'''                    dataStore.edit {
                        it[stringPreferencesKey("binding_address")] = BindingAddress.NETWORK.name
                        it[stringPreferencesKey("specific_bind_address")] = "192.168.1.20"
                    }
                    val updated = awaitItem()
                    assertEquals(BindingAddress.LOCALHOST, updated.bindingAddress)
                    assertEquals("127.0.0.1", updated.bindHost)''')
replace(p, '        fun `updates binding address back to LOCALHOST`()', '        fun `explicit localhost request remains supported`()')
# The old UI test exercised a removed warning; replace it with a persisted settings regression.
replace(p, '''        @Test
        fun `explicit localhost request remains supported`()''',
'''        @Test
        fun `old specific preference is normalized without changing the port`() =
            testScope.runTest {
                dataStore.edit {
                    it[stringPreferencesKey("binding_address")] = BindingAddress.SPECIFIC.name
                    it[stringPreferencesKey("specific_bind_address")] = "192.168.1.20"
                    it[intPreferencesKey("port")] = 9090
                }
                val config = repository.getServerConfig()
                assertEquals(BindingAddress.LOCALHOST, config.bindingAddress)
                assertEquals("127.0.0.1", config.bindHost)
                assertEquals(9090, config.port)
            }

        @Test
        fun `explicit localhost request remains supported`()''')
old_ui_test = test / "ui/screens/settings/GeneralSettingsScreenTest.kt"
if "bindingNeedsExposureWarning" not in old_ui_test.read_text(encoding="utf-8"):
    raise ValueError("Unexpected removed UI test")
for path, text in changes.items():
    path.write_text(text, encoding="utf-8", newline="\n")
old_ui_test.unlink()
print("Loopback policy patch applied:", len(changes), "files; replaced obsolete UI test")
