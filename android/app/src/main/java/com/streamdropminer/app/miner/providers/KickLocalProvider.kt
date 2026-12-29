package com.streamdropminer.app.miner.providers

import com.streamdropminer.app.data.CampaignInfo
import com.streamdropminer.app.data.LocalConfig
import com.streamdropminer.app.data.RewardInfo
import com.streamdropminer.app.data.SubRewardInfo
import com.streamdropminer.app.miner.AccountState
import com.streamdropminer.app.miner.AuthRequiredException
import com.streamdropminer.app.miner.BandwidthCounter
import com.streamdropminer.app.miner.LiveChannel
import com.streamdropminer.app.miner.LocalPlatformProvider
import com.streamdropminer.app.miner.ProviderException
import com.streamdropminer.app.miner.parseIsoInstant
import com.streamdropminer.app.miner.resolveRelativeUrl
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.withTimeoutOrNull
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import org.json.JSONArray
import org.json.JSONObject
import java.net.URLDecoder
import java.time.Instant

private const val KICK_CLIENT_TOKEN = "e1393935a959b4020a4491574f6490129f678acdaa92760471263db43487f823"
private const val KICK_CDN = "https://ext.cdn.kick.com/"
private const val KICK_UA =
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
private val KICK_SUB_KEYS = listOf("sub", "gift", "abone", "hediye", "paid", "buy", "purchase", "support")

private fun kickCdn(path: String?): String? {
    val t = path?.trim().orEmpty()
    if (t.isBlank()) return null
    return if (t.startsWith("http://") || t.startsWith("https://")) t else KICK_CDN + t.trimStart('/')
}

private fun isNonWatchKickRule(rule: JSONObject?): Boolean {
    if (rule == null) return false
    val id = rule.opt("id")
    val name = rule.optString("name").trim().lowercase()
    if (KICK_SUB_KEYS.any { it in name }) return true
    if (id != null && id != JSONObject.NULL && id.toString() != "1" && "watch" !in name && "izle" !in name) return true
    return false
}

class KickLocalProvider(
    httpClient: OkHttpClient,
    bandwidth: BandwidthCounter,
    configGetter: () -> LocalConfig,
    logFn: (String, String, String) -> Unit,
    persistSessionFn: (String, JSONObject?) -> Unit,
    initialSession: JSONObject,
) : LocalPlatformProvider(httpClient, bandwidth, configGetter, logFn, persistSessionFn, initialSession) {

    override val name = "kick"
    override val displayName = "Kick"
    override val accentHex = "#53FC18"
    override val tier = "full"
    override val tagline = "Canlı kampanya keşfi, otomatik ödül alma ve WebSocket + HLS HEAD."
    override val supportsPublicCampaigns = true
    override val loginUrl = "https://kick.com"
    override val cookieDomains = listOf("kick.com")

    @Volatile
    private var ws: WebSocket? = null
    @Volatile
    private var wsOpen = false
    private var currentCampaign: CampaignInfo? = null
    private var lastLiveCheckMs = 0L
    private var lastUserEventMs = 0L
    private var lastHlsHeadMs = 0L
    private var wsFailures = 0

    private fun sessionToken(): String {
        var raw = sessionData.optString("session_token").trim()
        if (raw.startsWith("bearer ", ignoreCase = true)) raw = raw.substring(7).trim()
        return if ('%' in raw) try { URLDecoder.decode(raw, "UTF-8") } catch (_: Exception) { raw } else raw
    }

    private fun cookieHeader(): String {
        val hdr = sessionData.optString("cookie_header").trim()
        if (hdr.isNotBlank()) return hdr
        val tok = sessionToken()
        return if (tok.isNotBlank()) "session_token=$tok" else ""
    }

    private fun xsrfToken(): String? {
        val hdr = cookieHeader()
        for (part in hdr.split(";")) {
            val idx = part.indexOf('=')
            if (idx > 0 && part.substring(0, idx).trim().equals("XSRF-TOKEN", ignoreCase = true)) {
                val raw = part.substring(idx + 1).trim()
                return try { URLDecoder.decode(raw, "UTF-8") } catch (_: Exception) { raw }
            }
        }
        return null
    }

    private fun headers(authenticated: Boolean = false, extra: Map<String, String> = emptyMap()): Map<String, String> {
        val m = linkedMapOf(
            "Accept" to "application/json",
            "Origin" to "https://kick.com",
            "Referer" to "https://kick.com/",
            "User-Agent" to KICK_UA,
        )
        if (authenticated) {
            cookieHeader().takeIf { it.isNotBlank() }?.let { m["Cookie"] = it }
            sessionToken().takeIf { it.isNotBlank() }?.let { m["Authorization"] = "Bearer $it" }
        }
        m.putAll(extra)
        return m
    }

    override fun watchModeLabel(): String = "WebSocket + HLS (Sıfır Video)"
    override fun watchIntervalSeconds(): Int = 30
    override fun hasSavedCredentials(): Boolean = sessionToken().isNotBlank() || cookieHeader().isNotBlank()

    override suspend fun validateSession(): AccountState {
        if (!hasSavedCredentials()) {
            account = AccountState(authenticated = false)
            return account
        }
        val resp = httpRequest("GET", "https://kick.com/api/v1/user", headers(authenticated = true))
        if (resp.code == 401) {
            account = AccountState(authenticated = false, error = "Kick oturumu geçersiz veya süresi dolmuş.")
            return account
        }
        if (resp.code != 200) throw ProviderException("Kick kullanıcı doğrulama hatası (HTTP ${resp.code}).")
        val data = if (resp.body.trim().startsWith("{")) JSONObject(resp.body) else JSONObject()
        val id = data.optString("id")
        if (id.isBlank()) {
            account = AccountState(authenticated = false, error = "Kick oturumu aktif değil.")
            return account
        }
        val uname = data.optString("username").ifBlank { data.optString("name") }
        account = AccountState(authenticated = true, userId = id, username = uname)
        return account
    }

    override suspend fun loginWithCredentials(payload: JSONObject): AccountState {
        var tok = payload.optString("token").ifBlank { payload.optString("session_token") }.trim()
        val hdr = payload.optString("cookie_header").trim()
        if (tok.isBlank() && hdr.isNotBlank()) {
            for (part in hdr.split(";")) {
                val idx = part.indexOf('=')
                if (idx > 0 && part.substring(0, idx).trim() == "session_token") {
                    tok = part.substring(idx + 1).trim()
                    break
                }
            }
        }
        if (tok.isBlank() && hdr.isBlank()) throw AuthRequiredException("Geçerli bir Kick session_token veya çerez girmelisiniz.")
        val backup = JSONObject(sessionData.toString())
        sessionData = JSONObject().apply {
            if (tok.isNotBlank()) put("session_token", tok)
            if (hdr.isNotBlank()) put("cookie_header", hdr)
        }
        return try {
            val acc = validateSession()
            if (!acc.authenticated) {
                sessionData = backup
                persistSession()
                throw AuthRequiredException(acc.error ?: "Kick oturumu doğrulanamadı.")
            }
            persistSession()
            log("INFO", "Giriş başarılı: ${acc.username}.")
            acc
        } catch (e: Exception) {
            sessionData = backup
            throw e
        }
    }

    internal fun parseSubReward(raw: JSONObject, now: Instant): SubRewardInfo? {
        val rule = raw.optJSONObject("rule")
        if (!isNonWatchKickRule(rule)) return null
        val cid = raw.optString("id")
        if (cid.isBlank()) return null
        val endsStr = raw.optString("ends_at").ifBlank { null }
        val startsStr = raw.optString("starts_at").ifBlank { null }
        val endsAt = parseIsoInstant(endsStr)
        val startsAt = parseIsoInstant(startsStr)
        val rawStatus = raw.optString("status").lowercase()
        if (rawStatus == "expired" || (endsAt != null && !endsAt.isAfter(now))) return null
        val status = if (rawStatus in listOf("upcoming", "scheduled") || (startsAt != null && startsAt.isAfter(now))) "upcoming" else "active"
        val cat = raw.optJSONObject("category")
        val org = raw.optJSONObject("organization")
        val gameName = cat?.optString("name")?.ifBlank { null } ?: org?.optString("name")?.ifBlank { null } ?: "Kick"
        val ruleName = rule?.optString("name")?.ifBlank { null } ?: "Abonelik / Özel Kural"
        val rNames = mutableListOf<String>()
        var reqSubs = 0
        val rArr = raw.optJSONArray("rewards")
        if (rArr != null) {
            for (i in 0 until rArr.length()) {
                val r = rArr.optJSONObject(i) ?: continue
                r.optString("name").takeIf { it.isNotBlank() }?.let { rNames.add(it) }
                reqSubs = maxOf(reqSubs, r.optInt("required_units", 0))
            }
        }
        return SubRewardInfo(
            id = "kick:$cid",
            platform = this.name,
            name = raw.optString("name").ifBlank { gameName },
            gameName = gameName,
            summary = "Kural: $ruleName",
            ruleLabel = ruleName,
            requiredSubs = reqSubs,
            rewardNames = rNames,
            status = status,
            endsAt = endsStr,
            externalUrl = raw.optString("url").ifBlank { raw.optString("connect_url").ifBlank { "https://kick.com/drops/campaigns" } },
        )
    }

    internal fun parseCampaign(raw: JSONObject, now: Instant): CampaignInfo? {
        if (isNonWatchKickRule(raw.optJSONObject("rule"))) return null
        val cid = raw.optString("id")
        if (cid.isBlank()) return null
        val cat = raw.optJSONObject("category")
        val org = raw.optJSONObject("organization")

        val startsStr = raw.optString("starts_at").ifBlank { null }
        val endsStr = raw.optString("ends_at").ifBlank { null }
        val startsAt = parseIsoInstant(startsStr)
        val endsAt = parseIsoInstant(endsStr)
        val rawStatus = raw.optString("status").lowercase()
        val status = when {
            rawStatus == "expired" || (endsAt != null && !endsAt.isAfter(now)) -> "expired"
            rawStatus in listOf("upcoming", "scheduled") || (startsAt != null && startsAt.isAfter(now)) -> "upcoming"
            rawStatus == "active" -> "active"
            else -> "expired"
        }

        val rewards = mutableListOf<RewardInfo>()
        val rArr = raw.optJSONArray("rewards")
        if (rArr != null) {
            for (i in 0 until rArr.length()) {
                val r = rArr.optJSONObject(i) ?: continue
                val rid = r.optString("id")
                if (rid.isBlank()) continue
                val rName = r.optString("name", "Ödül")
                val inApp = r.optString("in_app_reward_type", "none").lowercase()
                val isBadge = inApp == "emote" || inApp == "badge" || "emote" in rName.lowercase() || "badge" in rName.lowercase()
                rewards.add(
                    RewardInfo(
                        id = rid,
                        campaignId = cid,
                        platform = this.name,
                        name = rName,
                        requiredMinutes = r.optInt("required_units", 0),
                        currentMinutes = 0,
                        progressPercent = 0.0,
                        isClaimed = false,
                        isReadyToClaim = false,
                        isBadgeOrEmote = isBadge,
                    )
                )
            }
        }
        if (rewards.isEmpty() && status != "upcoming") return null

        val allowedLogins = mutableListOf<String>()
        val chArr = raw.optJSONArray("channels")
        if (chArr != null) {
            for (i in 0 until chArr.length()) {
                val ch = chArr.optJSONObject(i) ?: continue
                val slug = ch.optString("slug").ifBlank { ch.optJSONObject("user")?.optString("username").orEmpty() }.lowercase()
                if (slug.isNotBlank()) allowedLogins.add(slug)
            }
        }
        val gameName = cat?.optString("name")?.ifBlank { null } ?: org?.optString("name")?.ifBlank { null } ?: "Kick"
        val gameId = cat?.opt("id")?.takeIf { it != JSONObject.NULL }?.toString()
        val img = kickCdn(cat?.optString("image_url")?.ifBlank { cat.optString("banner_image_url") } ?: org?.optString("logo_url"))
        val connectUrl = raw.optString("connect_url").ifBlank { null }
        val isFinished = if (rewards.isEmpty()) status != "upcoming" else rewards.all { it.isClaimed || it.requiredMinutes <= 0 }

        return CampaignInfo(
            id = cid,
            platform = this.name,
            name = raw.optString("name").ifBlank { gameName },
            gameName = gameName,
            gameId = gameId,
            gameSlug = cat?.optString("slug").orEmpty(),
            imageUrl = img,
            status = status,
            startsAt = startsStr,
            endsAt = endsStr,
            isFinished = isFinished,
            isAccountLinked = true,
            accountLinkUrl = connectUrl,
            isGeneral = allowedLogins.isEmpty(),
            allowedChannelLogins = allowedLogins.distinct(),
            rewards = rewards,
        )
    }

    private suspend fun fetchProgressRaw(): JSONArray {
        if (!account.authenticated) return JSONArray()
        val resp = httpRequest(
            "GET",
            "https://web.kick.com/api/v1/drops/progress",
            headers(authenticated = true, extra = mapOf("x-app-platform" to "web")),
        )
        if (resp.code == 401) {
            account = account.copy(authenticated = false)
            throw AuthRequiredException("Kick oturumu süresi doldu (HTTP 401).")
        }
        if (resp.code != 200) return JSONArray()
        return JSONObject(resp.body).optJSONArray("data") ?: JSONArray()
    }

    private fun applyProgress(campaigns: MutableList<CampaignInfo>, progress: JSONArray): Map<String, Int> {
        val byId = campaigns.withIndex().associate { it.value.id to it.index }
        val updates = mutableMapOf<String, Int>()
        for (i in 0 until progress.length()) {
            val item = progress.optJSONObject(i) ?: continue
            val idx = byId[item.optString("id")] ?: continue
            val camp = campaigns[idx]
            val connectUrl = item.optString("connect_url").ifBlank { camp.accountLinkUrl ?: "" }.ifBlank { null }
            val linked = when {
                connectUrl != null && item.has("user_app_connected") -> item.optBoolean("user_app_connected", true)
                else -> camp.isAccountLinked
            }
            val progUnits = item.optInt("progress_units", 0)
            val rItems = item.optJSONArray("rewards") ?: JSONArray()
            val rMap = mutableMapOf<String, Pair<Boolean, Int>>()
            for (j in 0 until rItems.length()) {
                val ri = rItems.optJSONObject(j) ?: continue
                val rid = ri.optString("id")
                if (rid.isNotBlank()) {
                    rMap[rid] = ri.optBoolean("claimed", false) to ri.optInt("progress_units", progUnits)
                }
            }
            val newRewards = camp.rewards.map { rw ->
                val pair = rMap[rw.id] ?: return@map rw
                val claimed = pair.first
                val mins = if (claimed) rw.requiredMinutes else if (rw.requiredMinutes > 0) pair.second.coerceAtMost(rw.requiredMinutes) else pair.second
                updates[rw.id] = mins
                val pct = if (claimed) 100.0 else if (rw.requiredMinutes > 0) ((mins.toDouble() / rw.requiredMinutes) * 100.0).coerceIn(0.0, 100.0) else 0.0
                val ready = !claimed && rw.requiredMinutes > 0 && mins >= rw.requiredMinutes
                rw.copy(currentMinutes = mins, isClaimed = claimed, progressPercent = pct, isReadyToClaim = ready)
            }
            val finished = if (newRewards.isEmpty()) camp.status != "upcoming" else newRewards.all { it.isClaimed || it.requiredMinutes <= 0 }
            campaigns[idx] = camp.copy(isAccountLinked = linked, accountLinkUrl = connectUrl, rewards = newRewards, isFinished = finished)
        }
        return updates
    }

    override suspend fun fetchCampaigns(): List<CampaignInfo> {
        val resp = httpRequest("GET", "https://web.kick.com/api/v1/drops/campaigns", headers(authenticated = false))
        if (resp.code != 200) throw ProviderException("Kick kampanyaları alınamadı (HTTP ${resp.code}).")
        val data = JSONObject(resp.body).optJSONArray("data") ?: JSONArray()
        val now = Instant.now()
        val campaigns = mutableListOf<CampaignInfo>()
        val subs = mutableListOf<SubRewardInfo>()
        for (i in 0 until data.length()) {
            val raw = data.optJSONObject(i) ?: continue
            val sub = parseSubReward(raw, now)
            if (sub != null) {
                subs.add(sub)
                continue
            }
            parseCampaign(raw, now)?.let { campaigns.add(it) }
        }
        lastSubRewards = subs
        if (account.authenticated) {
            try {
                applyProgress(campaigns, fetchProgressRaw())
            } catch (e: AuthRequiredException) {
                throw e
            } catch (e: ProviderException) {
                log("WARNING", "Kick ilerleme alınamadı: ${e.message}")
            }
        }
        return campaigns
    }

    private suspend fun fetchChannelV2(slug: String): LiveChannel? {
        val resp = httpRequest("GET", "https://kick.com/api/v2/channels/$slug", headers(authenticated = false))
        if (resp.code != 200 || !resp.body.trim().startsWith("{")) return null
        val data = JSONObject(resp.body)
        val ls = data.optJSONObject("livestream") ?: return null
        if (!ls.optBoolean("is_live", false)) return null
        val user = data.optJSONObject("user")
        val cats = ls.optJSONArray("categories")
        val firstCat = cats?.optJSONObject(0)
        val chSlug = data.optString("slug").ifBlank { slug }.lowercase()
        return LiveChannel(
            platform = this.name,
            id = data.optString("id"),
            login = chSlug,
            displayName = user?.optString("username")?.ifBlank { chSlug } ?: chSlug,
            title = ls.optString("session_title").ifBlank { ls.optString("title") },
            gameName = firstCat?.optString("name").orEmpty(),
            gameId = firstCat?.opt("id")?.takeIf { it != JSONObject.NULL }?.toString(),
            viewers = ls.optInt("viewer_count", 0),
            isLive = true,
            dropsEnabled = true,
            url = "https://kick.com/$chSlug",
            streamId = ls.optString("id").ifBlank { null },
            playbackUrl = data.optString("playback_url").ifBlank { null },
        )
    }

    override suspend fun resolveChannel(login: String): LiveChannel? {
        val clean = login.trim().lowercase()
            .removePrefix("https://kick.com/")
            .removePrefix("https://www.kick.com/")
            .trim('/')
        if (clean.isBlank()) return null
        return fetchChannelV2(clean)
    }

    override suspend fun findLiveChannels(campaign: CampaignInfo): List<LiveChannel> {
        if (!campaign.isGeneral && campaign.allowedChannelLogins.isNotEmpty()) {
            val found = mutableListOf<LiveChannel>()
            for (slug in campaign.allowedChannelLogins.take(15)) {
                try {
                    fetchChannelV2(slug)?.let { found.add(it) }
                } catch (_: Exception) {
                }
                if (found.size >= 5) break
            }
            val matching = if (!campaign.gameId.isNullOrBlank()) found.filter { it.gameId == campaign.gameId } else emptyList()
            return (if (matching.isNotEmpty()) matching else found).sortedByDescending { it.viewers }
        }
        val qs = if (!campaign.gameId.isNullOrBlank()) "?limit=24&sort=viewer_count_desc&category_id=${campaign.gameId}" else "?limit=24&sort=viewer_count_desc"
        val resp = httpRequest("GET", "https://web.kick.com/api/v1/livestreams$qs", headers(authenticated = false))
        if (resp.code != 200) return emptyList()
        val dataObj = JSONObject(resp.body).opt("data")
        val streams = when (dataObj) {
            is JSONObject -> dataObj.optJSONArray("livestreams") ?: JSONArray()
            is JSONArray -> dataObj
            else -> JSONArray()
        }
        val out = mutableListOf<LiveChannel>()
        for (i in 0 until streams.length()) {
            val st = streams.optJSONObject(i) ?: continue
            val ch = st.optJSONObject("channel") ?: continue
            val slug = ch.optString("slug").lowercase()
            if (slug.isBlank()) continue
            val cat = st.optJSONObject("category")
            out.add(
                LiveChannel(
                    platform = this.name,
                    id = ch.optString("id"),
                    login = slug,
                    displayName = ch.optString("username").ifBlank { slug },
                    title = st.optString("title"),
                    gameName = cat?.optString("name")?.ifBlank { campaign.gameName } ?: campaign.gameName,
                    gameId = cat?.opt("id")?.takeIf { it != JSONObject.NULL }?.toString() ?: campaign.gameId,
                    viewers = st.optInt("viewer_count", 0),
                    isLive = true,
                    dropsEnabled = true,
                    url = "https://kick.com/$slug",
                    streamId = st.optString("id").ifBlank { null },
                )
            )
        }
        return out
    }

    private suspend fun connectWs(channel: LiveChannel): Boolean {
        closeWs()
        val tokResp = httpRequest(
            "GET",
            "https://websockets.kick.com/viewer/v1/token",
            headers(authenticated = true, extra = mapOf("X-CLIENT-TOKEN" to KICK_CLIENT_TOKEN)),
        )
        if (tokResp.code != 200) return false
        val wsToken = JSONObject(tokResp.body).optJSONObject("data")?.optString("token").orEmpty()
        if (wsToken.isBlank()) return false

        val reqBuilder = Request.Builder()
            .url("wss://websockets.kick.com/viewer/v1/connect?token=$wsToken")
            .header("Origin", "https://kick.com")
            .header("User-Agent", KICK_UA)
        cookieHeader().takeIf { it.isNotBlank() }?.let { reqBuilder.header("Cookie", it) }
        sessionToken().takeIf { it.isNotBlank() }?.let { reqBuilder.header("Authorization", "Bearer $it") }

        val opened = CompletableDeferred<Boolean>()
        val socket = httpClient.newWebSocket(
            reqBuilder.build(),
            object : WebSocketListener() {
                override fun onOpen(webSocket: WebSocket, response: Response) {
                    wsOpen = true
                    val chIdVal: Any = channel.id.toLongOrNull() ?: channel.id
                    val hs = JSONObject()
                        .put("type", "channel_handshake")
                        .put("data", JSONObject().put("message", JSONObject().put("channelId", chIdVal)))
                        .toString()
                    webSocket.send(hs)
                    bandwidth.recordWs(sent = hs.length.toLong())
                    opened.complete(true)
                }

                override fun onMessage(webSocket: WebSocket, text: String) {
                    bandwidth.recordWs(received = text.length.toLong())
                }

                override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                    wsOpen = false
                    if (!opened.isCompleted) opened.complete(false)
                }

                override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
                    wsOpen = false
                }
            },
        )
        ws = socket
        val ok = withTimeoutOrNull(12_000L) { opened.await() } ?: false
        if (!ok) closeWs() else wsFailures = 0
        return ok
    }

    private fun closeWs() {
        wsOpen = false
        try {
            ws?.close(1000, "stop")
        } catch (_: Exception) {
        }
        ws = null
    }

    private fun wsSend(obj: JSONObject): Boolean {
        val s = ws ?: return false
        if (!wsOpen) return false
        val txt = obj.toString()
        val ok = s.send(txt)
        if (ok) bandwidth.recordWs(sent = txt.length.toLong())
        return ok
    }

    private suspend fun hlsLowestHead(channel: LiveChannel) {
        val pb = channel.playbackUrl ?: return
        val m = httpRequest("GET", pb, headers = mapOf("Origin" to "https://kick.com", "Referer" to "https://kick.com/", "User-Agent" to KICK_UA), checkChallenge = false)
        if (m.code >= 400) return
        val variants = m.body.lines().map { it.trim() }.filter { it.isNotBlank() && !it.startsWith("#") }.map { resolveRelativeUrl(pb, it) }
        val variantUrl = variants.lastOrNull() ?: return
        val v = httpRequest("GET", variantUrl, headers = mapOf("Origin" to "https://kick.com", "Referer" to "https://kick.com/", "User-Agent" to KICK_UA), checkChallenge = false)
        if (v.code >= 400) return
        val seg = v.body.lines().map { it.trim() }.filter { it.isNotBlank() && !it.startsWith("#") }.map { resolveRelativeUrl(variantUrl, it) }.lastOrNull() ?: return
        httpRequest("HEAD", seg, headers = mapOf("User-Agent" to KICK_UA), checkChallenge = false)
    }

    override suspend fun startWatch(channel: LiveChannel, campaign: CampaignInfo?): Boolean {
        stopWatch()
        val detailed = fetchChannelV2(channel.login) ?: return false
        currentChannel = detailed
        currentCampaign = campaign
        lastLiveCheckMs = System.currentTimeMillis()
        lastUserEventMs = 0L
        lastHlsHeadMs = 0L
        return connectWs(detailed)
    }

    override suspend fun tickWatch(): Pair<Boolean, String?> {
        var ch = currentChannel ?: return false to "Aktif Kick kanalı yok."
        val nowMs = System.currentTimeMillis()
        if ((nowMs - lastLiveCheckMs) >= 75_000L) {
            val refreshed = fetchChannelV2(ch.login)
            lastLiveCheckMs = nowMs
            if (refreshed == null) return false to "${ch.displayName} yayını sona erdi."
            val campGid = currentCampaign?.gameId
            if (!campGid.isNullOrBlank() && !refreshed.gameId.isNullOrBlank() && refreshed.gameId != campGid) {
                return false to "${ch.displayName} başka oyuna geçti (${refreshed.gameName})."
            }
            currentChannel = refreshed
            ch = refreshed
        }
        if (!wsOpen || ws == null) {
            if (!connectWs(ch)) {
                wsFailures++
                if (wsFailures >= 3) return false to "Kick WebSocket 3 kez bağlanamadı."
                return true to null
            }
        }
        val pingOk = wsSend(JSONObject().put("type", "ping"))
        if (!pingOk) {
            wsFailures++
            closeWs()
            if (wsFailures >= 3) return false to "Kick WebSocket kesildi."
            return true to null
        }
        if ((nowMs - lastUserEventMs) >= 55_000L && !ch.streamId.isNullOrBlank()) {
            val chIdVal: Any = ch.id.toLongOrNull() ?: ch.id
            val lsIdVal: Any = ch.streamId!!.toLongOrNull() ?: ch.streamId!!
            wsSend(
                JSONObject()
                    .put("type", "user_event")
                    .put(
                        "data",
                        JSONObject().put(
                            "message",
                            JSONObject()
                                .put("name", "tracking.user.watch.livestream")
                                .put("channel_id", chIdVal)
                                .put("livestream_id", lsIdVal)
                        )
                    )
            )
            lastUserEventMs = nowMs
        }
        if ((nowMs - lastHlsHeadMs) >= 60_000L) {
            lastHlsHeadMs = nowMs
            try { hlsLowestHead(ch) } catch (_: Exception) {}
        }
        wsFailures = 0
        return true to null
    }

    override suspend fun stopWatch() {
        closeWs()
        currentChannel = null
        currentCampaign = null
    }

    override suspend fun refreshProgress(campaigns: List<CampaignInfo>, channel: LiveChannel?): Pair<Boolean, Map<String, Int>> {
        if (!account.authenticated) return false to emptyMap()
        return try {
            val raw = fetchProgressRaw()
            val mut = campaigns.toMutableList()
            val updates = applyProgress(mut, raw)
            true to updates
        } catch (e: AuthRequiredException) {
            throw e
        } catch (_: ProviderException) {
            false to emptyMap()
        }
    }

    override suspend fun claimReward(campaign: CampaignInfo, reward: RewardInfo): Pair<Boolean, String> {
        if (reward.isClaimed) return true to "Ödül zaten alınmış."
        if (!account.authenticated) return false to "Kick hesabına giriş yapmalısınız."
        val extra = linkedMapOf("x-app-platform" to "web", "Content-Type" to "application/json")
        xsrfToken()?.let { extra["X-XSRF-TOKEN"] = it }
        val body = JSONObject().put("campaign_id", campaign.id).put("reward_id", reward.id).toString()
        val resp = httpRequest("POST", "https://web.kick.com/api/v1/drops/claim", headers(authenticated = true, extra = extra), jsonBody = body)
        if (resp.code in listOf(200, 201, 204)) return true to "Kick ödülü alındı."
        if (resp.code == 401) {
            account = account.copy(authenticated = false)
            throw AuthRequiredException("Kick oturumu geçersiz (HTTP 401).")
        }
        return false to "Kick talep başarısız (HTTP ${resp.code})."
    }
}
