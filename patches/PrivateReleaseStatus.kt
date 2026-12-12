package com.danielealbano.androidremotecontrolmcp.services.update

import android.content.Context
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import okhttp3.OkHttpClient
import okhttp3.Request
import java.io.IOException
import java.util.concurrent.TimeUnit

internal enum class ReleaseAccessStatus {
    Loading, Missing, Unchecked, Checking, Connected, InvalidToken, NoAccess, RateLimited,
    NetworkError, ServerError, StorageError, InvalidFormat
}

internal data class ReleaseAccessState(
    val status: ReleaseAccessStatus = ReleaseAccessStatus.Loading,
    val registered: Boolean = false,
    val masked: String? = null,
    val checkedAt: Long? = null,
)

internal data class ReleaseAccessProbe(
    val status: ReleaseAccessStatus,
    val release: LatestRelease? = null,
)

internal fun validReleaseToken(token: String): Boolean =
    token.startsWith("github_pat_") && token.length in 20..512 &&
        token.all { it in 'a'..'z' || it in 'A'..'Z' || it in '0'..'9' || it == '_' }

internal fun classifyReleaseHttp(code: Int, rateLimited: Boolean): ReleaseAccessStatus =
    when {
        code == 401 -> ReleaseAccessStatus.InvalidToken
        code == 429 || (code == 403 && rateLimited) -> ReleaseAccessStatus.RateLimited
        code == 403 || code == 404 -> ReleaseAccessStatus.NoAccess
        else -> ReleaseAccessStatus.ServerError
    }

internal fun parseVerifiedRelease(body: String): ReleaseAccessProbe =
    try {
        val json = Json.parseToJsonElement(body).jsonObject
        val tag = json["tag_name"]?.jsonPrimitive?.contentOrNull
        val url = json["html_url"]?.jsonPrimitive?.contentOrNull
        if (tag != null && url != null && Regex("""v\d+\.\d+\.\d+(?:\.\d+)?""").matches(tag) &&
            url == "https://github.com/tngkrwlsmd/arc-custom/releases/tag/" + tag &&
            json["draft"]?.jsonPrimitive?.booleanOrNull == false &&
            json["prerelease"]?.jsonPrimitive?.booleanOrNull == false
        ) {
            ReleaseAccessProbe(ReleaseAccessStatus.Connected, LatestRelease(tag, url))
        } else {
            ReleaseAccessProbe(ReleaseAccessStatus.ServerError)
        }
    } catch (_: Exception) {
        ReleaseAccessProbe(ReleaseAccessStatus.ServerError)
    }

/** Serializes access operations so a failed candidate never overwrites the working credential. */
internal class ReleaseAccessManager(
    private val read: () -> String?,
    private val exists: () -> Boolean,
    private val save: (String) -> Boolean,
    private val delete: () -> Boolean,
    private val probe: suspend (String) -> ReleaseAccessProbe,
    private val now: () -> Long = System::currentTimeMillis,
) {
    private val mutex = Mutex()
    private val mutable = MutableStateFlow(ReleaseAccessState())
    val state = mutable.asStateFlow()

    private fun stored(token: String?): ReleaseAccessState =
        if (token != null) {
            ReleaseAccessState(ReleaseAccessStatus.Unchecked, true, "••••••••" + token.takeLast(4))
        } else if (exists()) {
            ReleaseAccessState(ReleaseAccessStatus.StorageError, true)
        } else {
            ReleaseAccessState(ReleaseAccessStatus.Missing)
        }

    suspend fun initialize() = withContext(Dispatchers.IO) {
        mutex.withLock {
            if (mutable.value.status == ReleaseAccessStatus.Loading) mutable.value = stored(read())
        }
    }

    suspend fun checkStored(): LatestRelease? = withContext(Dispatchers.IO) {
        mutex.withLock {
            val token = read()
            val base = stored(token)
            if (token == null) {
                mutable.value = base
                return@withLock null
            }
            val previous = mutable.value
            mutable.value = base.copy(status = ReleaseAccessStatus.Checking, checkedAt = previous.checkedAt)
            try {
                val result = probe(token)
                mutable.value = base.copy(status = result.status, checkedAt = now())
                result.release
            } finally {
                if (mutable.value.status == ReleaseAccessStatus.Checking) mutable.value = previous
            }
        }
    }

    suspend fun replace(candidate: String): ReleaseAccessStatus = withContext(Dispatchers.IO) {
        mutex.withLock {
            val token = candidate.trim()
            if (!validReleaseToken(token)) return@withLock ReleaseAccessStatus.InvalidFormat
            val result = probe(token)
            if (result.status != ReleaseAccessStatus.Connected) return@withLock result.status
            if (!save(token)) return@withLock ReleaseAccessStatus.StorageError
            mutable.value = stored(token).copy(status = ReleaseAccessStatus.Connected, checkedAt = now())
            ReleaseAccessStatus.Connected
        }
    }

    suspend fun remove(): Boolean = withContext(Dispatchers.IO) {
        mutex.withLock {
            if (!delete()) return@withLock false
            mutable.value = ReleaseAccessState(ReleaseAccessStatus.Missing)
            true
        }
    }
}

internal object PrivateReleaseStatus {
    @Volatile private var instance: ReleaseAccessManager? = null

    fun manager(context: Context): ReleaseAccessManager =
        instance ?: synchronized(this) {
            instance ?: context.applicationContext.let { app ->
                ReleaseAccessManager(
                    read = { PrivateUpdateAccess.read(app) },
                    exists = { PrivateUpdateAccess.exists(app) },
                    save = { PrivateUpdateAccess.save(app, it) },
                    delete = { PrivateUpdateAccess.remove(app) },
                    probe = ::probe,
                ).also { instance = it }
            }
        }

    private val client = OkHttpClient.Builder()
        .followRedirects(false)
        .followSslRedirects(false)
        .connectTimeout(10, TimeUnit.SECONDS)
        .readTimeout(15, TimeUnit.SECONDS)
        .callTimeout(20, TimeUnit.SECONDS)
        .build()

    private suspend fun probe(token: String): ReleaseAccessProbe = withContext(Dispatchers.IO) {
        try {
            val request = Request.Builder()
                .url("https://api.github.com/repos/tngkrwlsmd/arc-custom/releases/latest")
                .header("Authorization", "Bearer $token")
                .header("Accept", "application/vnd.github+json")
                .header("User-Agent", "arc-ko-updater")
                .header("X-GitHub-Api-Version", "2022-11-28")
                .build()
            client.newCall(request).execute().use { response ->
                if (response.isSuccessful) {
                    val body = response.body?.string().orEmpty()
                    parseVerifiedRelease(body)
                } else {
                    val limited = response.header("X-RateLimit-Remaining") == "0" ||
                        response.header("Retry-After") != null
                    ReleaseAccessProbe(classifyReleaseHttp(response.code, limited))
                }
            }
        } catch (e: CancellationException) {
            throw e
        } catch (_: IOException) {
            ReleaseAccessProbe(ReleaseAccessStatus.NetworkError)
        } catch (_: Exception) {
            ReleaseAccessProbe(ReleaseAccessStatus.ServerError)
        }
    }
}
