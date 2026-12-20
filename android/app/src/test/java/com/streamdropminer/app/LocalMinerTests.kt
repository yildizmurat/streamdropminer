package com.streamdropminer.app

import com.streamdropminer.app.data.CampaignInfo
import com.streamdropminer.app.data.LocalConfig
import com.streamdropminer.app.data.RewardInfo
import com.streamdropminer.app.data.normalizeServerUrl
import com.streamdropminer.app.miner.BandwidthCounter
import com.streamdropminer.app.miner.gamesMatch
import com.streamdropminer.app.miner.parseNetscapeOrJsonCookies
import com.streamdropminer.app.miner.parseQueueTarget
import com.streamdropminer.app.miner.providers.KickLocalProvider
import com.streamdropminer.app.miner.providers.TwitchLocalProvider
import com.streamdropminer.app.miner.selectCandidateCampaigns
import okhttp3.OkHttpClient
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.Instant

class LocalMinerTests {

    private fun makeCampaign(
        id: String,
        game: String,
        platform: String = "twitch",
        status: String = "active",
        endsAt: String? = "2026-12-30T00:00:00Z",
        linked: Boolean = true,
        isGeneral: Boolean = true,
        reqMin: Int = 60,
        curMin: Int = 0,
        badgeOnly: Boolean = false,
    ): CampaignInfo {
        val rw = RewardInfo(
            id = "r-$id",
            campaignId = id,
            platform = platform,
            name = if (badgeOnly) "Emote" else "Drop $id",
            requiredMinutes = reqMin,
            currentMinutes = curMin,
            progressPercent = if (reqMin > 0) curMin * 100.0 / reqMin else 0.0,
            isClaimed = false,
            isReadyToClaim = curMin >= reqMin,
            isBadgeOrEmote = badgeOnly,
        )
        return CampaignInfo(
            id = id,
            platform = platform,
            name = "Camp $id",
            gameName = game,
            status = status,
            endsAt = endsAt,
            isFinished = false,
            isAccountLinked = linked,
            isGeneral = isGeneral,
            rewards = listOf(rw),
        )
    }

    @Test
    fun testNormalizeServerUrl() {
        assertEquals("", normalizeServerUrl("   "))
        assertEquals("http://192.168.1.50:8765", normalizeServerUrl("192.168.1.50:8765/"))
        assertEquals("https://pi.local:8765", normalizeServerUrl("https://pi.local:8765///"))
    }

    @Test
    fun testParseNetscapeAndJsonCookies() {
        val netscape = """
            # Netscape HTTP Cookie File
            .kick.com	TRUE	/	TRUE	1893456000	session_token	abc123
            .kick.com	TRUE	/	TRUE	1893456000	XSRF-TOKEN	xyz999
        """.trimIndent()
        val m1 = parseNetscapeOrJsonCookies(netscape)
        assertEquals("abc123", m1["session_token"])
        assertEquals("xyz999", m1["XSRF-TOKEN"])

        val json = """[{"name":"NID_AUT","value":"aaa"},{"name":"NID_SES","value":"bbb"}]"""
        val m2 = parseNetscapeOrJsonCookies(json)
        assertEquals("aaa", m2["NID_AUT"])
        assertEquals("bbb", m2["NID_SES"])

        val hdr = "Cookie: auth-token=tok1; unique_id=dev2"
        val m3 = parseNetscapeOrJsonCookies(hdr)
        assertEquals("tok1", m3["auth-token"])
        assertEquals("dev2", m3["unique_id"])
    }

    @Test
    fun testParseQueueTarget() {
        val (p1, c1, _) = parseQueueTarget("https://kick.com/SomeStreamer", "twitch")
        assertEquals("kick", p1)
        assertEquals("somestreamer", c1)

        val (p2, c2, _) = parseQueueTarget("https://www.twitch.tv/Shroud", "kick")
        assertEquals("twitch", p2)
        assertEquals("shroud", c2)

        val (p3, c3, u3) = parseQueueTarget("@xqc", "kick")
        assertEquals("kick", p3)
        assertEquals("xqc", c3)
        assertEquals("https://kick.com/xqc", u3)
    }

    @Test
    fun testSelectCandidateCampaignsModes() {
        val now = Instant.parse("2026-12-20T00:00:00Z")
        val cSoon = makeCampaign("1", "Rust", endsAt = "2026-12-21T00:00:00Z", reqMin = 120)
        val cLate = makeCampaign("2", "Valorant", endsAt = "2026-12-28T00:00:00Z", reqMin = 60)
        val cUnlinked = makeCampaign("3", "Escape from Tarkov", linked = false)
        val cUpcoming = makeCampaign("4", "CS2", status = "upcoming")

        // ending_soonest + priorityGames
        val cfg1 = LocalConfig(priorityMode = "ending_soonest", priorityGames = listOf("Valorant"), skipUnlinked = true)
        val res1 = selectCandidateCampaigns(listOf(cSoon, cLate, cUnlinked, cUpcoming), cfg1, now)
        assertEquals(listOf("2", "1"), res1.map { it.id })

        // priority_only
        val cfg2 = LocalConfig(priorityMode = "priority_only", priorityGames = listOf("Valorant"), skipUnlinked = false)
        val res2 = selectCandidateCampaigns(listOf(cSoon, cLate, cUnlinked), cfg2, now)
        assertEquals(listOf("2"), res2.map { it.id })

        // kickDropScope streamers_first & streamers_only
        val kGen = makeCampaign("k1", "Rust", platform = "kick", isGeneral = true, endsAt = "2026-12-21T00:00:00Z")
        val kStr = makeCampaign("k2", "Rust", platform = "kick", isGeneral = false, endsAt = "2026-12-25T00:00:00Z")
        val cfg3 = LocalConfig(kickDropScope = "streamers_first")
        assertEquals(listOf("k2", "k1"), selectCandidateCampaigns(listOf(kGen, kStr), cfg3, now).map { it.id })
        val cfg4 = LocalConfig(kickDropScope = "streamers_only")
        assertEquals(listOf("k2"), selectCandidateCampaigns(listOf(kGen, kStr), cfg4, now).map { it.id })
    }

    @Test
    fun testTwitchParseCampaignIncludesUpcomingAndPreconditions() {
        val bw = BandwidthCounter()
        val prov = TwitchLocalProvider(
            httpClient = OkHttpClient(),
            bandwidth = bw,
            configGetter = { LocalConfig() },
            logFn = { _, _, _ -> },
            persistSessionFn = { _, _ -> },
            initialSession = JSONObject(),
        )
        val now = Instant.parse("2026-12-20T12:00:00Z")
        val rawUpcoming = JSONObject(
            """
            {
              "id": "camp-up",
              "name": "Winter Drops",
              "status": "UPCOMING",
              "startAt": "2026-12-25T00:00:00Z",
              "endAt": "2026-12-30T00:00:00Z",
              "accountLinkURL": "https://example.com/link",
              "game": {"id": "123", "displayName": "Rust", "slug": "rust"},
              "self": {"isAccountConnected": false},
              "timeBasedDrops": []
            }
            """.trimIndent()
        )
        val parsed = prov.parseCampaign(rawUpcoming, emptyMap(), now)
        assertNotNull(parsed)
        assertEquals("upcoming", parsed!!.status)
        assertFalse(parsed.isAccountLinked)
        assertEquals("https://example.com/link", parsed.accountLinkUrl)
    }

    @Test
    fun testKickSeparatesSubRuleFromWatchCampaign() {
        val bw = BandwidthCounter()
        val prov = KickLocalProvider(
            httpClient = OkHttpClient(),
            bandwidth = bw,
            configGetter = { LocalConfig() },
            logFn = { _, _, _ -> },
            persistSessionFn = { _, _ -> },
            initialSession = JSONObject(),
        )
        val now = Instant.parse("2026-12-20T12:00:00Z")
        val subRaw = JSONObject(
            """
            {
              "id": "sub-1",
              "name": "Gift 2 Subs Skin",
              "status": "active",
              "starts_at": "2026-12-19T00:00:00Z",
              "ends_at": "2026-12-28T00:00:00Z",
              "rule": {"id": 2, "name": "Subscribe or gift 2 subscriptions"},
              "category": {"id": 9, "name": "Rust", "slug": "rust"},
              "rewards": [{"id": "rw1", "name": "Gold AK", "required_units": 2}]
            }
            """.trimIndent()
        )
        assertNull(prov.parseCampaign(subRaw, now))
        val subInfo = prov.parseSubReward(subRaw, now)
        assertNotNull(subInfo)
        assertEquals("Rust", subInfo!!.gameName)
        assertEquals(2, subInfo.requiredSubs)
        assertTrue(gamesMatch(subInfo.gameName, "rust"))
    }

    @Test
    fun testBandwidthCounterSavings() {
        val bw = BandwidthCounter()
        bw.recordHttp("HEAD", 2000L, 500L)
        bw.recordWatchSeconds(60L)
        val snap = bw.snapshot(referenceBitrateMbps = 6.0)
        assertEquals(2500L, snap.totalBytes)
        assertTrue(snap.savedBytes > 40_000_000L)
        assertTrue(snap.savedPercent > 99.9)
    }
}
