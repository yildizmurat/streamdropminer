package com.streamdropminer.app.miner.providers

import com.streamdropminer.app.data.CampaignInfo
import com.streamdropminer.app.data.LocalConfig
import com.streamdropminer.app.data.RewardInfo
import com.streamdropminer.app.miner.AccountState
import com.streamdropminer.app.miner.AuthRequiredException
import com.streamdropminer.app.miner.BandwidthCounter
import com.streamdropminer.app.miner.LiveChannel
import com.streamdropminer.app.miner.LocalPlatformProvider
import com.streamdropminer.app.miner.resolveRelativeUrl
import okhttp3.OkHttpClient
import org.json.JSONArray
import org.json.JSONObject
import java.net.URLDecoder
import java.net.URLEncoder

private const val STD_UA =
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"

private fun cookieHeaderOf(sessionData: JSONObject): String = sessionData.optString("cookie_header").trim()

private fun cookieValOf(sessionData: JSONObject, key: String): String {
    val direct = sessionData.optString(key.lowercase()).ifBlank { sessionData.optString(key) }.trim()
    if (direct.isNotBlank()) return direct
    for (p in cookieHeaderOf(sessionData).split(";")) {
        val idx = p.indexOf('=')
        if (idx > 0 && p.substring(0, idx).trim() == key) return p.substring(idx + 1).trim()
    }
    return ""
}

// --- 1. SOOP (ex-AfreecaTV) ---
class SoopLocalProvider(
    httpClient: OkHttpClient,
    bandwidth: BandwidthCounter,
    configGetter: () -> LocalConfig,
    logFn: (String, String, String) -> Unit,
    persistSessionFn: (String, JSONObject?) -> Unit,
    initialSession: JSONObject,
) : LocalPlatformProvider(httpClient, bandwidth, configGetter, logFn, persistSessionFn, initialSession) {
    override val name = "soop"
    override val displayName = "SOOP"
    override val accentHex = "#3B82F6"
    override val tier = "drops_live"
    override val tagline = "SOOP (eski AfreecaTV) — canlı [Drops] yayın keşfi ve düşük kotalı yoklama."
    override val supportsPublicCampaigns = true
    override val loginUrl = "https://www.sooplive.com"
    override val cookieDomains = listOf("sooplive.com", "sooplive.co.kr")

    private val cached = linkedMapOf<String, LiveChannel>()
    private var lastCheckMs = 0L

    override fun watchModeLabel() = "Canlı Yoklama (Sıfır Video)"
    override fun watchIntervalSeconds() = 45
    override fun hasSavedCredentials() = cookieHeaderOf(sessionData).isNotBlank()

    override suspend fun validateSession(): AccountState {
        val ck = cookieHeaderOf(sessionData).lowercase()
        if (ck.isBlank()) {
            account = AccountState(false)
            return account
        }
        val ok = listOf("authticket=", "pdboxticket=", "soop_", "session", "userid=").any { it in ck }
        account = if (ok) AccountState(true, username = "SOOP Hesabı") else AccountState(false, error = "SOOP oturum çerezi eksik.")
        return account
    }

    override suspend fun loginWithCredentials(payload: JSONObject): AccountState {
        val ck = payload.optString("cookie_header").ifBlank { payload.optString("token") }.trim()
        if (ck.isBlank()) throw AuthRequiredException("SOOP çerez başlığı boş.")
        val backup = JSONObject(sessionData.toString())
        sessionData = JSONObject().put("cookie_header", ck)
        val acc = validateSession()
        if (!acc.authenticated) {
            sessionData = backup
            throw AuthRequiredException(acc.error ?: "SOOP çerezleri geçersiz.")
        }
        persistSession()
        return acc
    }

    override suspend fun fetchCampaigns(): List<CampaignInfo> {
        cached.clear()
        val url = "https://live.sooplive.com/api/main_broad_list_api.php?selectType=action&selectValue=all&orderType=view_cnt&pageNo=1&lang=en_US"
        val r = httpRequest("GET", url, mapOf("User-Agent" to STD_UA, "Referer" to "https://www.sooplive.com/"))
        if (r.code != 200) return emptyList()
        val arr = JSONObject(r.body).optJSONArray("broad") ?: JSONArray()
        val watchSet = config.soopWatchChannels.map { it.lowercase() }.toSet()
        val out = mutableListOf<CampaignInfo>()
        for (i in 0 until arr.length()) {
            val b = arr.optJSONObject(i) ?: continue
            val uid = b.optString("user_id")
            if (uid.isBlank()) continue
            val isDrops = b.optInt("is_drops", 0) == 1 || "drops" in b.optString("broad_title").lowercase()
            if (!isDrops && uid.lowercase() !in watchSet) continue
            val ch = LiveChannel(
                platform = this.name,
                id = uid,
                login = uid,
                displayName = b.optString("user_nick").ifBlank { uid },
                title = b.optString("broad_title"),
                gameName = b.optString("broad_cate_name").ifBlank { "SOOP" },
                viewers = b.optInt("total_view_cnt", 0),
                isLive = true,
                dropsEnabled = isDrops,
                url = "https://play.sooplive.com/$uid",
                streamId = b.optString("broad_no").ifBlank { null },
            )
            cached[uid.lowercase()] = ch
            out.add(
                CampaignInfo(
                    id = "soop-$uid",
                    platform = this.name,
                    name = ch.title.take(70).ifBlank { ch.displayName },
                    gameName = ch.gameName,
                    status = "active",
                    isFinished = false,
                    isAccountLinked = true,
                    isGeneral = false,
                    allowedChannelLogins = listOf(uid),
                    rewards = listOf(RewardInfo("sr-$uid", "soop-$uid", this.name, "SOOP [Drops] yayını", 60, 0, 0.0, false, false)),
                )
            )
        }
        return out
    }

    override suspend fun findLiveChannels(campaign: CampaignInfo): List<LiveChannel> =
        campaign.allowedChannelLogins.mapNotNull { cached[it.lowercase()] }

    override suspend fun resolveChannel(login: String): LiveChannel? {
        val bid = login.trim().removePrefix("https://play.sooplive.com/").trim('/')
        if (bid.isBlank()) return null
        cached[bid.lowercase()]?.let { return it }
        val r = httpRequest("GET", "https://live.sooplive.com/afreeca/player_live_api.php?bjid=$bid", mapOf("User-Agent" to STD_UA))
        if (r.code != 200) return null
        val chObj = JSONObject(r.body).optJSONObject("CHANNEL") ?: return null
        if (chObj.optInt("RESULT", 0) != 1) return null
        return LiveChannel(this.name, bid, bid, chObj.optString("BJNICK").ifBlank { bid }, chObj.optString("TITLE"), "SOOP", url = "https://play.sooplive.com/$bid")
    }

    override suspend fun startWatch(channel: LiveChannel, campaign: CampaignInfo?): Boolean {
        currentChannel = channel
        lastCheckMs = System.currentTimeMillis()
        return true
    }

    override suspend fun tickWatch(): Pair<Boolean, String?> {
        val ch = currentChannel ?: return false to "Aktif SOOP kanalı yok."
        val now = System.currentTimeMillis()
        if ((now - lastCheckMs) >= 60_000L) {
            lastCheckMs = now
            val r = httpRequest(
                "GET",
                "https://live.sooplive.com/afreeca/player_live_api.php?bjid=${ch.login}",
                mapOf("User-Agent" to STD_UA, "Cookie" to cookieHeaderOf(sessionData)),
            )
            if (r.code != 200) return false to "SOOP HTTP ${r.code}"
            val res = JSONObject(r.body).optJSONObject("CHANNEL")?.optInt("RESULT", 0) ?: 0
            if (res != 1) return false to "${ch.displayName} yayını kapandı."
        }
        return true to null
    }

    override suspend fun stopWatch() { currentChannel = null }
    override suspend fun refreshProgress(campaigns: List<CampaignInfo>, channel: LiveChannel?) = true to emptyMap<String, Int>()
    override suspend fun claimReward(campaign: CampaignInfo, reward: RewardInfo) = false to "SOOP ödülleri SOOP envanterinden alınır."
}

// --- 2. VK Video Live ---
class VkVideoLocalProvider(
    httpClient: OkHttpClient,
    bandwidth: BandwidthCounter,
    configGetter: () -> LocalConfig,
    logFn: (String, String, String) -> Unit,
    persistSessionFn: (String, JSONObject?) -> Unit,
    initialSession: JSONObject,
) : LocalPlatformProvider(httpClient, bandwidth, configGetter, logFn, persistSessionFn, initialSession) {
    override val name = "vkvideo"
    override val displayName = "VK Video Live"
    override val accentHex = "#FF4400"
    override val tier = "drops_live"
    override val tagline = "VK Video Live (Rust/Warface/WoT drops) — canlı keşif + HLS HEAD."
    override val supportsPublicCampaigns = true
    override val loginUrl = "https://live.vkvideo.ru/"
    override val cookieDomains = listOf("live.vkvideo.ru", "vkvideo.ru")

    private val cached = linkedMapOf<String, LiveChannel>()
    private var lastCheckMs = 0L

    private fun headers(auth: Boolean = false): Map<String, String> {
        val m = linkedMapOf("Accept" to "application/json", "Origin" to "https://live.vkvideo.ru", "Referer" to "https://live.vkvideo.ru/", "User-Agent" to STD_UA)
        if (auth) {
            cookieHeaderOf(sessionData).takeIf { it.isNotBlank() }?.let { m["Cookie"] = it }
            sessionData.optString("token").takeIf { it.isNotBlank() }?.let { m["Authorization"] = "Bearer $it" }
        }
        return m
    }

    override fun watchModeLabel() = "HLS HEAD (Sıfır Video)"
    override fun watchIntervalSeconds() = 35
    override fun hasSavedCredentials() = cookieHeaderOf(sessionData).isNotBlank() || sessionData.optString("token").isNotBlank()

    override suspend fun validateSession(): AccountState {
        if (!hasSavedCredentials()) { account = AccountState(false); return account }
        val r = httpRequest("GET", "https://api.live.vkvideo.ru/v1/user/current", headers(auth = true))
        if (r.code == 200 && r.body.trim().startsWith("{")) {
            val d = JSONObject(r.body)
            val uname = d.optString("displayName").ifBlank { d.optString("nick").ifBlank { d.optString("id") } }
            if (uname.isNotBlank()) {
                account = AccountState(true, userId = d.optString("id"), username = uname)
                return account
            }
        }
        account = AccountState(false, error = "VK Video Live oturumu geçersiz (HTTP ${r.code}).")
        return account
    }

    override suspend fun loginWithCredentials(payload: JSONObject): AccountState {
        val tok = payload.optString("token").trim()
        val ck = payload.optString("cookie_header").trim()
        if (tok.isBlank() && ck.isBlank()) throw AuthRequiredException("VK Video Live token veya çerez boş.")
        val backup = JSONObject(sessionData.toString())
        sessionData = JSONObject().apply { if (tok.isNotBlank()) put("token", tok); if (ck.isNotBlank()) put("cookie_header", ck) }
        val acc = validateSession()
        if (!acc.authenticated) { sessionData = backup; throw AuthRequiredException(acc.error ?: "VK girişi başarısız.") }
        persistSession()
        return acc
    }

    private suspend fun fetchBlog(slug: String): LiveChannel? {
        val clean = slug.trim().removePrefix("https://live.vkvideo.ru/").trim('/').substringBefore('/')
        if (clean.isBlank()) return null
        val r = httpRequest("GET", "https://api.live.vkvideo.ru/v1/blog/$clean/public_video_stream", headers())
        if (r.code != 200) return null
        val o = JSONObject(r.body)
        if (!o.optBoolean("isOnline", false)) return null
        val user = o.optJSONObject("user")
        val cat = o.optJSONObject("category")
        val title = o.optString("title")
        var hls: String? = null
        val dataArr = o.optJSONArray("data") ?: JSONArray()
        for (i in 0 until dataArr.length()) {
            val pu = dataArr.optJSONObject(i)?.optJSONArray("playerUrls") ?: continue
            for (j in 0 until pu.length()) {
                val u = pu.optJSONObject(j) ?: continue
                if (u.optString("type") in listOf("live_playback_hls", "live_ondemand_hls", "hls") && u.optString("url").isNotBlank()) {
                    hls = u.optString("url")
                    break
                }
            }
            if (hls != null) break
        }
        return LiveChannel(
            platform = this.name,
            id = user?.optString("id")?.ifBlank { clean } ?: clean,
            login = clean,
            displayName = user?.optString("displayName")?.ifBlank { clean } ?: clean,
            title = title,
            gameName = cat?.optString("title")?.ifBlank { "VK Video Live" } ?: "VK Video Live",
            viewers = o.optJSONObject("count")?.optInt("viewers", 0) ?: 0,
            isLive = true,
            dropsEnabled = "drop" in title.lowercase() || "дроп" in title.lowercase(),
            url = "https://live.vkvideo.ru/$clean",
            playbackUrl = hls,
        )
    }

    override suspend fun fetchCampaigns(): List<CampaignInfo> {
        cached.clear()
        val slugs = config.vkvideoWatchChannels.map { it.trim() }.filter { it.isNotBlank() }.distinct()
        val out = mutableListOf<CampaignInfo>()
        for (s in slugs.take(12)) {
            val ch = try { fetchBlog(s) } catch (_: Exception) { null }
            if (ch != null) {
                cached[ch.login.lowercase()] = ch
                out.add(
                    CampaignInfo("vk-${ch.login}", this.name, ch.title.take(70).ifBlank { ch.displayName }, ch.gameName, status = "active", isFinished = false, isAccountLinked = true, accountLinkUrl = "https://live.vkvideo.ru/app/drops", isGeneral = false, allowedChannelLogins = listOf(ch.login), rewards = listOf(RewardInfo("vkr-${ch.login}", "vk-${ch.login}", this.name, "VK Drops yayını", 60, 0, 0.0, false, false)))
                )
            } else {
                out.add(
                    CampaignInfo("vk-$s", this.name, "$s (Çevrimdışı)", s, status = "upcoming", isFinished = false, isAccountLinked = true, isGeneral = false, allowedChannelLogins = listOf(s), rewards = emptyList())
                )
            }
        }
        return out
    }

    override suspend fun findLiveChannels(campaign: CampaignInfo): List<LiveChannel> =
        campaign.allowedChannelLogins.mapNotNull { cached[it.lowercase()] ?: fetchBlog(it) }

    override suspend fun resolveChannel(login: String): LiveChannel? = fetchBlog(login)

    override suspend fun startWatch(channel: LiveChannel, campaign: CampaignInfo?): Boolean {
        currentChannel = fetchBlog(channel.login) ?: return false
        lastCheckMs = System.currentTimeMillis()
        return true
    }

    override suspend fun tickWatch(): Pair<Boolean, String?> {
        var ch = currentChannel ?: return false to "Aktif VK kanalı yok."
        val now = System.currentTimeMillis()
        if ((now - lastCheckMs) >= 75_000L) {
            lastCheckMs = now
            ch = fetchBlog(ch.login) ?: return false to "${ch.displayName} yayını kapandı."
            currentChannel = ch
        }
        ch.playbackUrl?.let { pb ->
            try {
                val m = httpRequest("GET", pb, mapOf("User-Agent" to STD_UA), checkChallenge = false)
                val seg = m.body.lines().map { it.trim() }.filter { it.isNotBlank() && !it.startsWith("#") }.map { resolveRelativeUrl(pb, it) }.lastOrNull()
                if (seg != null) httpRequest("HEAD", seg, mapOf("User-Agent" to STD_UA), checkChallenge = false)
            } catch (_: Exception) {}
        }
        return true to null
    }

    override suspend fun stopWatch() { currentChannel = null }
    override suspend fun refreshProgress(campaigns: List<CampaignInfo>, channel: LiveChannel?) = true to emptyMap<String, Int>()
    override suspend fun claimReward(campaign: CampaignInfo, reward: RewardInfo) = false to "VK Video Live ödülleri live.vkvideo.ru/app/drops sayfasından alınır."
}

// --- 3. Bilibili Live ---
class BilibiliLocalProvider(
    httpClient: OkHttpClient,
    bandwidth: BandwidthCounter,
    configGetter: () -> LocalConfig,
    logFn: (String, String, String) -> Unit,
    persistSessionFn: (String, JSONObject?) -> Unit,
    initialSession: JSONObject,
) : LocalPlatformProvider(httpClient, bandwidth, configGetter, logFn, persistSessionFn, initialSession) {
    override val name = "bilibili"
    override val displayName = "Bilibili Live"
    override val accentHex = "#00A1D6"
    override val tier = "watchlist"
    override val tagline = "Bilibili Live — oda takip listesi + HLS HEAD."
    override val supportsPublicCampaigns = true
    override val loginUrl = "https://passport.bilibili.com/login"
    override val cookieDomains = listOf("bilibili.com", "live.bilibili.com")

    private val cached = linkedMapOf<String, LiveChannel>()
    private var lastCheckMs = 0L

    private fun cookieHdr(): String {
        val raw = cookieHeaderOf(sessionData)
        if (raw.isNotBlank()) return raw
        val s = sessionData.optString("sessdata")
        return if (s.isNotBlank()) "SESSDATA=$s" else ""
    }

    private fun headers(auth: Boolean = false): Map<String, String> {
        val m = linkedMapOf("Accept" to "application/json", "Referer" to "https://live.bilibili.com/", "User-Agent" to STD_UA)
        if (auth) cookieHdr().takeIf { it.isNotBlank() }?.let { m["Cookie"] = it }
        return m
    }

    override fun watchModeLabel() = "HLS HEAD (Sıfır Video)"
    override fun watchIntervalSeconds() = 40
    override fun hasSavedCredentials() = cookieHdr().isNotBlank()

    override suspend fun validateSession(): AccountState {
        if (!hasSavedCredentials()) { account = AccountState(false); return account }
        val r = httpRequest("GET", "https://api.bilibili.com/x/web-interface/nav", headers(auth = true))
        if (r.code == 200) {
            val body = JSONObject(r.body)
            val d = body.optJSONObject("data")
            if (body.optInt("code", -1) == 0 && d?.optBoolean("isLogin", false) == true) {
                account = AccountState(true, userId = d.optString("mid"), username = d.optString("uname"))
                return account
            }
        }
        account = AccountState(false, error = "Bilibili SESSDATA geçersiz.")
        return account
    }

    override suspend fun loginWithCredentials(payload: JSONObject): AccountState {
        val sess = payload.optString("sessdata").ifBlank { cookieValOf(payload, "SESSDATA") }
        val ck = payload.optString("cookie_header").trim()
        if (sess.isBlank() && ck.isBlank()) throw AuthRequiredException("Bilibili SESSDATA çerezi bulunamadı.")
        val backup = JSONObject(sessionData.toString())
        sessionData = JSONObject().apply { if (sess.isNotBlank()) put("sessdata", sess); if (ck.isNotBlank()) put("cookie_header", ck) }
        val acc = validateSession()
        if (!acc.authenticated) { sessionData = backup; throw AuthRequiredException(acc.error ?: "Bilibili girişi başarısız.") }
        persistSession()
        return acc
    }

    private suspend fun fetchRoom(raw: String): LiveChannel? {
        val rid = Regex("(\\d{1,12})").find(raw)?.groupValues?.get(1) ?: return null
        val r = httpRequest("GET", "https://api.live.bilibili.com/room/v1/Room/get_info?room_id=$rid", headers())
        if (r.code != 200) return null
        val b = JSONObject(r.body)
        if (b.optInt("code", -1) != 0) return null
        val d = b.optJSONObject("data") ?: return null
        if (d.optInt("live_status", 0) != 1) return null
        val realId = d.optString("room_id").ifBlank { rid }
        return LiveChannel(this.name, realId, realId, "Oda #$realId", d.optString("title"), d.optString("area_name").ifBlank { "Bilibili" }, viewers = d.optInt("online", 0), url = "https://live.bilibili.com/$realId")
    }

    override suspend fun fetchCampaigns(): List<CampaignInfo> {
        cached.clear()
        return config.bilibiliWatchRooms.distinct().take(12).map { rid ->
            val ch = try { fetchRoom(rid) } catch (_: Exception) { null }
            if (ch != null) {
                cached[ch.id] = ch
                CampaignInfo("bili-${ch.id}", this.name, ch.title.take(70).ifBlank { ch.displayName }, ch.gameName, status = "active", isFinished = false, isAccountLinked = true, isGeneral = false, allowedChannelLogins = listOf(ch.id), rewards = listOf(RewardInfo("br-${ch.id}", "bili-${ch.id}", this.name, "Bilibili canlı oda", 60, 0, 0.0, false, false)))
            } else {
                CampaignInfo("bili-$rid", this.name, "Oda #$rid (Çevrimdışı)", "Bilibili #$rid", status = "upcoming", isFinished = false, isAccountLinked = true, isGeneral = false, allowedChannelLogins = listOf(rid), rewards = emptyList())
            }
        }
    }

    override suspend fun findLiveChannels(campaign: CampaignInfo): List<LiveChannel> =
        campaign.allowedChannelLogins.mapNotNull { cached[it] ?: fetchRoom(it) }

    override suspend fun resolveChannel(login: String): LiveChannel? = fetchRoom(login)

    override suspend fun startWatch(channel: LiveChannel, campaign: CampaignInfo?): Boolean {
        currentChannel = fetchRoom(channel.login) ?: return false
        lastCheckMs = System.currentTimeMillis()
        return true
    }

    override suspend fun tickWatch(): Pair<Boolean, String?> {
        var ch = currentChannel ?: return false to "Aktif Bilibili odası yok."
        val now = System.currentTimeMillis()
        if ((now - lastCheckMs) >= 80_000L) {
            lastCheckMs = now
            ch = fetchRoom(ch.id) ?: return false to "Bilibili #${ch.id} çevrimdışı."
            currentChannel = ch
        }
        try {
            val pr = httpRequest("GET", "https://api.live.bilibili.com/room/v1/Room/playUrl?cid=${ch.id}&qn=80&platform=h5", headers(auth = account.authenticated), checkChallenge = false)
            val u = JSONObject(pr.body).optJSONObject("data")?.optJSONArray("durl")?.optJSONObject(0)?.optString("url").orEmpty()
            if (u.isNotBlank()) httpRequest("HEAD", u, headers(), checkChallenge = false)
        } catch (_: Exception) {}
        return true to null
    }

    override suspend fun stopWatch() { currentChannel = null }
    override suspend fun refreshProgress(campaigns: List<CampaignInfo>, channel: LiveChannel?) = true to emptyMap<String, Int>()
    override suspend fun claimReward(campaign: CampaignInfo, reward: RewardInfo) = false to "Bilibili ödülleri etkinlik sayfasından alınır."
}

// --- 4. Douyu ---
class DouyuLocalProvider(
    httpClient: OkHttpClient,
    bandwidth: BandwidthCounter,
    configGetter: () -> LocalConfig,
    logFn: (String, String, String) -> Unit,
    persistSessionFn: (String, JSONObject?) -> Unit,
    initialSession: JSONObject,
) : LocalPlatformProvider(httpClient, bandwidth, configGetter, logFn, persistSessionFn, initialSession) {
    override val name = "douyu"
    override val displayName = "Douyu"
    override val accentHex = "#FF7700"
    override val tier = "watchlist"
    override val tagline = "Douyu — açık RoomApi oda takip listesi."
    override val supportsPublicCampaigns = true
    override val loginUrl = "https://www.douyu.com/"
    override val cookieDomains = listOf("douyu.com")

    private val cached = linkedMapOf<String, LiveChannel>()
    private var lastCheckMs = 0L

    override fun watchModeLabel() = "Canlı Yoklama (Sıfır Video)"
    override fun watchIntervalSeconds() = 45
    override fun hasSavedCredentials() = cookieValOf(sessionData, "acf_auth").isNotBlank() || cookieValOf(sessionData, "acf_uid").isNotBlank()

    override suspend fun validateSession(): AccountState {
        if (!hasSavedCredentials()) { account = AccountState(false); return account }
        val u = cookieValOf(sessionData, "acf_nickname").ifBlank { cookieValOf(sessionData, "acf_uid").ifBlank { "Douyu" } }
        account = AccountState(true, username = u)
        return account
    }

    override suspend fun loginWithCredentials(payload: JSONObject): AccountState {
        val ck = payload.optString("cookie_header").ifBlank { payload.optString("token") }.trim()
        if (ck.isBlank()) throw AuthRequiredException("Douyu çerez başlığı boş.")
        val backup = JSONObject(sessionData.toString())
        sessionData = JSONObject().put("cookie_header", ck)
        val acc = validateSession()
        if (!acc.authenticated) { sessionData = backup; throw AuthRequiredException("Douyu acf_auth / acf_uid çerezi eksik.") }
        persistSession()
        return acc
    }

    private suspend fun fetchRoom(raw: String): LiveChannel? {
        val rid = Regex("(\\d{1,12})").find(raw)?.groupValues?.get(1) ?: return null
        val r = httpRequest("GET", "https://open.douyucdn.cn/api/RoomApi/room/$rid", mapOf("User-Agent" to STD_UA))
        if (r.code != 200) return null
        val b = JSONObject(r.body)
        if (b.optInt("error", -1) != 0) return null
        val d = b.optJSONObject("data") ?: return null
        if (d.optString("room_status") != "1") return null
        val realId = d.optString("room_id").ifBlank { rid }
        return LiveChannel(this.name, realId, realId, d.optString("owner_name").ifBlank { "Oda #$realId" }, d.optString("room_name"), d.optString("cate_name").ifBlank { "Douyu" }, viewers = d.optInt("online", 0), url = "https://www.douyu.com/$realId")
    }

    override suspend fun fetchCampaigns(): List<CampaignInfo> {
        cached.clear()
        return config.douyuWatchRooms.distinct().take(12).map { rid ->
            val ch = try { fetchRoom(rid) } catch (_: Exception) { null }
            if (ch != null) {
                cached[ch.id] = ch
                CampaignInfo("douyu-${ch.id}", this.name, ch.title.take(70).ifBlank { ch.displayName }, ch.gameName, status = "active", isFinished = false, isAccountLinked = true, isGeneral = false, allowedChannelLogins = listOf(ch.id), rewards = listOf(RewardInfo("dr-${ch.id}", "douyu-${ch.id}", this.name, "Douyu canlı oda", 60, 0, 0.0, false, false)))
            } else {
                CampaignInfo("douyu-$rid", this.name, "Oda #$rid (Çevrimdışı)", "Douyu #$rid", status = "upcoming", isFinished = false, isAccountLinked = true, isGeneral = false, allowedChannelLogins = listOf(rid), rewards = emptyList())
            }
        }
    }

    override suspend fun findLiveChannels(campaign: CampaignInfo): List<LiveChannel> =
        campaign.allowedChannelLogins.mapNotNull { cached[it] ?: fetchRoom(it) }

    override suspend fun resolveChannel(login: String): LiveChannel? = fetchRoom(login)
    override suspend fun startWatch(channel: LiveChannel, campaign: CampaignInfo?): Boolean {
        currentChannel = fetchRoom(channel.login) ?: return false
        lastCheckMs = System.currentTimeMillis()
        return true
    }

    override suspend fun tickWatch(): Pair<Boolean, String?> {
        val ch = currentChannel ?: return false to "Aktif Douyu odası yok."
        val now = System.currentTimeMillis()
        if ((now - lastCheckMs) >= 85_000L) {
            lastCheckMs = now
            currentChannel = fetchRoom(ch.id) ?: return false to "Douyu #${ch.id} çevrimdışı."
        }
        return true to null
    }

    override suspend fun stopWatch() { currentChannel = null }
    override suspend fun refreshProgress(campaigns: List<CampaignInfo>, channel: LiveChannel?) = true to emptyMap<String, Int>()
    override suspend fun claimReward(campaign: CampaignInfo, reward: RewardInfo) = false to "Douyu ödülleri etkinlik sayfasından alınır."
}

// --- 5. Steam Broadcast ---
class SteamLocalProvider(
    httpClient: OkHttpClient,
    bandwidth: BandwidthCounter,
    configGetter: () -> LocalConfig,
    logFn: (String, String, String) -> Unit,
    persistSessionFn: (String, JSONObject?) -> Unit,
    initialSession: JSONObject,
) : LocalPlatformProvider(httpClient, bandwidth, configGetter, logFn, persistSessionFn, initialSession) {
    override val name = "steam"
    override val displayName = "Steam Yayın"
    override val accentHex = "#66C0F4"
    override val tier = "watchlist"
    override val tagline = "Steam etkinlik yayınları — MPD heartbeat + otomatik envanter drop'u."
    override val supportsPublicCampaigns = true
    override val loginUrl = "https://steamcommunity.com/login/home/"
    override val cookieDomains = listOf("steamcommunity.com")

    private val cached = linkedMapOf<String, LiveChannel>()
    private var broadcastId = "0"
    private var viewerToken = "0"
    private var heartbeatSec = 30

    private fun cookieHdr(): String {
        val raw = cookieHeaderOf(sessionData)
        if (raw.isNotBlank()) return raw
        val sec = cookieValOf(sessionData, "steamLoginSecure")
        val sid = cookieValOf(sessionData, "sessionid")
        return listOfNotNull(
            sec.takeIf { it.isNotBlank() }?.let { "steamLoginSecure=$it" },
            sid.takeIf { it.isNotBlank() }?.let { "sessionid=$it" },
        ).joinToString("; ")
    }

    private fun headers(auth: Boolean = false): Map<String, String> {
        val m = linkedMapOf("User-Agent" to STD_UA, "Referer" to "https://steamcommunity.com/")
        if (auth) cookieHdr().takeIf { it.isNotBlank() }?.let { m["Cookie"] = it }
        return m
    }

    override fun watchModeLabel() = "MPD Heartbeat + HLS HEAD"
    override fun watchIntervalSeconds() = heartbeatSec.coerceIn(20, 60)
    override fun hasSavedCredentials() = cookieValOf(sessionData, "steamLoginSecure").isNotBlank()

    override suspend fun validateSession(): AccountState {
        val sec = cookieValOf(sessionData, "steamLoginSecure")
        if (sec.isBlank()) { account = AccountState(false); return account }
        val decoded = try { URLDecoder.decode(sec, "UTF-8") } catch (_: Exception) { sec }
        val sid64 = Regex("(7656119\\d{10})").find(decoded)?.groupValues?.get(1)
        account = if (sid64 != null) AccountState(true, userId = sid64, username = "Steam:$sid64") else AccountState(false, error = "steamLoginSecure geçersiz.")
        return account
    }

    override suspend fun loginWithCredentials(payload: JSONObject): AccountState {
        val sec = payload.optString("steam_login_secure").ifBlank { cookieValOf(payload, "steamLoginSecure") }
        val sid = payload.optString("sessionid").ifBlank { cookieValOf(payload, "sessionid") }
        if (sec.isBlank()) throw AuthRequiredException("steamLoginSecure çerezi bulunamadı.")
        val backup = JSONObject(sessionData.toString())
        sessionData = JSONObject().put("steam_login_secure", sec).put("sessionid", sid)
        val acc = validateSession()
        if (!acc.authenticated) { sessionData = backup; throw AuthRequiredException(acc.error ?: "Steam girişi başarısız.") }
        persistSession()
        return acc
    }

    private suspend fun fetchMpd(steamId: String): JSONObject? {
        val r = httpRequest("GET", "https://steamcommunity.com/broadcast/getbroadcastmpd/?steamid=$steamId&broadcastid=0&viewertoken=0&sessionid=${cookieValOf(sessionData, "sessionid")}", headers(auth = account.authenticated))
        if (r.code != 200 || !r.body.trim().startsWith("{")) return null
        val o = JSONObject(r.body)
        return if (o.optString("success") == "ready") o else null
    }

    override suspend fun fetchCampaigns(): List<CampaignInfo> {
        cached.clear()
        val ids = config.steamWatchIds.mapNotNull { Regex("(7656119\\d{10})").find(it)?.groupValues?.get(1) }.distinct()
        return ids.take(12).map { sid ->
            val mpd = try { fetchMpd(sid) } catch (_: Exception) { null }
            if (mpd != null) {
                val ch = LiveChannel(this.name, sid, sid, "Steam #$sid", mpd.optString("title", "Steam Yayını"), "Steam", url = "https://steamcommunity.com/broadcast/watch/$sid", streamId = mpd.optString("broadcastid"), playbackUrl = mpd.optString("hls_url").ifBlank { null })
                cached[sid] = ch
                CampaignInfo("steam-$sid", this.name, ch.title.take(70), "Steam Yayın", status = "active", isFinished = false, isAccountLinked = true, isGeneral = false, allowedChannelLogins = listOf(sid), rewards = listOf(RewardInfo("str-$sid", "steam-$sid", this.name, "Steam Etkinlik Drop'u (~15 dk)", 15, 0, 0.0, false, false)))
            } else {
                CampaignInfo("steam-$sid", this.name, "Steam #$sid (Çevrimdışı)", "Steam Yayın", status = "upcoming", isFinished = false, isAccountLinked = true, isGeneral = false, allowedChannelLogins = listOf(sid), rewards = emptyList())
            }
        }
    }

    override suspend fun findLiveChannels(campaign: CampaignInfo): List<LiveChannel> =
        campaign.allowedChannelLogins.mapNotNull { cached[it] ?: resolveChannel(it) }

    override suspend fun resolveChannel(login: String): LiveChannel? {
        val sid = Regex("(7656119\\d{10})").find(login)?.groupValues?.get(1) ?: return null
        val mpd = fetchMpd(sid) ?: return null
        return LiveChannel(this.name, sid, sid, "Steam #$sid", mpd.optString("title", "Steam Yayını"), "Steam", url = "https://steamcommunity.com/broadcast/watch/$sid", streamId = mpd.optString("broadcastid"), playbackUrl = mpd.optString("hls_url").ifBlank { null })
    }

    override suspend fun startWatch(channel: LiveChannel, campaign: CampaignInfo?): Boolean {
        val mpd = fetchMpd(channel.login) ?: return false
        broadcastId = mpd.optString("broadcastid", "0")
        viewerToken = mpd.optString("viewertoken", "0")
        heartbeatSec = mpd.optInt("heartbeat_interval", 30)
        currentChannel = channel.copy(streamId = broadcastId, playbackUrl = mpd.optString("hls_url").ifBlank { channel.playbackUrl })
        return true
    }

    override suspend fun tickWatch(): Pair<Boolean, String?> {
        val ch = currentChannel ?: return false to "Aktif Steam yayını yok."
        val url = "https://steamcommunity.com/broadcast/heartbeat/?steamid=${ch.login}&broadcastid=$broadcastId&viewertoken=$viewerToken"
        val r = httpRequest("POST", url, headers(auth = true))
        if (r.code == 400) {
            val mpd = fetchMpd(ch.login) ?: return false to "Steam yayını kapandı."
            broadcastId = mpd.optString("broadcastid", "0")
            viewerToken = mpd.optString("viewertoken", "0")
            return true to null
        }
        return if (r.code == 200) true to null else false to "Steam heartbeat HTTP ${r.code}"
    }

    override suspend fun stopWatch() { currentChannel = null }
    override suspend fun refreshProgress(campaigns: List<CampaignInfo>, channel: LiveChannel?) = true to emptyMap<String, Int>()
    override suspend fun claimReward(campaign: CampaignInfo, reward: RewardInfo) = false to "Steam drop'ları envanterinize otomatik düşer."
}

// --- 6. YouTube Gaming ---
class YouTubeLocalProvider(
    httpClient: OkHttpClient,
    bandwidth: BandwidthCounter,
    configGetter: () -> LocalConfig,
    logFn: (String, String, String) -> Unit,
    persistSessionFn: (String, JSONObject?) -> Unit,
    initialSession: JSONObject,
) : LocalPlatformProvider(httpClient, bandwidth, configGetter, logFn, persistSessionFn, initialSession) {
    override val name = "youtube"
    override val displayName = "YouTube"
    override val accentHex = "#FF0033"
    override val tier = "watchlist"
    override val tagline = "YouTube espor kanalları takip listesi — watchtime ping (sıfır video)."
    override val supportsPublicCampaigns = true
    override val loginUrl = "https://www.youtube.com/account_sharing"
    override val cookieDomains = listOf("youtube.com")

    private val cached = linkedMapOf<String, LiveChannel>()
    private var watchtimeUrl: String? = null
    private var startedMs = 0L
    private var cpn = ""

    private fun headers(auth: Boolean = false): Map<String, String> {
        val m = linkedMapOf("User-Agent" to STD_UA, "Accept-Language" to "en-US,en;q=0.9", "Referer" to "https://www.youtube.com/")
        if (auth) cookieHeaderOf(sessionData).takeIf { it.isNotBlank() }?.let { m["Cookie"] = it }
        return m
    }

    override fun watchModeLabel() = "Watchtime Ping (Sıfır Video)"
    override fun watchIntervalSeconds() = 40
    override fun hasSavedCredentials() = cookieHeaderOf(sessionData).isNotBlank()

    override suspend fun validateSession(): AccountState {
        val ck = cookieHeaderOf(sessionData)
        if (ck.isBlank()) { account = AccountState(false); return account }
        val ok = listOf("SAPISID=", "SID=", "__Secure-3PAPISID=", "__Secure-3PSID=").any { it in ck }
        account = if (ok) AccountState(true, username = "YouTube Hesabı") else AccountState(false, error = "YouTube SID/SAPISID çerezi eksik.")
        return account
    }

    override suspend fun loginWithCredentials(payload: JSONObject): AccountState {
        val ck = payload.optString("cookie_header").ifBlank { payload.optString("token") }.trim()
        if (ck.isBlank()) throw AuthRequiredException("YouTube çerez başlığı boş.")
        val backup = JSONObject(sessionData.toString())
        sessionData = JSONObject().put("cookie_header", ck)
        val acc = validateSession()
        if (!acc.authenticated) { sessionData = backup; throw AuthRequiredException(acc.error ?: "YouTube çerezleri geçersiz.") }
        persistSession()
        return acc
    }

    private fun liveUrlFor(handle: String): String {
        val h = handle.trim()
        return when {
            h.startsWith("http") -> h
            h.startsWith("watch?v=") -> "https://www.youtube.com/$h"
            h.startsWith("channel/") -> "https://www.youtube.com/$h/live"
            h.startsWith("@") -> "https://www.youtube.com/$h/live"
            else -> "https://www.youtube.com/@$h/live"
        }
    }

    private fun extractPlayerJson(html: String): JSONObject? {
        val marker = "ytInitialPlayerResponse"
        val idx = html.indexOf(marker)
        if (idx < 0) return null
        val start = html.indexOf('{', idx)
        if (start < 0) return null
        var depth = 0
        var inStr = false
        var esc = false
        for (i in start until html.length) {
            val ch = html[i]
            if (inStr) {
                if (esc) esc = false
                else if (ch == '\\') esc = true
                else if (ch == '"') inStr = false
            } else {
                when (ch) {
                    '"' -> inStr = true
                    '{' -> depth++
                    '}' -> {
                        depth--
                        if (depth == 0) {
                            return try { JSONObject(html.substring(start, i + 1)) } catch (_: Exception) { null }
                        }
                    }
                }
            }
        }
        return null
    }

    private suspend fun probeLive(handle: String): LiveChannel? {
        val r = httpRequest("GET", liveUrlFor(handle), headers(auth = account.authenticated))
        if (r.code != 200 || "consent.youtube.com" in r.finalUrl) return null
        val pr = extractPlayerJson(r.body) ?: return null
        val vd = pr.optJSONObject("videoDetails") ?: return null
        if (!vd.optBoolean("isLive", false)) return null
        val vid = vd.optString("videoId")
        if (vid.isBlank()) return null
        val tracking = pr.optJSONObject("playbackTracking")
        val wt = tracking?.optJSONObject("videostatsWatchtimeUrl")?.optString("baseUrl").orEmpty()
        val hls = pr.optJSONObject("streamingData")?.optString("hlsManifestUrl").orEmpty()
        val author = vd.optString("author").ifBlank { handle }
        return LiveChannel(
            platform = this.name,
            id = vd.optString("channelId").ifBlank { handle },
            login = handle,
            displayName = author,
            title = vd.optString("title"),
            gameName = author,
            isLive = true,
            url = "https://www.youtube.com/watch?v=$vid",
            streamId = vid,
            playbackUrl = hls.ifBlank { null },
            extra = if (wt.isNotBlank()) mapOf("watchtime" to wt) else emptyMap(),
        )
    }

    override suspend fun fetchCampaigns(): List<CampaignInfo> {
        cached.clear()
        return config.youtubeWatchChannels.distinct().take(12).map { h ->
            val ch = try { probeLive(h) } catch (_: Exception) { null }
            if (ch != null) {
                cached[h] = ch
                CampaignInfo("yt-$h", this.name, ch.title.take(70).ifBlank { ch.displayName }, ch.displayName, status = "active", isFinished = false, isAccountLinked = true, isGeneral = false, allowedChannelLogins = listOf(h), rewards = listOf(RewardInfo("ytr-$h", "yt-$h", this.name, "YouTube canlı espor yayını", 60, 0, 0.0, false, false)))
            } else {
                CampaignInfo("yt-$h", this.name, "$h (Çevrimdışı)", h, status = "upcoming", isFinished = false, isAccountLinked = true, isGeneral = false, allowedChannelLogins = listOf(h), rewards = emptyList())
            }
        }
    }

    override suspend fun findLiveChannels(campaign: CampaignInfo): List<LiveChannel> =
        campaign.allowedChannelLogins.mapNotNull { cached[it] ?: probeLive(it) }

    override suspend fun resolveChannel(login: String): LiveChannel? = probeLive(login)

    override suspend fun startWatch(channel: LiveChannel, campaign: CampaignInfo?): Boolean {
        val ch = probeLive(channel.login) ?: return false
        currentChannel = ch
        watchtimeUrl = ch.extra["watchtime"]
        startedMs = System.currentTimeMillis()
        val alphabet = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-"
        cpn = (1..16).map { alphabet.random() }.joinToString("")
        return true
    }

    override suspend fun tickWatch(): Pair<Boolean, String?> {
        val ch = currentChannel ?: return false to "Aktif YouTube kanalı yok."
        val et = ((System.currentTimeMillis() - startedMs) / 1000L).coerceAtLeast(1L)
        watchtimeUrl?.let { base ->
            val sep = if ('?' in base) "&" else "?"
            val u = "${base}${sep}cpn=${URLEncoder.encode(cpn, "UTF-8")}&st=${(et - 40).coerceAtLeast(0)}&et=$et&state=playing"
            try { httpRequest("GET", u, headers(auth = true), checkChallenge = false) } catch (_: Exception) {}
        }
        ch.playbackUrl?.let { hls ->
            try { httpRequest("HEAD", hls, headers(), checkChallenge = false) } catch (_: Exception) {}
        }
        return true to null
    }

    override suspend fun stopWatch() { currentChannel = null; watchtimeUrl = null }
    override suspend fun refreshProgress(campaigns: List<CampaignInfo>, channel: LiveChannel?) = true to emptyMap<String, Int>()
    override suspend fun claimReward(campaign: CampaignInfo, reward: RewardInfo) = false to "YouTube ödülleri bağlı oyun hesabınıza otomatik gönderilir."
}
