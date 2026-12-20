package com.streamdropminer.app.data

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONArray
import org.json.JSONObject
import java.io.IOException
import java.util.concurrent.TimeUnit

class ApiClient(baseUrl: String, private val apiPassword: String) {
    private val client = OkHttpClient.Builder()
        .connectTimeout(10, TimeUnit.SECONDS)
        .readTimeout(20, TimeUnit.SECONDS)
        .build()

    private val jsonMedia = "application/json; charset=utf-8".toMediaType()
    private val cleanBase = normalizeServerUrl(baseUrl)

    private fun execute(method: String, path: String, body: JSONObject? = null): JSONObject {
        if (cleanBase.isBlank()) {
            throw IOException("Sunucu adresi boş. Ayarlar'dan sunucu adresini girin.")
        }
        val builder = Request.Builder().url("$cleanBase$path")
        if (apiPassword.isNotBlank()) {
            builder.header("X-API-Key", apiPassword)
        }
        when (method.uppercase()) {
            "GET" -> builder.get()
            "POST" -> builder.post((body?.toString() ?: "{}").toRequestBody(jsonMedia))
            "PUT" -> builder.put((body?.toString() ?: "{}").toRequestBody(jsonMedia))
            "DELETE" -> builder.delete()
            else -> builder.method(method, body?.toString()?.toRequestBody(jsonMedia))
        }
        client.newCall(builder.build()).execute().use { resp ->
            val text = resp.body?.string().orEmpty()
            val obj = try {
                if (text.trim().startsWith("{")) JSONObject(text) else JSONObject()
            } catch (_: Exception) {
                JSONObject()
            }
            if (!resp.isSuccessful) {
                val detail = obj.optString("detail").ifBlank { "HTTP ${resp.code}" }
                throw IOException(detail)
            }
            return obj
        }
    }

    suspend fun fetchState(): ServerSnapshot = withContext(Dispatchers.IO) {
        val root = execute("GET", "/api/state")
        val platsObj = root.optJSONObject("platforms") ?: JSONObject()
        val platforms = mutableListOf<PlatformInfo>()
        val keys = platsObj.keys()
        while (keys.hasNext()) {
            val k = keys.next()
            val p = platsObj.getJSONObject(k)
            val acc = p.optJSONObject("account") ?: JSONObject()
            val wsObj = p.optJSONObject("watch_session")
            val ws = if (wsObj != null) {
                val ch = wsObj.optJSONObject("channel") ?: JSONObject()
                WatchSessionInfo(
                    channelName = ch.optString("display_name", ch.optString("login", "-")),
                    channelUrl = ch.optString("url", ""),
                    gameName = wsObj.optString("game_name").ifBlank { ch.optString("game_name", "Canlı") },
                    activeRewardName = wsObj.optString("active_reward_name", ""),
                    modeLabel = wsObj.optString("mode_label", ""),
                    heartbeatsSent = wsObj.optInt("heartbeats_sent", 0),
                    manualOverride = wsObj.optBoolean("manual_override", false),
                )
            } else null

            val spec = p.optJSONObject("login_spec") ?: JSONObject()
            val domainsArr = spec.optJSONArray("cookie_domains") ?: JSONArray()
            val domains = (0 until domainsArr.length()).map { domainsArr.optString(it) }.filter { it.isNotBlank() }

            platforms.add(
                PlatformInfo(
                    key = p.optString("platform", k),
                    displayName = p.optString("display_name", k),
                    accentHex = p.optString("accent_color", "#38BDF8"),
                    enabled = p.optBoolean("enabled", true),
                    running = p.optBoolean("running", false),
                    state = p.optString("state", "idle"),
                    statusMessage = p.optString("status_message", "Hazır"),
                    authenticated = acc.optBoolean("authenticated", false),
                    username = acc.optString("username").ifBlank { null },
                    activeCampaignsCount = p.optInt("active_campaigns_count", 0),
                    readyRewardsCount = p.optInt("ready_rewards_count", 0),
                    channelPointsClaimed = p.optInt("channel_points_claimed", 0),
                    watchMode = p.optString("watch_mode", ""),
                    tier = p.optString("tier", "full"),
                    tagline = p.optString("tagline", ""),
                    loginUrl = spec.optString("login_url").ifBlank { null },
                    cookieDomains = domains,
                    lastError = p.optString("last_error").ifBlank { null },
                    watchSession = ws,
                )
            )
        }

        val bwTot = root.optJSONObject("bandwidth")?.optJSONObject("total") ?: JSONObject()
        val bw = BandwidthSummary(
            totalBytes = bwTot.optLong("total_bytes", 0L),
            bytesSent = bwTot.optLong("bytes_sent", 0L),
            bytesReceived = bwTot.optLong("bytes_received", 0L),
            savedBytes = bwTot.optLong("saved_bytes", 0L),
            savedPercent = bwTot.optDouble("saved_percent", 0.0),
            watchSeconds = bwTot.optLong("watch_seconds", 0L),
            requestsCount = bwTot.optLong("requests_count", 0L),
            headRequestsCount = bwTot.optLong("head_requests_count", 0L),
            wsMessagesCount = bwTot.optLong("ws_messages_count", 0L),
        )
        val claimedArr = root.optJSONArray("claimed_history") ?: JSONArray()
        val subArr = root.optJSONArray("sub_rewards") ?: JSONArray()
        val subRewards = (0 until subArr.length()).mapNotNull { i ->
            val s = subArr.optJSONObject(i) ?: return@mapNotNull null
            val rNames = s.optJSONArray("reward_names") ?: JSONArray()
            SubRewardInfo(
                id = s.optString("id"),
                platform = s.optString("platform"),
                name = s.optString("name"),
                gameName = s.optString("game_name"),
                summary = s.optString("summary"),
                ruleLabel = s.optString("rule_label", "Abonelik"),
                requiredSubs = s.optInt("required_subs", 0),
                rewardNames = (0 until rNames.length()).map { rNames.optString(it) }.filter { it.isNotBlank() },
                status = s.optString("status", "active"),
                endsAt = s.optString("ends_at").ifBlank { null },
                externalUrl = s.optString("external_url").ifBlank { null },
                isSitewide = s.optBoolean("is_sitewide", false),
                matchesUserGame = s.optBoolean("matches_user_game", false),
                matchReason = s.optString("match_reason", ""),
                dismissed = s.optBoolean("dismissed", false),
            )
        }
        ServerSnapshot(
            platforms = platforms,
            bandwidth = bw,
            anyRunning = root.optBoolean("any_running", false),
            claimedTotal = claimedArr.length(),
            subRewards = subRewards,
            subRewardsMatchedCount = root.optInt("sub_rewards_matched_count", 0),
        )
    }

    suspend fun fetchCampaigns(): List<CampaignInfo> = withContext(Dispatchers.IO) {
        val root = execute("GET", "/api/campaigns")
        val arr = root.optJSONArray("campaigns") ?: JSONArray()
        (0 until arr.length()).map { i ->
            val c = arr.getJSONObject(i)
            val rArr = c.optJSONArray("rewards") ?: JSONArray()
            val rewards = (0 until rArr.length()).map { j ->
                val r = rArr.getJSONObject(j)
                RewardInfo(
                    id = r.optString("id"),
                    campaignId = c.optString("id"),
                    platform = c.optString("platform"),
                    name = r.optString("name", "Ödül"),
                    requiredMinutes = r.optInt("required_minutes", 0),
                    currentMinutes = r.optInt("current_minutes", 0),
                    progressPercent = r.optDouble("progress_percent", 0.0),
                    isClaimed = r.optBoolean("is_claimed", false),
                    isReadyToClaim = r.optBoolean("is_ready_to_claim", false),
                )
            }
            CampaignInfo(
                id = c.optString("id"),
                platform = c.optString("platform"),
                name = c.optString("name"),
                gameName = c.optString("game_name"),
                status = c.optString("status", "active"),
                startsAt = c.optString("starts_at").ifBlank { null },
                endsAt = c.optString("ends_at").ifBlank { null },
                isFinished = c.optBoolean("is_finished", false),
                isAccountLinked = c.optBoolean("is_account_linked", true),
                accountLinkUrl = c.optString("account_link_url").ifBlank { null },
                isGeneral = c.optBoolean("is_general", true),
                rewards = rewards,
            )
        }
    }

    suspend fun post(path: String, body: JSONObject? = null): JSONObject = withContext(Dispatchers.IO) {
        execute("POST", path, body)
    }

    suspend fun sendPlatformCredentials(platform: String, payload: JSONObject): JSONObject =
        post("/api/auth/$platform/token", payload)
}
