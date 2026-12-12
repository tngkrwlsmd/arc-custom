package com.danielealbano.androidremotecontrolmcp.services.update

import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageInstaller
import android.content.pm.PackageManager
import android.os.StatFs
import androidx.core.content.pm.PackageInfoCompat
import dagger.hilt.android.qualifiers.ApplicationContext
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import org.json.JSONObject
import java.io.File
import java.io.FileOutputStream
import java.io.IOException
import java.net.URI
import java.security.MessageDigest
import java.util.concurrent.TimeUnit
import javax.inject.Inject
import javax.inject.Singleton

enum class UpdateInstallResult {
    PermissionRequired,
    ConfirmationRequested,
}

/**
 * Downloads the exact private release asset inside the app, verifies its SHA-256 and signing
 * certificate, then asks Android's PackageInstaller to show the normal user confirmation UI.
 */
@Singleton
class GithubUpdateInstaller
    @Inject
    constructor(
        @ApplicationContext private val context: Context,
    ) {
        suspend fun downloadAndInstall(versionName: String): UpdateInstallResult =
            withContext(Dispatchers.IO) {
                require(VERSION_PATTERN.matches(versionName)) { "Invalid update version" }
                if (!context.packageManager.canRequestPackageInstalls()) {
                    return@withContext UpdateInstallResult.PermissionRequired
                }

                val token = PrivateUpdateAccess.read(context)
                    ?: throw IOException("Update access is not configured")
                val asset = fetchAsset(versionName, token)
                val apk = downloadAsset(asset, token)
                try {
                    verifyApk(apk, versionName, asset.versionCode)
                    commitInstall(apk)
                    UpdateInstallResult.ConfirmationRequested
                } finally {
                    apk.delete()
                }
            }

        private fun fetchAsset(versionName: String, token: String): ApkAsset {
            val url = "$API/releases/tags/v$versionName"
            val request = apiRequest(url, token, "application/vnd.github+json")
            val response = apiClient.newCall(request).execute()
            val json = response.use {
                if (!it.isSuccessful) throw IOException("Release metadata request failed")
                JSONObject(it.body.string())
            }
            if (json.optString("tag_name") != "v$versionName" ||
                json.optBoolean("draft", true) || json.optBoolean("prerelease", true)
            ) {
                throw IOException("Requested release is not published")
            }

            val pattern = Regex("^arc-v" + Regex.escape(versionName) + "-foss-ko-(\\d+)\\.apk$")
            val assets = json.optJSONArray("assets") ?: throw IOException("Release assets missing")
            val matches = (0 until assets.length()).mapNotNull { index ->
                val item = assets.optJSONObject(index) ?: return@mapNotNull null
                val name = item.optString("name")
                val match = pattern.matchEntire(name) ?: return@mapNotNull null
                ApkAsset(
                    id = item.optLong("id", 0L),
                    name = name,
                    size = item.optLong("size", 0L),
                    digest = item.optString("digest"),
                    versionCode = match.groupValues[1].toLongOrNull() ?: 0L,
                    state = item.optString("state"),
                )
            }
            if (matches.size != 1) throw IOException("Expected one Korean APK asset")
            val asset = matches.single()
            if (asset.id <= 0L || asset.versionCode <= 0L ||
                asset.size !in 1..MAX_APK_BYTES || asset.state != "uploaded" ||
                !SHA256_PATTERN.matches(asset.digest)
            ) {
                throw IOException("Korean APK asset metadata is invalid")
            }
            val free = StatFs(context.cacheDir.absolutePath).availableBytes
            if (free < asset.size * 2 + MIN_FREE_SPACE_BYTES) {
                throw IOException("Not enough free space for download and installation")
            }
            return asset
        }

        private fun downloadAsset(asset: ApkAsset, token: String): File {
            val temporary = File(context.cacheDir, "arc-" + asset.versionCode + ".apk.part")
            val destination = File(context.cacheDir, "arc-" + asset.versionCode + ".apk")
            temporary.delete()
            destination.delete()
            try {
                val response = openAssetResponse(asset.id, token)
                val digest = MessageDigest.getInstance("SHA-256")
                var total = 0L
                response.use { result ->
                    if (!result.isSuccessful) throw IOException("APK download failed")
                    val body = result.body
                    body.byteStream().use { input ->
                        FileOutputStream(temporary).buffered().use { output ->
                            val buffer = ByteArray(64 * 1024)
                            while (true) {
                                val count = input.read(buffer)
                                if (count < 0) break
                                total += count
                                if (total > asset.size || total > MAX_APK_BYTES) {
                                    throw IOException("APK size exceeds release metadata")
                                }
                                digest.update(buffer, 0, count)
                                output.write(buffer, 0, count)
                            }
                        }
                    }
                }
                if (total != asset.size) throw IOException("APK size mismatch")
                val actual = digest.digest().toHex()
                if (actual != asset.digest.removePrefix("sha256:").lowercase()) {
                    throw IOException("APK SHA-256 mismatch")
                }
                if (!temporary.renameTo(destination)) throw IOException("Could not finalize APK file")
                return destination
            } catch (error: Exception) {
                temporary.delete()
                destination.delete()
                throw error
            }
        }

        private fun openAssetResponse(assetId: Long, token: String): Response {
            val response = apiClient.newCall(
                apiRequest("$API/releases/assets/$assetId", token, "application/octet-stream"),
            ).execute()

            if (response.code in REDIRECT_CODES) {
                val location = response.header("Location")
                response.close()
                if (location.isNullOrBlank()) throw IOException("GitHub asset redirect missing")
                val uri = runCatching { URI(location) }.getOrNull()
                if (uri?.scheme != "https" || uri.host !in ALLOWED_ASSET_HOSTS) {
                    throw IOException("Unexpected GitHub asset redirect")
                }
                // The signed asset URL is fetched without the GitHub token. Credentials never cross hosts.
                val redirected = redirectClient.newCall(
                    Request.Builder().url(location).header("User-Agent", USER_AGENT).get().build(),
                ).execute()
                if (!redirected.isSuccessful) {
                    redirected.close()
                    throw IOException("Signed APK download failed")
                }
                return redirected
            }

            if (!response.isSuccessful) {
                response.close()
                throw IOException("GitHub asset request failed")
            }
            return response
        }

        private fun verifyApk(file: File, versionName: String, expectedVersionCode: Long) {
            val packageManager = context.packageManager
            val info = packageManager.getPackageArchiveInfo(
                file.absolutePath,
                PackageManager.GET_SIGNING_CERTIFICATES,
            ) ?: throw IOException("Downloaded file is not a valid APK")
            if (info.packageName != context.packageName || info.versionName != versionName) {
                throw IOException("APK application identity mismatch")
            }
            if (PackageInfoCompat.getLongVersionCode(info) != expectedVersionCode) {
                throw IOException("APK version code mismatch")
            }
            val installed = packageManager.getPackageInfo(context.packageName, 0)
            if (expectedVersionCode <= PackageInfoCompat.getLongVersionCode(installed)) {
                throw IOException("Downloaded APK is not newer than the installed app")
            }
            val signers = info.signingInfo?.apkContentsSigners
                ?.map { MessageDigest.getInstance("SHA-256").digest(it.toByteArray()).toHex() }
                .orEmpty()
            if (EXPECTED_SIGNER_SHA256 !in signers) {
                throw IOException("APK signing certificate mismatch")
            }
        }

        private fun commitInstall(apk: File) {
            val installer = context.packageManager.packageInstaller
            val params = PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL).apply {
                setAppPackageName(context.packageName)
                setSize(apk.length())
                setRequireUserAction(PackageInstaller.SessionParams.USER_ACTION_REQUIRED)
            }
            val sessionId = installer.createSession(params)
            try {
                installer.openSession(sessionId).use { session ->
                    apk.inputStream().use { input ->
                        session.openWrite("base.apk", 0, apk.length()).use { output ->
                            input.copyTo(output, 64 * 1024)
                            session.fsync(output)
                        }
                    }
                    val statusIntent = Intent(context, UpdateInstallReceiver::class.java).apply {
                        action = UpdateInstallReceiver.ACTION_INSTALL_STATUS
                    }
                    val statusPendingIntent = PendingIntent.getBroadcast(
                        context,
                        sessionId,
                        statusIntent,
                        PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_MUTABLE,
                    )
                    session.commit(statusPendingIntent.intentSender)
                }
            } catch (error: Exception) {
                runCatching { installer.abandonSession(sessionId) }
                throw error
            }
        }

        private fun apiRequest(url: String, token: String, accept: String): Request =
            Request.Builder()
                .url(url)
                .header("Accept", accept)
                .header("Authorization", "Bearer $token")
                .header("User-Agent", USER_AGENT)
                .header("X-GitHub-Api-Version", "2022-11-28")
                .get()
                .build()

        private data class ApkAsset(
            val id: Long,
            val name: String,
            val size: Long,
            val digest: String,
            val versionCode: Long,
            val state: String,
        )

        companion object {
            private const val API = "https://api.github.com/repos/tngkrwlsmd/arc-custom"
            private const val USER_AGENT = "arc-ko-updater"
            private const val EXPECTED_SIGNER_SHA256 = "e503c0e6f78cab80a1e0e88a09cf54c2ff25903a7ebe94070bebc94dd9513b87"
            private const val MAX_APK_BYTES = 300L * 1024L * 1024L
            private const val MIN_FREE_SPACE_BYTES = 24L * 1024L * 1024L
            private val VERSION_PATTERN = Regex("""\d+\.\d+\.\d+(?:\.\d+)?""")
            private val SHA256_PATTERN = Regex("""sha256:[a-fA-F0-9]{64}""")
            private val REDIRECT_CODES = setOf(301, 302, 303, 307, 308)
            private val ALLOWED_ASSET_HOSTS = setOf(
                "release-assets.githubusercontent.com",
                "objects.githubusercontent.com",
            )
            private val apiClient = OkHttpClient.Builder()
                .followRedirects(false)
                .followSslRedirects(false)
                .connectTimeout(20, TimeUnit.SECONDS)
                .readTimeout(3, TimeUnit.MINUTES)
                .callTimeout(10, TimeUnit.MINUTES)
                .build()
            private val redirectClient = apiClient.newBuilder()
                .followRedirects(true)
                .followSslRedirects(true)
                .build()
        }
    }

private fun ByteArray.toHex(): String = joinToString("") { "%02x".format(it.toInt() and 0xff) }
