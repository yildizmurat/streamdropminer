package com.streamdropminer.app.miner

import com.streamdropminer.app.data.CampaignInfo
import com.streamdropminer.app.data.LocalConfig
import com.streamdropminer.app.data.RewardInfo
import com.streamdropminer.app.data.SubRewardInfo
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONObject
import java.net.URI
import java.time.Instant
import java.time.OffsetDateTime

open class ProviderException(message: String) : Exception(message)
class AuthRequiredException(message: String) : ProviderException(message)
class ChallengeRequiredException(message: String) : ProviderException(message)

data class LiveChannel(
    val platform: String,
    val id: String,
    val login: String,
    val displayName: String,
    val title: String = "",
    val gameName: String = "",
    val gameId: String? = null,
    val viewers: Int = 0,
    val isLive: Boolean = true,
    val dropsEnabled: Boolean = true,
    val url: String = "",
    val streamId: String? = null,
    val playbackUrl: String? = null,
    val extra: Map<String, String> = emptyMap(),
)

data class AccountState(
    val authenticated: Boolean = false,
    val userId: String? = null,
    val username: String? = null,
    val clientId: String? = null,
    val error: String? = null,
)

data class HttpResult(
    val code: Int,
    val body: String,
    val contentType: String,
    val finalUrl: String,
)

private val CF_MARKERS = listOf(
    "just a moment...",
    "cf-browser-verification",
    "cf-challenge",
    "attention required! | cloudflare",
    "blocked by security policy",
)

fun looksLikeChallenge(code: Int, contentType: String, preview: String): Boolean {
    if (code != 403 && code != 429 && code != 503) return false
    val lower = preview.take(1200).lowercase()
    if (CF_MARKERS.any { it in lower }) return true
    if (code == 403 && "text/html" in contentType.lowercase() && "cloudflare" in lower) return true
    return false
}

fun parseIsoInstant(raw: String?): Instant? {
    if (raw.isNullOrBlank()) return null
    val s = raw.trim()
    return try {
        Instant.parse(s)
    } catch (_: Exception) {
        try {
            OffsetDateTime.parse(s).toInstant()
        } catch (_: Exception) {
            null
        }
    }
}

fun slugifyGame(name: String): String =
    name.lowercase()
        .replace("'", "")
        .replace(Regex("\\W+"), "-")
        .replace(Regex("-{2,}"), "-")
        .trim('-')

fun resolveRelativeUrl(baseUrl: String, relative: String): String {
    val trimmed = relative.trim()
    if (trimmed.startsWith("http://") || trimmed.startsWith("https://")) return trimmed
    return try {
        URI(baseUrl).resolve(trimmed).toString()
    } catch (_: Exception) {
        trimmed
    }
}

fun parseNetscapeOrJsonCookies(rawText: String, allowedDomains: List<String> = emptyList()): Map<String, String> {
    val text = rawText.trim()
    if (text.isBlank()) return emptyMap()
    val out = linkedMapOf<String, String>()
    fun domainOk(dom: String): Boolean {
        if (allowedDomains.isEmpty() || dom.isBlank()) return true
        val cd = dom.lowercase().trimStart('.')
        return allowedDomains.any { ad -> cd == ad || cd.endsWith(".$ad") }
    }
    if (text.startsWith("[") || text.startsWith("{")) {
        try {
            val arr = if (text.startsWith("[")) org.json.JSONArray(text) else JSONObject(text).optJSONArray("cookies")
            if (arr != null) {
                for (i in 0 until arr.length()) {
                    val o = arr.optJSONObject(i) ?: continue
                    val n = o.optString("name")
                    val v = o.optString("value")
                    val d = o.optString("domain")
                    if (n.isNotBlank() && domainOk(d)) out[n] = v
                }
                if (out.isNotEmpty()) return out
            }
        } catch (_: Exception) {
        }
    }
    for (rawLine in text.lines()) {
        var line = rawLine.trim()
        if (line.isBlank()) continue
        if (line.startsWith("#HttpOnly_")) line = line.removePrefix("#HttpOnly_")
        else if (line.startsWith("#")) continue
        val parts = line.split("\t")
        if (parts.size >= 7 && domainOk(parts[0])) {
            val name = parts[5].trim()
            val value = parts.drop(6).joinToString("\t").trim()
            if (name.isNotBlank()) out[name] = value
        }
    }
    if (out.isEmpty() && "=" in text) {
        val cleaned = if (text.startsWith("cookie:", ignoreCase = true)) text.substring(7).trim() else text
        for (part in cleaned.split(";")) {
            val idx = part.indexOf('=')
            if (idx > 0) {
                val k = part.substring(0, idx).trim()
                val v = part.substring(idx + 1).trim()
                if (k.isNotBlank() && !k.contains(' ')) out[k] = v
            }
        }
    }
    return out
}

abstract class LocalPlatformProvider(
    protected val httpClient: OkHttpClient,
    protected val bandwidth: BandwidthCounter,
    protected val configGetter: () -> LocalConfig,
    protected val logFn: (level: String, platform: String, msg: String) -> Unit,
    protected val persistSessionFn: (platform: String, data: JSONObject?) -> Unit,
    initialSession: JSONObject,
) {
    abstract val name: String
    abstract val displayName: String
    abstract val accentHex: String
    abstract val tier: String
    abstract val tagline: String
    abstract val supportsPublicCampaigns: Boolean
    abstract val loginUrl: String
    abstract val cookieDomains: List<String>

    var sessionData: JSONObject = JSONObject(initialSession.toString())
    var account: AccountState = AccountState()
    var lastSubRewards: List<SubRewardInfo> = emptyList()
    var currentChannel: LiveChannel? = null

    protected val config: LocalConfig get() = configGetter()
    protected fun log(level: String, msg: String) = logFn(level, name, msg)
    protected fun persistSession() = persistSessionFn(name, if (sessionData.length() == 0) null else sessionData)

    abstract fun watchModeLabel(): String
    abstract fun watchIntervalSeconds(): Int
    abstract fun hasSavedCredentials(): Boolean
    abstract suspend fun validateSession(): AccountState
    abstract suspend fun loginWithCredentials(payload: JSONObject): AccountState
    abstract suspend fun fetchCampaigns(): List<CampaignInfo>
    abstract suspend fun findLiveChannels(campaign: CampaignInfo): List<LiveChannel>
    open suspend fun resolveChannel(login: String): LiveChannel? = null
    abstract suspend fun startWatch(channel: LiveChannel, campaign: CampaignInfo?): Boolean
    abstract suspend fun tickWatch(): Pair<Boolean, String?>
    abstract suspend fun stopWatch()
    abstract suspend fun refreshProgress(campaigns: List<CampaignInfo>, channel: LiveChannel?): Pair<Boolean, Map<String, Int>>
    abstract suspend fun claimReward(campaign: CampaignInfo, reward: RewardInfo): Pair<Boolean, String>
    open suspend fun checkAndClaimChannelPoints(channel: LiveChannel): Int = 0

    open suspend fun logout() {
        stopWatch()
        sessionData = JSONObject()
        persistSession()
        account = AccountState()
        log("INFO", "Oturum kapatıldı.")
    }

    protected suspend fun httpRequest(
        method: String,
        url: String,
        headers: Map<String, String> = emptyMap(),
        jsonBody: String? = null,
        checkChallenge: Boolean = true,
    ): HttpResult = withContext(Dispatchers.IO) {
        val builder = Request.Builder().url(url)
        headers.forEach { (k, v) -> builder.header(k, v) }
        val media = "application/json; charset=utf-8".toMediaType()
        when (method.uppercase()) {
            "GET" -> builder.get()
            "HEAD" -> builder.head()
            "POST" -> builder.post((jsonBody ?: "").toRequestBody(media))
            "PUT" -> builder.put((jsonBody ?: "").toRequestBody(media))
            else -> builder.method(method, jsonBody?.toRequestBody(media))
        }
        httpClient.newCall(builder.build()).execute().use { resp ->
            val ct = resp.header("Content-Type").orEmpty()
            val body = if (method.equals("HEAD", ignoreCase = true)) "" else resp.body?.string().orEmpty()
            if (checkChallenge && !method.equals("HEAD", ignoreCase = true)) {
                if (looksLikeChallenge(resp.code, ct, body)) {
                    throw ChallengeRequiredException(
                        "$displayName güvenlik/doğrulama kontrolü istedi (HTTP ${resp.code}). Hesaplar'dan tarayıcıyla giriş yapıp doğrulamayı tamamlayın."
                    )
                }
            }
            HttpResult(resp.code, body, ct, resp.request.url.toString())
        }
    }
}
