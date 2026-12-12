package com.danielealbano.androidremotecontrolmcp.services.update

import kotlinx.coroutines.test.runTest
import org.junit.jupiter.api.Assertions.*
import org.junit.jupiter.api.Test

class ReleaseAccessManagerTest {
    private val oldToken = "github_pat_TEST_only_OLD1234"
    private val newToken = "github_pat_TEST_only_NEW5678"
    private val release = LatestRelease("v1.13.0.2", "https://github.com/tngkrwlsmd/arc-custom/releases/tag/v1.13.0.2")
    private var token: String? = null
    private var encryptedExists = false
    private var saveAllowed = true
    private var deleteAllowed = true
    private var requests = 0
    private var result = ReleaseAccessProbe(ReleaseAccessStatus.Connected, release)
    private val manager = ReleaseAccessManager(
        read = { token },
        exists = { encryptedExists },
        save = { if (saveAllowed) { token = it; encryptedExists = true; true } else false },
        delete = { if (deleteAllowed) { token = null; encryptedExists = false; true } else false },
        probe = { requests++; result },
        now = { 1234L },
    )

    @Test fun missingCredentialDoesNotContactGithub() = runTest {
        manager.initialize()
        assertEquals(ReleaseAccessStatus.Missing, manager.state.value.status)
        assertNull(manager.checkStored())
        assertEquals(0, requests)
    }

    @Test fun existingCredentialIsMaskedAndNotClaimedVerified() = runTest {
        token = oldToken
        encryptedExists = true
        manager.initialize()
        assertEquals(ReleaseAccessStatus.Unchecked, manager.state.value.status)
        assertTrue(manager.state.value.registered)
        assertEquals("••••••••1234", manager.state.value.masked)
        assertNull(manager.state.value.checkedAt)
        assertEquals(release, manager.checkStored())
        assertEquals(1234L, manager.state.value.checkedAt)
    }

    @Test fun invalidCandidatePreservesVerifiedOldCredential() = runTest {
        token = oldToken
        encryptedExists = true
        manager.checkStored()
        val old = manager.state.value
        result = ReleaseAccessProbe(ReleaseAccessStatus.InvalidToken)
        assertEquals(ReleaseAccessStatus.InvalidToken, manager.replace(newToken))
        assertEquals(oldToken, token)
        assertEquals(old, manager.state.value)
    }

    @Test fun networkAndStorageFailurePreserveOldCredential() = runTest {
        token = oldToken
        result = ReleaseAccessProbe(ReleaseAccessStatus.NetworkError)
        assertEquals(ReleaseAccessStatus.NetworkError, manager.replace(newToken))
        assertEquals(oldToken, token)
        result = ReleaseAccessProbe(ReleaseAccessStatus.Connected, release)
        saveAllowed = false
        assertEquals(ReleaseAccessStatus.StorageError, manager.replace(newToken))
        assertEquals(oldToken, token)
    }

    @Test fun validCandidateReplacesAndRemovalClearsState() = runTest {
        assertEquals(ReleaseAccessStatus.Connected, manager.replace(newToken))
        assertEquals(newToken, token)
        assertEquals("••••••••5678", manager.state.value.masked)
        deleteAllowed = false
        assertFalse(manager.remove())
        assertTrue(manager.state.value.registered)
        deleteAllowed = true
        assertTrue(manager.remove())
        assertNull(token)
        assertEquals(ReleaseAccessState(ReleaseAccessStatus.Missing), manager.state.value)
    }

    @Test fun checkFailureNeverReturnsLatestRelease() = runTest {
        token = oldToken
        encryptedExists = true
        manager.checkStored()
        result = ReleaseAccessProbe(ReleaseAccessStatus.NoAccess)
        assertNull(manager.checkStored())
        assertTrue(manager.state.value.registered)
        assertEquals(ReleaseAccessStatus.NoAccess, manager.state.value.status)
    }

    @Test fun invalidFormatNeverContactsGithub() = runTest {
        assertEquals(ReleaseAccessStatus.InvalidFormat, manager.replace("not-a-token"))
        assertEquals(0, requests)
    }

    @Test fun unreadableEncryptedFileIsNotMissing() = runTest {
        encryptedExists = true
        manager.initialize()
        assertEquals(ReleaseAccessStatus.StorageError, manager.state.value.status)
        assertTrue(manager.state.value.registered)
    }

    @Test fun httpErrorsHaveDistinctMeaning() {
        assertEquals(ReleaseAccessStatus.InvalidToken, classifyReleaseHttp(401, false))
        assertEquals(ReleaseAccessStatus.NoAccess, classifyReleaseHttp(404, false))
        assertEquals(ReleaseAccessStatus.NoAccess, classifyReleaseHttp(403, false))
        assertEquals(ReleaseAccessStatus.RateLimited, classifyReleaseHttp(403, true))
        assertEquals(ReleaseAccessStatus.RateLimited, classifyReleaseHttp(429, false))
        assertEquals(ReleaseAccessStatus.ServerError, classifyReleaseHttp(503, false))
    }

    @Test fun onlyPublishedExpectedReleaseIsAccepted() {
        val body = """{"tag_name":"v1.13.0.2","html_url":"https://github.com/tngkrwlsmd/arc-custom/releases/tag/v1.13.0.2","draft":false,"prerelease":false}"""
        assertEquals(release, parseVerifiedRelease(body).release)
        assertNull(parseVerifiedRelease(body.replace("\"draft\":false", "\"draft\":true")).release)
        assertNull(parseVerifiedRelease(body.replace("tngkrwlsmd/arc-custom", "other/project")).release)
        assertNull(parseVerifiedRelease("not json").release)
    }
}
