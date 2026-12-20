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
import com.streamdropminer.app.miner.slugifyGame
import kotlinx.coroutines.delay
import okhttp3.OkHttpClient
import org.json.JSONArray
import org.json.JSONObject
import java.net.URLEncoder
import java.security.SecureRandom
import java.time.Instant

private data class TwitchProfile(
    val key: String,
    val clientUrl: String,
    val clientId: String,
    val userAgent: String,
)

private val TWITCH_DEFAULT_CID = "kd1unb4b3q4t58fwlpcbzcbnm76a8fp"

private val TWITCH_PROFILES = mapOf(
    "kd1unb4b3q4t58fwlpcbzcbnm76a8fp" to TwitchProfile(
        "ANDROID_APP",
        "https://www.twitch.tv",
        "kd1unb4b3q4t58fwlpcbzcbnm76a8fp",
        "Dalvik/2.1.0 (Linux; U; Android 16; SM-S911B Build/TP1A.220624.014) tv.twitch.android.app/31.8.0/3108006",
    ),
    "kimne78kx3ncx6brgo4mv6wki5h1ko" to TwitchProfile(
        "WEB",
        "https://www.twitch.tv",
        "kimne78kx3ncx6brgo4mv6wki5h1ko",
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36",
    ),
    "r8s4dac0uhzifbpu9sjdiwzctle17ff" to TwitchProfile(
        "MOBILE_WEB",
        "https://m.twitch.tv",
        "r8s4dac0uhzifbpu9sjdiwzctle17ff",
        "Mozilla/5.0 (Linux; Android 16; SM-S911B) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Mobile Safari/537.36",
    ),
)

private val GQL_HASHES = mapOf(
    "Inventory" to ("Inventory" to "8337eb8541b314040b0edde0c09c5c7a2783ba1960aa9edfbf3bac16d0fec404"),
    "Campaigns" to ("ViewerDropsDashboard" to "c16bb890cc8ce7647a96ee69cd313d423a378a3dedadf630a1017cde18975feb"),
    "CampaignDetails" to ("DropCampaignDetails" to "039277bf98f3130929262cc7c6efd9c141ca3749cb6dca442fc8ead9a53f77c1"),
    "ClaimDrop" to ("DropsPage_ClaimDropRewards" to "a455deea71bdc9015b78eb49f4acfbce8baa7ccbedd28e549bb025bd0f751930"),
    "CurrentDrop" to ("DropCurrentSessionContext" to "4d06b702d25d652afb9ef835d2a550031f1cf762b193523a92166f40ea3d142b"),
    "GetStreamInfo" to ("VideoPlayerStreamInfoOverlayChannel" to "198492e0857f6aedead9665c81c5a06d67b25b58034649687124083ff288597d"),
    "AvailableDrops" to ("DropsHighlightService_AvailableDrops" to "782dad0f032942260171d2d80a654f88bdd0c5a9dddc392e9bc92218a0f42d20"),
    "PlaybackAccessToken" to ("PlaybackAccessToken" to "ed230aa1e33e07eebb8928504583da78a5173989fadfb1ac94be06a04f3cdbe9"),
    "GameDirectory" to ("DirectoryPage_Game" to "86bcceb4e8b1a51256ff8eed8bd8aae4acacf80d737efe904f84f3aeadf8cafd"),
    "SlugRedirect" to ("DirectoryGameRedirect" to "1f0300090caceec51f33c5e20647aceff9017f740f223c3c532ba6fa59f6b6cc"),
    "ChannelPointsContext" to ("ChannelPointsContext" to "374314de591e69925fce3ddc2bcf085796f56ebb8cad67a0daa3165c03adc345"),
    "ClaimCommunityPoints" to ("ClaimCommunityPoints" to "46aaeebe02c99afdf4fc97c7c0cba964124bf6b0af229395f1f6d1feed05b3d0"),
)

private val BOX_ART_RE = Regex("-\\{width\\}x\\{height\\}|-\\d+x\\d+(?=\\.[a-zA-Z]+$)")

private fun randomHex(bytes: Int): String {
    val arr = ByteArray(bytes)
    SecureRandom().nextBytes(arr)
    return arr.joinToString("") { "%02x".format(it) }
}

private fun deepMerge(primary: JSONObject, secondary: JSONObject): JSONObject {
    val merged = JSONObject(secondary.toString())
    val keys = primary.keys()
    while (keys.hasNext()) {
        val k = keys.next()
        val pv = primary.opt(k)
        if (pv == null || pv == JSONObject.NULL) continue
        val sv = merged.opt(k)
        if (pv is JSONObject && sv is JSONObject) {
            merged.put(k, deepMerge(pv, sv))
        } else {
            merged.put(k, pv)
        }
    }
    return merged
}

class TwitchLocalProvider(
    httpClient: OkHttpClient,
    bandwidth: BandwidthCounter,
    configGetter: () -> LocalConfig,
    logFn: (String, String, String) -> Unit,
    persistSessionFn: (String, JSONObject?) -> Unit,
    initialSession: JSONObject,
) : LocalPlatformProvider(httpClient, bandwidth, configGetter, logFn, persistSessionFn, initialSession) {

    override val name = "twitch"
    override val displayName = "Twitch"
    override val accentHex = "#9146FF"
    override val tier = "full"
    override val tagline = "Tam kampanya keşfi, otomatik ödül alma ve sıfır video HLS HEAD."
    override val supportsPublicCampaigns = false
    override val loginUrl =
        "https://www.twitch.tv/login?client_id=$TWITCH_DEFAULT_CID&redirect_params=client_id%3D$TWITCH_DEFAULT_CID%26redirect_uri%3Dhttps%253A%252F%252Fwww.twitch.tv%252F%26response_type%3Dtoken"
    override val cookieDomains = listOf("twitch.tv")

    private val sessionId = randomHex(8)
    private var variantPlaylistUrl: String? = null
    private var playlistFetchedAtMs: Long = 0L
    private val seenChunks = LinkedHashSet<String>()

    private fun profile(): TwitchProfile {
        val cid = sessionData.optString("client_id").ifBlank { TWITCH_DEFAULT_CID }
        return TWITCH_PROFILES[cid] ?: TwitchProfile(
            "CUSTOM",
            "https://www.twitch.tv",
            cid,
            TWITCH_PROFILES[TWITCH_DEFAULT_CID]!!.userAgent,
        )
    }

    private fun accessToken(): String = sessionData.optString("access_token").trim()

    private fun deviceId(): String {
        val cur = sessionData.optString("device_id")
        if (cur.isNotBlank()) return cur
        val fresh = randomHex(16)
        sessionData.put("device_id", fresh)
        return fresh
    }

    private fun gqlHeaders(): Map<String, String> {
        val tok = accessToken()
        if (tok.isBlank()) throw AuthRequiredException("Twitch oturumu açık değil.")
        val p = profile()
        return mapOf(
            "Accept" to "application/json",
            "Accept-Language" to "en-US",
            "Cache-Control" to "no-cache",
            "Client-Id" to p.clientId,
            "Client-Session-Id" to sessionId,
            "X-Device-Id" to deviceId(),
            "Origin" to p.clientUrl,
            "Referer" to p.clientUrl,
            "User-Agent" to p.userAgent,
            "Authorization" to "OAuth $tok",
        )
    }

    private fun buildOp(key: String, vars: JSONObject = JSONObject()): JSONObject {
        val (opName, hash) = GQL_HASHES[key] ?: throw ProviderException("Bilinmeyen GQL: $key")
        return JSONObject()
            .put("operationName", opName)
            .put("variables", vars)
            .put(
                "extensions",
                JSONObject().put(
                    "persistedQuery",
                    JSONObject().put("version", 1).put("sha256Hash", hash)
                )
            )
    }

    private suspend fun gqlRequestObj(op: JSONObject): JSONObject {
        val arr = gqlRequestRaw(op.toString(), expectArray = false)
        return arr.optJSONObject(0) ?: JSONObject()
    }

    private suspend fun gqlRequestBatch(ops: List<JSONObject>): List<JSONObject> {
        if (ops.isEmpty()) return emptyList()
        val arr = JSONArray().apply { ops.forEach { put(it) } }
        val res = gqlRequestRaw(arr.toString(), expectArray = true)
        return (0 until res.length()).mapNotNull { res.optJSONObject(it) }
    }

    private suspend fun gqlRequestRaw(body: String, expectArray: Boolean): JSONArray {
        var lastErr = "GQL hatası"
        for (attempt in 0..2) {
            val resp = httpRequest("POST", "https://gql.twitch.tv/gql", gqlHeaders(), jsonBody = body)
            if (resp.code == 401) {
                account = account.copy(authenticated = false)
                throw AuthRequiredException("Twitch oturumu geçersiz (HTTP 401). Tekrar giriş yapın.")
            }
            if (resp.code >= 500 && attempt < 2) {
                delay((attempt + 1) * 1500L)
                continue
            }
            if (resp.code != 200) throw ProviderException("Twitch GQL HTTP ${resp.code}")

            val items = if (expectArray) JSONArray(resp.body) else JSONArray().put(JSONObject(resp.body))
            var shouldRetry = false
            for (i in 0 until items.length()) {
                val item = items.optJSONObject(i) ?: continue
                val errs = item.optJSONArray("errors") ?: continue
                for (j in 0 until errs.length()) {
                    val msg = errs.optJSONObject(j)?.optString("message").orEmpty()
                    lastErr = msg
                    if ((msg == "service error" || msg == "PersistedQueryNotFound") && attempt < 1) {
                        shouldRetry = true
                        break
                    }
                    if (msg == "unauthenticated") {
                        account = account.copy(authenticated = false)
                        throw AuthRequiredException("Twitch GQL yetkilendirme reddedildi.")
                    }
                    if (msg == "failed integrity check") {
                        throw ProviderException("Twitch bütünlük kontrolü reddedildi. Tarayıcıdan tekrar giriş yapın.")
                    }
                }
                if (shouldRetry) break
            }
            if (shouldRetry) {
                delay(2000L)
                continue
            }
            return items
        }
        throw ProviderException("Twitch GQL başarısız: $lastErr")
    }

    override fun watchModeLabel(): String = "HLS HEAD (Sıfır Video)"
    override fun watchIntervalSeconds(): Int = 20
    override fun hasSavedCredentials(): Boolean = accessToken().isNotBlank()

    override suspend fun validateSession(): AccountState {
        val tok = accessToken()
        if (tok.isBlank()) {
            account = AccountState(authenticated = false)
            return account
        }
        val resp = httpRequest(
            "GET",
            "https://id.twitch.tv/oauth2/validate",
            headers = mapOf("Authorization" to "OAuth $tok", "Accept" to "application/json"),
            checkChallenge = false,
        )
        if (resp.code == 401) {
            account = AccountState(authenticated = false, error = "Twitch token geçersiz veya süresi dolmuş.")
            return account
        }
        if (resp.code != 200) throw ProviderException("Twitch doğrulama hatası (HTTP ${resp.code}).")
        val data = JSONObject(resp.body)
        val uid = data.optString("user_id")
        val login = data.optString("login")
        val cid = data.optString("client_id")
        if (uid.isBlank()) {
            account = AccountState(authenticated = false, error = "Twitch kullanıcı kimliği alınamadı.")
            return account
        }
        sessionData.put("client_id", cid)
        sessionData.put("user_id", uid)
        sessionData.put("login", login)
        deviceId()
        persistSession()
        account = AccountState(authenticated = true, userId = uid, username = login, clientId = cid)
        return account
    }

    override suspend fun loginWithCredentials(payload: JSONObject): AccountState {
        var tok = payload.optString("token").ifBlank { payload.optString("access_token") }.trim()
        if (tok.startsWith("oauth ", ignoreCase = true)) tok = tok.substring(6).trim()
        if (tok.isBlank()) throw AuthRequiredException("Geçerli bir Twitch OAuth / auth-token girmelisiniz.")
        val backup = JSONObject(sessionData.toString())
        sessionData = JSONObject().put("access_token", tok)
        val dev = payload.optString("device_id")
        if (dev.isNotBlank()) sessionData.put("device_id", dev)
        return try {
            val acc = validateSession()
            if (!acc.authenticated) {
                sessionData = backup
                persistSession()
                throw AuthRequiredException(acc.error ?: "Twitch token doğrulanamadı.")
            }
            log("INFO", "Giriş başarılı: ${acc.username} (${profile().key}).")
            acc
        } catch (e: Exception) {
            sessionData = backup
            throw e
        }
    }

    private fun parseRewardCampaign(raw: JSONObject, now: Instant): SubRewardInfo? {
        val id = raw.optString("id")
        if (id.isBlank()) return null
        val startsStr = raw.optString("startsAt").ifBlank { raw.optString("startAt") }.ifBlank { null }
        val endsStr = raw.optString("endsAt").ifBlank { raw.optString("endAt") }.ifBlank { null }
        val endsAt = parseIsoInstant(endsStr)
        val startsAt = parseIsoInstant(startsStr)
        val rawStatus = raw.optString("status").uppercase()
        if (rawStatus == "EXPIRED" || (endsAt != null && !endsAt.isAfter(now))) return null
        val status = if (startsAt != null && startsAt.isAfter(now)) "upcoming" else "active"

        val game = raw.optJSONObject("game")
        val brand = raw.optString("brand").trim()
        val gameName = game?.optString("displayName")?.ifBlank { game.optString("name") }?.ifBlank { brand } ?: brand.ifBlank { "Twitch" }
        val name = raw.optString("name").ifBlank { gameName }
        val summary = raw.optString("summary").ifBlank { raw.optString("instructions") }.take(300)
        val unlock = raw.optJSONObject("unlockRequirements")
        var reqSubs = unlock?.optInt("subsGoal", 0) ?: 0
        if (reqSubs <= 0) reqSubs = raw.optInt("subsGoal", raw.optInt("requiredCount", 0))

        val rNames = mutableListOf<String>()
        val rwArr = raw.optJSONArray("rewards")
        if (rwArr != null) {
            for (i in 0 until rwArr.length()) {
                val r = rwArr.optJSONObject(i) ?: continue
                r.optString("name").takeIf { it.isNotBlank() }?.let { rNames.add(it) }
                if (reqSubs <= 0) reqSubs = r.optInt("subsGoal", 0)
            }
        }
        val lower = "$name $summary".lowercase()
        val label = when {
            "gift" in lower || "hediye" in lower -> if (reqSubs > 0) "$reqSubs Hediye Abonelik" else "Hediye Abonelik / Abonelik"
            reqSubs > 0 -> "$reqSubs Abonelik (Support a Streamer)"
            else -> "Abonelik / Support a Streamer"
        }
        return SubRewardInfo(
            id = "twitch:$id",
            platform = this.name,
            name = name,
            gameName = gameName,
            summary = summary,
            ruleLabel = label,
            requiredSubs = reqSubs,
            rewardNames = rNames.distinct(),
            status = status,
            endsAt = endsStr,
            externalUrl = raw.optString("externalURL").ifBlank { "https://www.twitch.tv/drops/campaigns" },
            isSitewide = raw.optBoolean("isSitewide", false),
        )
    }

    internal fun parseCampaign(raw: JSONObject, claimedBenefits: Map<String, Instant?>, now: Instant): CampaignInfo? {
        val game = raw.optJSONObject("game") ?: return null
        val gameId = game.optString("id")
        if (gameId.isBlank()) return null
        val cid = raw.optString("id")
        if (cid.isBlank()) return null

        val startsStr = raw.optString("startAt").ifBlank { null }
        val endsStr = raw.optString("endAt").ifBlank { null }
        val startsAt = parseIsoInstant(startsStr)
        val endsAt = parseIsoInstant(endsStr)
        val rawStatus = raw.optString("status").uppercase()
        val status = when {
            rawStatus == "EXPIRED" || (endsAt != null && !endsAt.isAfter(now)) -> "expired"
            startsAt != null && startsAt.isAfter(now) -> "upcoming"
            else -> "active"
        }

        val selfEdge = raw.optJSONObject("self")
        var isLinked = selfEdge?.optBoolean("isAccountConnected", false) ?: false
        val linkUrl = raw.optString("accountLinkURL").ifBlank { null }

        val allow = raw.optJSONObject("allow")
        val allowedLogins = mutableListOf<String>()
        if (allow != null && allow.optBoolean("isEnabled", true)) {
            val chArr = allow.optJSONArray("channels")
            if (chArr != null) {
                for (i in 0 until chArr.length()) {
                    val ch = chArr.optJSONObject(i) ?: continue
                    val lg = ch.optString("name").ifBlank { ch.optString("login") }.lowercase()
                    if (lg.isNotBlank()) allowedLogins.add(lg)
                }
            }
        }

        val rewards = mutableListOf<RewardInfo>()
        val dropsArr = raw.optJSONArray("timeBasedDrops")
        if (dropsArr != null) {
            for (i in 0 until dropsArr.length()) {
                val d = dropsArr.optJSONObject(i) ?: continue
                val did = d.optString("id")
                if (did.isBlank()) continue
                val bEdges = d.optJSONArray("benefitEdges")
                val bNames = mutableListOf<String>()
                val bIds = mutableListOf<String>()
                var hasBadge = false
                if (bEdges != null) {
                    for (j in 0 until bEdges.length()) {
                        val b = bEdges.optJSONObject(j)?.optJSONObject("benefit") ?: continue
                        b.optString("id").takeIf { it.isNotBlank() }?.let { bIds.add(it) }
                        b.optString("name").takeIf { it.isNotBlank() }?.let { bNames.add(it) }
                        val dist = b.optString("distributionType").uppercase()
                        if (dist == "BADGE" || dist == "EMOTE") hasBadge = true
                    }
                }
                val dSelf = d.optJSONObject("self")
                var claimId = dSelf?.optString("dropInstanceID")?.ifBlank { null }
                var isClaimed = dSelf?.optBoolean("isClaimed", false) ?: false
                val dStart = parseIsoInstant(d.optString("startAt").ifBlank { null })
                val dEnd = parseIsoInstant(d.optString("endAt").ifBlank { null })
                if (!isClaimed && bIds.isNotEmpty() && dStart != null && dEnd != null) {
                    if (bIds.all { bid -> val dt = claimedBenefits[bid]; dt != null && !dt.isBefore(dStart) && dt.isBefore(dEnd) }) {
                        isClaimed = true
                    }
                }
                val reqMin = d.optInt("requiredMinutesWatched", 0)
                val curMin = if (isClaimed) reqMin else (dSelf?.optInt("currentMinutesWatched", 0) ?: 0)
                val clamped = if (reqMin > 0) curMin.coerceAtMost(reqMin) else curMin
                if (claimId == null && !isClaimed && reqMin > 0 && clamped >= reqMin && !account.userId.isNullOrBlank()) {
                    claimId = "${account.userId}#$cid#$did"
                }
                val preIds = mutableListOf<String>()
                val preArr = d.optJSONArray("preconditionDrops")
                if (preArr != null) {
                    for (k in 0 until preArr.length()) {
                        preArr.optJSONObject(k)?.optString("id")?.takeIf { it.isNotBlank() }?.let { preIds.add(it) }
                    }
                }
                val pct = when {
                    isClaimed -> 100.0
                    reqMin <= 0 -> 0.0
                    else -> ((clamped.toDouble() / reqMin.toDouble()) * 100.0).coerceIn(0.0, 100.0)
                }
                val ready = !isClaimed && (claimId != null || (reqMin > 0 && clamped >= reqMin))
                rewards.add(
                    RewardInfo(
                        id = did,
                        campaignId = cid,
                        platform = this.name,
                        name = if (bNames.isNotEmpty()) bNames.joinToString(", ") else d.optString("name", "Ödül"),
                        requiredMinutes = reqMin,
                        currentMinutes = clamped,
                        progressPercent = pct,
                        isClaimed = isClaimed,
                        isReadyToClaim = ready,
                        claimId = claimId,
                        isBadgeOrEmote = hasBadge,
                        preconditionIds = preIds,
                    )
                )
            }
        }
        if (rewards.isEmpty() && status != "upcoming" && status != "expired") return null
        if (rewards.isNotEmpty() && rewards.all { it.isBadgeOrEmote }) isLinked = true

        val gameName = game.optString("displayName").ifBlank { game.optString("name").ifBlank { "Bilinmeyen Oyun" } }
        val gameSlug = game.optString("slug").ifBlank { slugifyGame(gameName) }
        val boxArt = game.optString("boxArtURL").ifBlank { null }?.let { BOX_ART_RE.replace(it, "-285x380") }
        val isFinished = if (rewards.isEmpty()) status != "upcoming" else rewards.all { it.isClaimed || it.requiredMinutes <= 0 }
        return CampaignInfo(
            id = cid,
            platform = this.name,
            name = raw.optString("name").ifBlank { gameName },
            gameName = gameName,
            gameId = gameId,
            gameSlug = gameSlug,
            imageUrl = boxArt,
            status = status,
            startsAt = startsStr,
            endsAt = endsStr,
            isFinished = isFinished,
            isAccountLinked = isLinked,
            accountLinkUrl = linkUrl,
            isGeneral = allowedLogins.isEmpty(),
            allowedChannelLogins = allowedLogins.distinct(),
            rewards = rewards,
        )
    }

    override suspend fun fetchCampaigns(): List<CampaignInfo> {
        if (!account.authenticated) validateSession()
        if (!account.authenticated) throw AuthRequiredException("Twitch kampanyaları için giriş yapmalısınız.")

        val fetchRw = config.remindSubRewards
        val (invResp, campResp) = try {
            gqlRequestObj(buildOp("Inventory", JSONObject().put("fetchRewardCampaigns", fetchRw))) to
                gqlRequestObj(buildOp("Campaigns", JSONObject().put("fetchRewardCampaigns", fetchRw)))
        } catch (e: ProviderException) {
            if (!fetchRw) throw e
            gqlRequestObj(buildOp("Inventory", JSONObject().put("fetchRewardCampaigns", false))) to
                gqlRequestObj(buildOp("Campaigns", JSONObject().put("fetchRewardCampaigns", false)))
        }

        val curUserInv = invResp.optJSONObject("data")?.optJSONObject("currentUser") ?: JSONObject()
        val inventory = curUserInv.optJSONObject("inventory") ?: JSONObject()
        val claimedBenefits = mutableMapOf<String, Instant?>()
        val ged = inventory.optJSONArray("gameEventDrops")
        if (ged != null) {
            for (i in 0 until ged.length()) {
                val b = ged.optJSONObject(i) ?: continue
                val bid = b.optString("id")
                if (bid.isNotBlank()) claimedBenefits[bid] = parseIsoInstant(b.optString("lastAwardedAt").ifBlank { null })
            }
        }

        val mergedRaw = linkedMapOf<String, JSONObject>()
        val ongoing = inventory.optJSONArray("dropCampaignsInProgress")
        if (ongoing != null) {
            for (i in 0 until ongoing.length()) {
                val c = ongoing.optJSONObject(i) ?: continue
                val id = c.optString("id")
                if (id.isNotBlank()) mergedRaw[id] = c
            }
        }

        val curUserCamp = campResp.optJSONObject("data")?.optJSONObject("currentUser") ?: JSONObject()
        val now = Instant.now()
        val subMap = linkedMapOf<String, SubRewardInfo>()
        listOfNotNull(
            curUserCamp.optJSONArray("rewardCampaignsAvailableToUser"),
            curUserInv.optJSONArray("rewardCampaignsAvailableToUser"),
            inventory.optJSONArray("rewardCampaigns"),
        ).forEach { arr ->
            for (i in 0 until arr.length()) {
                val o = arr.optJSONObject(i) ?: continue
                parseRewardCampaign(o, now)?.let { subMap[it.id] = it }
            }
        }
        lastSubRewards = subMap.values.toList()

        val availList = curUserCamp.optJSONArray("dropCampaigns") ?: JSONArray()
        val availMap = linkedMapOf<String, JSONObject>()
        var expiredAdded = 0
        for (i in 0 until availList.length()) {
            val c = availList.optJSONObject(i) ?: continue
            val cid = c.optString("id")
            if (cid.isBlank()) continue
            val st = c.optString("status").uppercase()
            if (st == "ACTIVE" || st == "UPCOMING") {
                availMap[cid] = c
            } else if (cid !in mergedRaw && expiredAdded < 25 && c.optJSONObject("game") != null) {
                mergedRaw[cid] = c
                expiredAdded++
            }
        }

        val chVar = account.userId ?: account.username ?: ""
        for (batchIds in availMap.keys.toList().chunked(20)) {
            val ops = batchIds.map { cid ->
                buildOp("CampaignDetails", JSONObject().put("channelLogin", chVar).put("dropID", cid))
            }
            val details = try {
                gqlRequestBatch(ops)
            } catch (e: ProviderException) {
                log("WARNING", "Bazı kampanya detayları alınamadı: ${e.message}")
                continue
            }
            for (item in details) {
                val dc = item.optJSONObject("data")?.optJSONObject("user")?.optJSONObject("dropCampaign") ?: continue
                val cid = dc.optString("id")
                if (cid.isBlank()) continue
                val combined = availMap[cid]?.let { deepMerge(it, dc) } ?: dc
                val existing = mergedRaw[cid]
                if (existing != null) {
                    val exDrops = mutableMapOf<String, JSONObject>()
                    val exArr = existing.optJSONArray("timeBasedDrops")
                    if (exArr != null) {
                        for (i in 0 until exArr.length()) {
                            val d = exArr.optJSONObject(i) ?: continue
                            d.optString("id").takeIf { it.isNotBlank() }?.let { exDrops[it] = d }
                        }
                    }
                    val newArr = JSONArray()
                    val cDrops = combined.optJSONArray("timeBasedDrops")
                    if (cDrops != null) {
                        for (i in 0 until cDrops.length()) {
                            val d = cDrops.optJSONObject(i) ?: continue
                            val did = d.optString("id")
                            newArr.put(exDrops[did]?.let { deepMerge(it, d) } ?: d)
                        }
                    }
                    val full = deepMerge(existing, combined)
                    if (newArr.length() > 0) full.put("timeBasedDrops", newArr)
                    mergedRaw[cid] = full
                } else {
                    mergedRaw[cid] = combined
                }
            }
        }
        for ((cid, rawC) in availMap) {
            if (cid !in mergedRaw && rawC.optJSONObject("game") != null) mergedRaw[cid] = rawC
        }

        return mergedRaw.values.mapNotNull { parseCampaign(it, claimedBenefits, now) }
    }

    private suspend fun bulkStreamInfo(logins: List<String>): List<LiveChannel> {
        val live = mutableListOf<LiveChannel>()
        for (batch in logins.take(40).chunked(20)) {
            val ops = batch.map { buildOp("GetStreamInfo", JSONObject().put("channel", it)) }
            val results = try {
                gqlRequestBatch(ops)
            } catch (_: ProviderException) {
                continue
            }
            batch.zip(results).forEach { (reqLogin, item) ->
                val user = item.optJSONObject("data")?.optJSONObject("user") ?: return@forEach
                val stream = user.optJSONObject("stream") ?: return@forEach
                val uid = user.optString("id")
                val login = user.optString("login").ifBlank { reqLogin }.lowercase()
                if (uid.isBlank() || login.isBlank()) return@forEach
                val settings = user.optJSONObject("broadcastSettings")
                val game = settings?.optJSONObject("game")
                live.add(
                    LiveChannel(
                        platform = this.name,
                        id = uid,
                        login = login,
                        displayName = user.optString("displayName").ifBlank { login },
                        title = settings?.optString("title").orEmpty(),
                        gameName = game?.optString("displayName")?.ifBlank { game.optString("name") }.orEmpty(),
                        gameId = game?.optString("id")?.ifBlank { null },
                        viewers = stream.optInt("viewersCount", 0),
                        isLive = true,
                        dropsEnabled = true,
                        url = "https://www.twitch.tv/$login",
                        streamId = stream.optString("id").ifBlank { null },
                    )
                )
            }
        }
        return live.sortedByDescending { it.viewers }
    }

    private suspend fun filterByAvailableDrops(channels: List<LiveChannel>, campaign: CampaignInfo): List<LiveChannel> {
        if (channels.isEmpty()) return emptyList()
        val verified = mutableListOf<LiveChannel>()
        for (batch in channels.take(24).chunked(12)) {
            val ops = batch.map { buildOp("AvailableDrops", JSONObject().put("channelID", it.id)) }
            val results = try {
                gqlRequestBatch(ops)
            } catch (_: ProviderException) {
                return channels
            }
            batch.zip(results).forEach { (ch, item) ->
                val arr = item.optJSONObject("data")?.optJSONObject("channel")?.optJSONArray("viewerDropCampaigns")
                if (arr != null) {
                    for (i in 0 until arr.length()) {
                        if (arr.optJSONObject(i)?.optString("id") == campaign.id) {
                            verified.add(ch.copy(dropsEnabled = true))
                            break
                        }
                    }
                }
            }
        }
        return verified
    }

    override suspend fun findLiveChannels(campaign: CampaignInfo): List<LiveChannel> {
        if (!campaign.isGeneral && campaign.allowedChannelLogins.isNotEmpty()) {
            var channels = bulkStreamInfo(campaign.allowedChannelLogins)
            if (!campaign.gameId.isNullOrBlank()) {
                val matching = channels.filter { it.gameId == campaign.gameId }
                if (matching.isNotEmpty()) channels = matching
            }
            if (config.availableDropsCheck && channels.isNotEmpty()) {
                val v = filterByAvailableDrops(channels, campaign)
                if (v.isNotEmpty()) return v
            }
            return channels
        }

        var slug = campaign.gameSlug?.ifBlank { null } ?: slugifyGame(campaign.gameName)
        for (filters in listOf(JSONArray().put("DROPS_ENABLED"), JSONArray())) {
            val vars = JSONObject()
                .put("limit", 24)
                .put("imageWidth", 50)
                .put("includeCostreaming", false)
                .put("slug", slug)
                .put("sortTypeIsRecency", false)
                .put(
                    "options",
                    JSONObject()
                        .put("broadcasterLanguages", JSONArray())
                        .put("freeformTags", JSONObject.NULL)
                        .put("includeRestricted", JSONArray().put("SUB_ONLY_LIVE"))
                        .put("recommendationsContext", JSONObject().put("platform", "web"))
                        .put("sort", "RELEVANCE")
                        .put("systemFilters", filters)
                        .put("tags", JSONArray())
                        .put("requestID", "JIRA-VXP-2397")
                )
            val resp = gqlRequestObj(buildOp("GameDirectory", vars))
            val gameNode = resp.optJSONObject("data")?.optJSONObject("game")
            if (gameNode == null && filters.length() > 0) {
                val redir = try {
                    gqlRequestObj(buildOp("SlugRedirect", JSONObject().put("name", campaign.gameName)))
                        .optJSONObject("data")?.optJSONObject("game")?.optString("slug").orEmpty()
                } catch (_: ProviderException) {
                    ""
                }
                if (redir.isNotBlank() && redir != slug) {
                    slug = redir
                    continue
                }
                return emptyList()
            }
            if (gameNode == null) continue
            val edges = gameNode.optJSONObject("streams")?.optJSONArray("edges") ?: continue
            val list = mutableListOf<LiveChannel>()
            for (i in 0 until edges.length()) {
                val node = edges.optJSONObject(i)?.optJSONObject("node") ?: continue
                val bc = node.optJSONObject("broadcaster") ?: continue
                val lg = bc.optString("login").lowercase()
                val bid = bc.optString("id")
                if (lg.isBlank() || bid.isBlank()) continue
                val g = node.optJSONObject("game")
                list.add(
                    LiveChannel(
                        platform = this.name,
                        id = bid,
                        login = lg,
                        displayName = bc.optString("displayName").ifBlank { lg },
                        title = node.optString("title"),
                        gameName = g?.optString("displayName")?.ifBlank { g.optString("name") } ?: campaign.gameName,
                        gameId = g?.optString("id")?.ifBlank { null } ?: campaign.gameId,
                        viewers = node.optInt("viewersCount", 0),
                        isLive = true,
                        dropsEnabled = filters.length() > 0,
                        url = "https://www.twitch.tv/$lg",
                        streamId = node.optString("id").ifBlank { null },
                    )
                )
            }
            if (list.isNotEmpty()) {
                if (config.availableDropsCheck) {
                    val v = filterByAvailableDrops(list, campaign)
                    if (v.isNotEmpty()) return v
                    continue
                }
                return list
            }
        }
        return emptyList()
    }

    override suspend fun resolveChannel(login: String): LiveChannel? {
        val cleaned = login.trim().lowercase()
            .removePrefix("https://www.twitch.tv/")
            .removePrefix("https://twitch.tv/")
            .trim('/')
        if (cleaned.isBlank()) return null
        return bulkStreamInfo(listOf(cleaned)).firstOrNull()
    }

    private suspend fun fetchVariantPlaylist(channel: LiveChannel): String? {
        val vars = JSONObject()
            .put("isLive", true)
            .put("isVod", false)
            .put("login", channel.login)
            .put("platform", "web")
            .put("playerType", "site")
            .put("vodID", "")
        val resp = gqlRequestObj(buildOp("PlaybackAccessToken", vars))
        val td = resp.optJSONObject("data")?.optJSONObject("streamPlaybackAccessToken") ?: return null
        val value = URLEncoder.encode(td.optString("value"), "UTF-8")
        val sig = URLEncoder.encode(td.optString("signature"), "UTF-8")
        if (value.isBlank() || sig.isBlank()) return null
        val rand = (100000..999999).random()
        val masterUrl = "https://usher.ttvnw.net/api/channel/hls/${channel.login}.m3u8?sig=$sig&token=$value&p=$rand"
        val mResp = httpRequest(
            "GET",
            masterUrl,
            headers = mapOf("User-Agent" to profile().userAgent, "Connection" to "close"),
            checkChallenge = false,
        )
        if (mResp.code >= 400) return null
        val urls = mResp.body.lines().map { it.trim() }.filter { it.startsWith("http") }
        return urls.lastOrNull()
    }

    override suspend fun startWatch(channel: LiveChannel, campaign: CampaignInfo?): Boolean {
        stopWatch()
        val variant = fetchVariantPlaylist(channel) ?: return false
        currentChannel = channel
        variantPlaylistUrl = variant
        playlistFetchedAtMs = System.currentTimeMillis()
        seenChunks.clear()
        return true
    }

    override suspend fun tickWatch(): Pair<Boolean, String?> {
        val ch = currentChannel ?: return false to "Aktif kanal yok."
        val nowMs = System.currentTimeMillis()
        if (variantPlaylistUrl == null || (nowMs - playlistFetchedAtMs) > 720_000L) {
            val refreshed = fetchVariantPlaylist(ch) ?: return false to "${ch.displayName} yayını kapalı."
            variantPlaylistUrl = refreshed
            playlistFetchedAtMs = nowMs
        }
        var plResp = httpRequest(
            "GET",
            variantPlaylistUrl!!,
            headers = mapOf("User-Agent" to profile().userAgent, "Connection" to "close"),
            checkChallenge = false,
        )
        if (plResp.code == 401 || plResp.code == 403) {
            val refreshed = fetchVariantPlaylist(ch) ?: return false to "HLS oynatma belirteci yenilenemedi."
            variantPlaylistUrl = refreshed
            playlistFetchedAtMs = nowMs
            plResp = httpRequest(
                "GET",
                variantPlaylistUrl!!,
                headers = mapOf("User-Agent" to profile().userAgent, "Connection" to "close"),
                checkChallenge = false,
            )
        }
        if (plResp.code >= 400) {
            variantPlaylistUrl = null
            return false to "Yayın akışı yanıt vermedi (HTTP ${plResp.code})."
        }
        val chunks = plResp.body.lines().map { it.trim() }.filter { it.startsWith("http") }
        if (chunks.isEmpty()) return false to "HLS parça listesi boş."

        val newChunks = chunks.filter { it !in seenChunks }
        val targets = if (newChunks.isNotEmpty()) newChunks else chunks.takeLast(1)
        var succeeded = 0
        for (u in targets) {
            val h = httpRequest("HEAD", u, headers = mapOf("User-Agent" to profile().userAgent), checkChallenge = false)
            if (h.code == 200) {
                seenChunks.add(u)
                succeeded++
            } else if (h.code != 404) {
                return false to "HLS HEAD hatası (HTTP ${h.code})."
            }
        }
        if (succeeded == 0) {
            variantPlaylistUrl = null
            return false to "HLS parçalarının tamamı 404 döndü."
        }
        if (seenChunks.size > 120) {
            val keep = chunks.takeLast(40)
            seenChunks.clear()
            seenChunks.addAll(keep)
        }
        return true to null
    }

    override suspend fun stopWatch() {
        currentChannel = null
        variantPlaylistUrl = null
        seenChunks.clear()
    }

    override suspend fun refreshProgress(campaigns: List<CampaignInfo>, channel: LiveChannel?): Pair<Boolean, Map<String, Int>> {
        val updates = mutableMapOf<String, Int>()
        val target = channel ?: currentChannel
        if (target != null) {
            try {
                val ctx = gqlRequestObj(buildOp("CurrentDrop", JSONObject().put("channelID", target.id).put("channelLogin", "")))
                val s = ctx.optJSONObject("data")?.optJSONObject("currentUser")?.optJSONObject("dropCurrentSession")
                val did = s?.optString("dropID").orEmpty()
                if (did.isNotBlank()) {
                    updates[did] = s!!.optInt("currentMinutesWatched", 0)
                    return true to updates
                }
            } catch (_: ProviderException) {
            }
        }
        return try {
            val inv = gqlRequestObj(buildOp("Inventory", JSONObject().put("fetchRewardCampaigns", false)))
            val ongoing = inv.optJSONObject("data")?.optJSONObject("currentUser")?.optJSONObject("inventory")?.optJSONArray("dropCampaignsInProgress")
            if (ongoing != null) {
                for (i in 0 until ongoing.length()) {
                    val drops = ongoing.optJSONObject(i)?.optJSONArray("timeBasedDrops") ?: continue
                    for (j in 0 until drops.length()) {
                        val d = drops.optJSONObject(j) ?: continue
                        val did = d.optString("id")
                        if (did.isNotBlank()) {
                            updates[did] = d.optJSONObject("self")?.optInt("currentMinutesWatched", 0) ?: 0
                        }
                    }
                }
            }
            true to updates
        } catch (_: ProviderException) {
            false to updates
        }
    }

    override suspend fun claimReward(campaign: CampaignInfo, reward: RewardInfo): Pair<Boolean, String> {
        if (reward.isClaimed) return true to "Ödül zaten alınmış."
        val claimId = reward.claimId ?: account.userId?.let { "$it#${campaign.id}#${reward.id}" }
            ?: return false to "claim_id bulunamadı."
        val resp = gqlRequestObj(buildOp("ClaimDrop", JSONObject().put("input", JSONObject().put("dropInstanceID", claimId))))
        val errs = resp.optJSONArray("errors")
        if (errs != null) return false to errs.toString()
        val status = resp.optJSONObject("data")?.optJSONObject("claimDropRewards")?.optString("status").orEmpty()
        return if (status == "ELIGIBLE_FOR_ALL" || status == "DROP_INSTANCE_ALREADY_CLAIMED") {
            true to "Ödül başarıyla alındı."
        } else {
            false to "Twitch talep yanıtı: ${status.ifBlank { "bilinmiyor" }}"
        }
    }

    override suspend fun checkAndClaimChannelPoints(channel: LiveChannel): Int {
        if (!account.authenticated || !config.autoClaimChannelPoints) return 0
        return try {
            val ctx = gqlRequestObj(buildOp("ChannelPointsContext", JSONObject().put("channelLogin", channel.login)))
            val comm = ctx.optJSONObject("data")?.optJSONObject("community") ?: return 0
            val chNode = comm.optJSONObject("channel")
            val avail = chNode?.optJSONObject("self")?.optJSONObject("communityPoints")?.optJSONObject("availableClaim")
            val claimId = avail?.optString("id").orEmpty()
            val chId = comm.optString("id").ifBlank { chNode?.optString("id").orEmpty() }.ifBlank { channel.id }
            if (claimId.isBlank() || chId.isBlank()) return 0
            val res = gqlRequestObj(
                buildOp("ClaimCommunityPoints", JSONObject().put("input", JSONObject().put("claimID", claimId).put("channelID", chId)))
            )
            if (res.optJSONArray("errors") != null) return 0
            val err = res.optJSONObject("data")?.optJSONObject("claimCommunityPoints")?.opt("error")
            if (err != null && err != JSONObject.NULL) return 0
            log("INFO", "Bonus kanal puanı toplandı (${channel.displayName}).")
            1
        } catch (_: Exception) {
            0
        }
    }
}
