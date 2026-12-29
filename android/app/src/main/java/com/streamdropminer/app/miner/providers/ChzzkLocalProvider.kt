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
import okhttp3.OkHttpClient
import org.json.JSONArray
import org.json.JSONObject
import java.net.URLEncoder
import java.time.Instant
import java.time.LocalDateTime
import java.time.ZoneOffset
import java.time.format.DateTimeFormatter

private const val CHZZK_UA =
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
private val KST_OFFSET = ZoneOffset.ofHours(9)
private val CHZZK_FMT = DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm:ss")

private fun parseChzzkInstant(raw: String?): Instant? {
    if (raw.isNullOrBlank()) return null
    parseIsoInstant(raw)?.let { return it }
    return try {
        LocalDateTime.parse(raw.trim(), CHZZK_FMT).toInstant(KST_OFFSET)
    } catch (_: Exception) {
        null
    }
}

class ChzzkLocalProvider(
    httpClient: OkHttpClient,
    bandwidth: BandwidthCounter,
    configGetter: () -> LocalConfig,
    logFn: (String, String, String) -> Unit,
    persistSessionFn: (String, JSONObject?) -> Unit,
    initialSession: JSONObject,
) : LocalPlatformProvider(httpClient, bandwidth, configGetter, logFn, persistSessionFn, initialSession) {

    override val name = "chzzk"
    override val displayName = "CHZZK"
    override val accentHex = "#00FFA3"
    override val tier = "full"
    override val tagline = "Naver CHZZK — canlı kampanya keşfi, otomatik ödül alma ve HLS HEAD."
    override val supportsPublicCampaigns = true
    override val loginUrl = "https://chzzk.naver.com"
    override val cookieDomains = listOf("naver.com", "chzzk.naver.com")

    private var variantUrl: String? = null
    private var lastDetailMs = 0L
    private val seenChunks = LinkedHashSet<String>()

    private fun extractCookie(payload: JSONObject, name: String): String {
        val direct = payload.optString(name.lowercase()).ifBlank { payload.optString(name) }.trim()
        if (direct.isNotBlank()) return direct
        val hdr = payload.optString("cookie_header")
        for (p in hdr.split(";")) {
            val idx = p.indexOf('=')
            if (idx > 0 && p.substring(0, idx).trim() == name) return p.substring(idx + 1).trim()
        }
        return ""
    }

    private fun cookieHeader(): String {
        val raw = sessionData.optString("cookie_header").trim()
        if (raw.isNotBlank()) return raw
        val aut = sessionData.optString("nid_aut").trim()
        val ses = sessionData.optString("nid_ses").trim()
        return listOfNotNull(
            aut.takeIf { it.isNotBlank() }?.let { "NID_AUT=$it" },
            ses.takeIf { it.isNotBlank() }?.let { "NID_SES=$it" },
        ).joinToString("; ")
    }

    private fun headers(authenticated: Boolean = false): Map<String, String> {
        val m = linkedMapOf(
            "Accept" to "application/json",
            "Origin" to "https://chzzk.naver.com",
            "Referer" to "https://chzzk.naver.com/",
            "User-Agent" to CHZZK_UA,
        )
        if (authenticated) cookieHeader().takeIf { it.isNotBlank() }?.let { m["Cookie"] = it }
        return m
    }

    override fun watchModeLabel(): String = "HLS HEAD (Sıfır Video)"
    override fun watchIntervalSeconds(): Int = 30
    override fun hasSavedCredentials(): Boolean =
        extractCookie(sessionData, "NID_AUT").isNotBlank() && extractCookie(sessionData, "NID_SES").isNotBlank()

    override suspend fun validateSession(): AccountState {
        if (!hasSavedCredentials()) {
            account = AccountState(authenticated = false)
            return account
        }
        val resp = httpRequest("GET", "https://comm-api.game.naver.com/nng_main/v1/user/getUserStatus", headers(authenticated = true))
        if (resp.code != 200) throw ProviderException("CHZZK doğrulama hatası (HTTP ${resp.code}).")
        val content = JSONObject(resp.body).optJSONObject("content") ?: JSONObject()
        val uid = content.optString("userIdHash")
        if (uid.isBlank()) {
            account = AccountState(authenticated = false, error = "CHZZK çerezleri (NID_AUT/NID_SES) geçersiz.")
            return account
        }
        val nick = content.optString("nickname").ifBlank { uid }
        account = AccountState(authenticated = true, userId = uid, username = nick)
        return account
    }

    override suspend fun loginWithCredentials(payload: JSONObject): AccountState {
        val aut = extractCookie(payload, "NID_AUT")
        val ses = extractCookie(payload, "NID_SES")
        if (aut.isBlank() || ses.isBlank()) throw AuthRequiredException("CHZZK için NID_AUT ve NID_SES çerezleri gereklidir.")
        val backup = JSONObject(sessionData.toString())
        sessionData = JSONObject()
            .put("nid_aut", aut)
            .put("nid_ses", ses)
            .put("cookie_header", "NID_AUT=$aut; NID_SES=$ses")
        return try {
            val acc = validateSession()
            if (!acc.authenticated) {
                sessionData = backup
                persistSession()
                throw AuthRequiredException(acc.error ?: "CHZZK girişi doğrulanamadı.")
            }
            persistSession()
            log("INFO", "CHZZK girişi başarılı: ${acc.username}.")
            acc
        } catch (e: Exception) {
            sessionData = backup
            throw e
        }
    }

    override suspend fun fetchCampaigns(): List<CampaignInfo> {
        val campNos = linkedMapOf<Int, JSONObject>()
        var nextQs = ""
        for (page in 0..2) {
            val resp = httpRequest("GET", "https://api.chzzk.naver.com/service/v1/categories/live?size=50$nextQs", headers())
            if (resp.code != 200) break
            val content = JSONObject(resp.body).optJSONObject("content") ?: break
            val rows = content.optJSONArray("data") ?: break
            for (i in 0 until rows.length()) {
                val cat = rows.optJSONObject(i) ?: continue
                val nos = cat.optJSONArray("dropsCampaignNos") ?: continue
                for (j in 0 until nos.length()) {
                    val no = nos.optInt(j, -1)
                    if (no > 0) campNos[no] = cat
                }
            }
            val nxt = content.optJSONObject("page")?.optJSONObject("next") ?: break
            val parts = mutableListOf<String>()
            val ks = nxt.keys()
            while (ks.hasNext()) {
                val k = ks.next()
                parts.add("${URLEncoder.encode(k, "UTF-8")}=${URLEncoder.encode(nxt.optString(k), "UTF-8")}")
            }
            if (parts.isEmpty()) break
            nextQs = "&" + parts.joinToString("&")
        }

        val now = Instant.now()
        val out = mutableListOf<CampaignInfo>()
        val subs = mutableListOf<SubRewardInfo>()
        for ((no, meta) in campNos.entries.take(24)) {
            val r = try {
                httpRequest("GET", "https://api.chzzk.naver.com/service/v2/drops/campaigns/$no", headers(authenticated = account.authenticated))
            } catch (_: Exception) {
                continue
            }
            if (r.code != 200) continue
            val raw = JSONObject(r.body).optJSONObject("content") ?: continue
            val startsDt = parseChzzkInstant(raw.optString("startDate"))
            val endsDt = parseChzzkInstant(raw.optString("endDate"))
            val stRaw = raw.optString("state").uppercase()
            val status = when {
                stRaw in listOf("ENDED", "EXPIRED", "CLOSED") || (endsDt != null && !endsDt.isAfter(now)) -> "expired"
                raw.optBoolean("dropsCampaignNotStarted", false) || (startsDt != null && startsDt.isAfter(now)) -> "upcoming"
                else -> "active"
            }
            val rewards = mutableListOf<RewardInfo>()
            val nonTime = mutableListOf<String>()
            val rList = raw.optJSONArray("rewardList") ?: JSONArray()
            for (i in 0 until rList.length()) {
                val rw = rList.optJSONObject(i) ?: continue
                val rno = rw.optString("rewardNo")
                if (rno.isBlank()) continue
                val cond = rw.optString("conditionType", "TIME_BASED").uppercase()
                val mins = rw.optInt("conditionForMinutes", 0)
                if (cond != "TIME_BASED") {
                    nonTime.add(rw.optString("title", "Ödül #$rno"))
                    continue
                }
                if (mins <= 0) continue
                rewards.add(
                    RewardInfo(
                        id = rno,
                        campaignId = no.toString(),
                        platform = this.name,
                        name = rw.optString("title", "Ödül #$rno"),
                        requiredMinutes = mins,
                        currentMinutes = 0,
                        progressPercent = 0.0,
                        isClaimed = false,
                        isReadyToClaim = false,
                    )
                )
            }
            val catType = raw.optString("categoryType").ifBlank { meta.optString("categoryType", "GAME") }
            val catId = raw.optString("categoryId").ifBlank { meta.optString("categoryId") }
            val gameName = raw.optString("categoryValue").ifBlank { meta.optString("categoryValue").ifBlank { catId.ifBlank { "CHZZK" } } }
            if (nonTime.isNotEmpty() && status != "expired") {
                subs.add(
                    SubRewardInfo(
                        id = "chzzk:$no",
                        platform = this.name,
                        name = raw.optString("title").ifBlank { gameName },
                        gameName = gameName,
                        ruleLabel = "Özel Koşul (CHZZK)",
                        rewardNames = nonTime,
                        status = status,
                        endsAt = endsDt?.toString(),
                        externalUrl = raw.optString("pcLinkUrl").ifBlank { "https://chzzk.naver.com/drops" },
                    )
                )
            }
            if (rewards.isEmpty()) continue
            out.add(
                CampaignInfo(
                    id = no.toString(),
                    platform = this.name,
                    name = raw.optString("title").ifBlank { gameName },
                    gameName = gameName,
                    gameId = catId,
                    status = status,
                    startsAt = startsDt?.toString(),
                    endsAt = endsDt?.toString(),
                    isFinished = false,
                    isAccountLinked = true,
                    accountLinkUrl = raw.optString("accountLinkUrl").ifBlank { raw.optString("pcLinkUrl").ifBlank { null } },
                    isGeneral = true,
                    rewards = rewards,
                    extra = mapOf("category_type" to catType, "category_id" to catId),
                )
            )
        }
        lastSubRewards = subs
        return out
    }

    override suspend fun findLiveChannels(campaign: CampaignInfo): List<LiveChannel> {
        val catType = campaign.extra["category_type"] ?: "GAME"
        val catId = URLEncoder.encode(campaign.extra["category_id"] ?: campaign.gameId ?: "", "UTF-8")
        val url = "https://api.chzzk.naver.com/service/v1/categories/$catType/$catId/drops-lives?size=20"
        val resp = httpRequest("GET", url, headers())
        if (resp.code != 200) return emptyList()
        val rows = JSONObject(resp.body).optJSONObject("content")?.optJSONArray("data") ?: return emptyList()
        val out = mutableListOf<LiveChannel>()
        for (i in 0 until rows.length()) {
            val row = rows.optJSONObject(i) ?: continue
            val ch = row.optJSONObject("channel") ?: continue
            val cid = ch.optString("channelId")
            if (cid.isBlank()) continue
            out.add(
                LiveChannel(
                    platform = this.name,
                    id = cid,
                    login = cid,
                    displayName = ch.optString("channelName").ifBlank { cid },
                    title = row.optString("liveTitle"),
                    gameName = row.optString("liveCategoryValue").ifBlank { campaign.gameName },
                    viewers = row.optInt("concurrentUserCount", 0),
                    isLive = true,
                    dropsEnabled = true,
                    url = "https://chzzk.naver.com/live/$cid",
                )
            )
        }
        return out.sortedByDescending { it.viewers }
    }

    override suspend fun resolveChannel(login: String): LiveChannel? {
        val cid = login.trim().removePrefix("https://chzzk.naver.com/live/").trim('/')
        if (cid.isBlank()) return null
        val resp = httpRequest("GET", "https://api.chzzk.naver.com/service/v3/channels/$cid/live-detail", headers(authenticated = account.authenticated))
        if (resp.code != 200) return null
        val c = JSONObject(resp.body).optJSONObject("content") ?: return null
        if (c.optString("status").uppercase() != "OPEN") return null
        val ch = c.optJSONObject("channel")
        return LiveChannel(
            platform = this.name,
            id = cid,
            login = cid,
            displayName = ch?.optString("channelName")?.ifBlank { cid } ?: cid,
            title = c.optString("liveTitle"),
            gameName = c.optString("liveCategoryValue"),
            viewers = c.optInt("concurrentUserCount", 0),
            isLive = true,
            dropsEnabled = true,
            url = "https://chzzk.naver.com/live/$cid",
        )
    }

    private suspend fun fetchVariant(channelId: String): String? {
        val resp = httpRequest("GET", "https://api.chzzk.naver.com/service/v3/channels/$channelId/live-detail", headers(authenticated = account.authenticated))
        if (resp.code != 200) return null
        val c = JSONObject(resp.body).optJSONObject("content") ?: return null
        if (c.optString("status").uppercase() != "OPEN") return null
        val pbStr = c.optString("livePlaybackJson")
        if (pbStr.isBlank()) return null
        val media = JSONObject(pbStr).optJSONArray("media") ?: return null
        var master: String? = null
        for (i in 0 until media.length()) {
            val m = media.optJSONObject(i) ?: continue
            if (m.optString("mediaId").equals("HLS", ignoreCase = true) && m.optString("path").isNotBlank()) {
                master = m.optString("path")
                break
            }
        }
        if (master == null) return null
        val mr = httpRequest("GET", master, headers = mapOf("User-Agent" to CHZZK_UA, "Referer" to "https://chzzk.naver.com/"), checkChallenge = false)
        if (mr.code >= 400) return null
        val vars = mr.body.lines().map { it.trim() }.filter { it.isNotBlank() && !it.startsWith("#") }.map { resolveRelativeUrl(master, it) }
        return vars.lastOrNull() ?: master
    }

    override suspend fun startWatch(channel: LiveChannel, campaign: CampaignInfo?): Boolean {
        stopWatch()
        val v = fetchVariant(channel.id) ?: return false
        currentChannel = channel
        variantUrl = v
        lastDetailMs = System.currentTimeMillis()
        seenChunks.clear()
        return true
    }

    override suspend fun tickWatch(): Pair<Boolean, String?> {
        val ch = currentChannel ?: return false to "Aktif CHZZK kanalı yok."
        val nowMs = System.currentTimeMillis()
        if (variantUrl == null || (nowMs - lastDetailMs) > 600_000L) {
            variantUrl = fetchVariant(ch.id) ?: return false to "${ch.displayName} yayını kapalı."
            lastDetailMs = nowMs
        }
        val pl = httpRequest("GET", variantUrl!!, headers = mapOf("User-Agent" to CHZZK_UA, "Referer" to "https://chzzk.naver.com/"), checkChallenge = false)
        if (pl.code >= 400) {
            variantUrl = null
            return false to "CHZZK akışı yanıt vermedi (HTTP ${pl.code})."
        }
        val segs = pl.body.lines().map { it.trim() }.filter { it.isNotBlank() && !it.startsWith("#") }.map { resolveRelativeUrl(variantUrl!!, it) }
        if (segs.isEmpty()) return false to "CHZZK parça listesi boş."
        val target = segs.firstOrNull { it !in seenChunks } ?: segs.last()
        val h = httpRequest("HEAD", target, headers = mapOf("User-Agent" to CHZZK_UA), checkChallenge = false)
        if (h.code >= 400) return false to "CHZZK HEAD HTTP ${h.code}"
        seenChunks.add(target)
        if (seenChunks.size > 100) seenChunks.clear()
        return true to null
    }

    override suspend fun stopWatch() {
        currentChannel = null
        variantUrl = null
        seenChunks.clear()
    }

    override suspend fun refreshProgress(campaigns: List<CampaignInfo>, channel: LiveChannel?): Pair<Boolean, Map<String, Int>> {
        if (!account.authenticated) return false to emptyMap()
        val updates = mutableMapOf<String, Int>()
        return try {
            val r = httpRequest("GET", "https://api.chzzk.naver.com/commercial/v2/drops/rewards/challenges", headers(authenticated = true))
            if (r.code == 200) {
                val arr = JSONObject(r.body).optJSONObject("content")?.optJSONArray("data") ?: JSONArray()
                for (i in 0 until arr.length()) {
                    val o = arr.optJSONObject(i) ?: continue
                    val rid = o.optString("rewardNo")
                    if (rid.isNotBlank()) updates[rid] = o.optInt("progressMinutes", o.optInt("watchedMinutes", 0))
                }
            }
            true to updates
        } catch (_: Exception) {
            false to updates
        }
    }

    override suspend fun claimReward(campaign: CampaignInfo, reward: RewardInfo): Pair<Boolean, String> {
        if (reward.isClaimed) return true to "Ödül zaten alınmış."
        val r = httpRequest("PUT", "https://api.chzzk.naver.com/commercial/v2/drops/rewards/${reward.id}/claim", headers(authenticated = true), jsonBody = "{}")
        return if (r.code in listOf(200, 201, 204)) true to "CHZZK ödülü alındı." else false to "CHZZK talep HTTP ${r.code}"
    }
}
