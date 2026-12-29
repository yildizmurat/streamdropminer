package com.streamdropminer.app.miner

import android.content.Context
import com.streamdropminer.app.data.ClaimedRecordInfo
import com.streamdropminer.app.data.LocalConfig
import com.streamdropminer.app.data.QueueItemInfo
import org.json.JSONArray
import org.json.JSONObject

class LocalStorage(context: Context) {
    private val prefs = context.applicationContext.getSharedPreferences("sdm_standalone", Context.MODE_PRIVATE)

    fun loadSession(platform: String): JSONObject {
        val raw = prefs.getString("session_$platform", null) ?: return JSONObject()
        return try {
            JSONObject(raw)
        } catch (_: Exception) {
            JSONObject()
        }
    }

    fun saveSession(platform: String, data: JSONObject?) {
        if (data == null || data.length() == 0) {
            prefs.edit().remove("session_$platform").apply()
        } else {
            prefs.edit().putString("session_$platform", data.toString()).apply()
        }
    }

    fun loadStats(): JSONObject? {
        val raw = prefs.getString("stats", null) ?: return null
        return try {
            JSONObject(raw)
        } catch (_: Exception) {
            null
        }
    }

    fun saveStats(obj: JSONObject) {
        prefs.edit().putString("stats", obj.toString()).apply()
    }

    fun loadConfig(): LocalConfig {
        val raw = prefs.getString("config", null) ?: return LocalConfig()
        return try {
            val o = JSONObject(raw)
            fun strList(key: String): List<String> {
                val arr = o.optJSONArray(key) ?: return emptyList()
                return (0 until arr.length()).map { arr.optString(it).trim() }.filter { it.isNotBlank() }
            }
            LocalConfig(
                priorityMode = o.optString("priority_mode", "ending_soonest"),
                priorityGames = strList("priority_games"),
                excludedGames = strList("excluded_games"),
                simultaneousMining = o.optBoolean("simultaneous_mining", true),
                autoClaim = o.optBoolean("auto_claim", true),
                autoClaimChannelPoints = o.optBoolean("auto_claim_channel_points", true),
                skipUnlinked = o.optBoolean("skip_unlinked", true),
                includeBadgesEmotes = o.optBoolean("include_badges_emotes", true),
                availableDropsCheck = o.optBoolean("available_drops_check", false),
                preemptHigherPriority = o.optBoolean("preempt_higher_priority", true),
                remindSubRewards = o.optBoolean("remind_sub_rewards", true),
                kickDropScope = o.optString("kick_drop_scope", "all"),
                referenceBitrateMbps = o.optDouble("reference_bitrate_mbps", 6.0),
                steamWatchIds = strList("steam_watch_ids"),
                soopWatchChannels = strList("soop_watch_channels"),
                youtubeWatchChannels = strList("youtube_watch_channels"),
                vkvideoWatchChannels = strList("vkvideo_watch_channels"),
                bilibiliWatchRooms = strList("bilibili_watch_rooms"),
                douyuWatchRooms = strList("douyu_watch_rooms"),
            )
        } catch (_: Exception) {
            LocalConfig()
        }
    }

    fun saveConfig(cfg: LocalConfig) {
        fun arr(list: List<String>): JSONArray = JSONArray().apply { list.forEach { put(it) } }
        val o = JSONObject()
            .put("priority_mode", cfg.priorityMode)
            .put("priority_games", arr(cfg.priorityGames))
            .put("excluded_games", arr(cfg.excludedGames))
            .put("simultaneous_mining", cfg.simultaneousMining)
            .put("auto_claim", cfg.autoClaim)
            .put("auto_claim_channel_points", cfg.autoClaimChannelPoints)
            .put("skip_unlinked", cfg.skipUnlinked)
            .put("include_badges_emotes", cfg.includeBadgesEmotes)
            .put("available_drops_check", cfg.availableDropsCheck)
            .put("preempt_higher_priority", cfg.preemptHigherPriority)
            .put("remind_sub_rewards", cfg.remindSubRewards)
            .put("kick_drop_scope", cfg.kickDropScope)
            .put("reference_bitrate_mbps", cfg.referenceBitrateMbps)
            .put("steam_watch_ids", arr(cfg.steamWatchIds))
            .put("soop_watch_channels", arr(cfg.soopWatchChannels))
            .put("youtube_watch_channels", arr(cfg.youtubeWatchChannels))
            .put("vkvideo_watch_channels", arr(cfg.vkvideoWatchChannels))
            .put("bilibili_watch_rooms", arr(cfg.bilibiliWatchRooms))
            .put("douyu_watch_rooms", arr(cfg.douyuWatchRooms))
        prefs.edit().putString("config", o.toString()).apply()
    }

    fun loadClaimedHistory(): MutableList<ClaimedRecordInfo> {
        val raw = prefs.getString("claimed_history", null) ?: return mutableListOf()
        return try {
            val arr = JSONArray(raw)
            (0 until arr.length()).mapNotNull { i ->
                val o = arr.optJSONObject(i) ?: return@mapNotNull null
                ClaimedRecordInfo(
                    platform = o.optString("platform"),
                    campaignName = o.optString("campaign_name"),
                    gameName = o.optString("game_name"),
                    rewardName = o.optString("reward_name"),
                    claimedAt = o.optString("claimed_at"),
                )
            }.toMutableList()
        } catch (_: Exception) {
            mutableListOf()
        }
    }

    fun saveClaimedHistory(list: List<ClaimedRecordInfo>) {
        val arr = JSONArray()
        list.takeLast(120).forEach { r ->
            arr.put(
                JSONObject()
                    .put("platform", r.platform)
                    .put("campaign_name", r.campaignName)
                    .put("game_name", r.gameName)
                    .put("reward_name", r.rewardName)
                    .put("claimed_at", r.claimedAt)
            )
        }
        prefs.edit().putString("claimed_history", arr.toString()).apply()
    }

    fun loadQueue(): MutableList<QueueItemInfo> {
        val raw = prefs.getString("queue", null) ?: return mutableListOf()
        return try {
            val arr = JSONArray(raw)
            (0 until arr.length()).mapNotNull { i ->
                val o = arr.optJSONObject(i) ?: return@mapNotNull null
                val st = o.optString("status", "queued")
                QueueItemInfo(
                    id = o.optString("id"),
                    platform = o.optString("platform"),
                    channel = o.optString("channel"),
                    url = o.optString("url"),
                    label = o.optString("label"),
                    targetMinutes = o.optInt("target_minutes", 0),
                    elapsedSeconds = o.optInt("elapsed_seconds", 0),
                    status = if (st == "live") "queued" else st,
                    campaignId = o.optString("campaign_id").ifBlank { null },
                    error = o.optString("error").ifBlank { null },
                )
            }.toMutableList()
        } catch (_: Exception) {
            mutableListOf()
        }
    }

    fun saveQueue(items: List<QueueItemInfo>) {
        val arr = JSONArray()
        items.forEach { q ->
            arr.put(
                JSONObject()
                    .put("id", q.id)
                    .put("platform", q.platform)
                    .put("channel", q.channel)
                    .put("url", q.url)
                    .put("label", q.label)
                    .put("target_minutes", q.targetMinutes)
                    .put("elapsed_seconds", q.elapsedSeconds)
                    .put("status", q.status)
                    .put("campaign_id", q.campaignId ?: "")
                    .put("error", q.error ?: "")
            )
        }
        prefs.edit().putString("queue", arr.toString()).apply()
    }

    fun loadSubState(): Pair<MutableSet<String>, MutableSet<String>> {
        val raw = prefs.getString("sub_state", null) ?: return mutableSetOf<String>() to mutableSetOf()
        return try {
            val o = JSONObject(raw)
            val seen = mutableSetOf<String>()
            val dis = mutableSetOf<String>()
            val sArr = o.optJSONArray("seen") ?: JSONArray()
            val dArr = o.optJSONArray("dismissed") ?: JSONArray()
            for (i in 0 until sArr.length()) seen.add(sArr.optString(i))
            for (i in 0 until dArr.length()) dis.add(dArr.optString(i))
            seen to dis
        } catch (_: Exception) {
            mutableSetOf<String>() to mutableSetOf()
        }
    }

    fun saveSubState(seen: Set<String>, dismissed: Set<String>) {
        val o = JSONObject()
            .put("seen", JSONArray(seen.toList().takeLast(500)))
            .put("dismissed", JSONArray(dismissed.toList().takeLast(500)))
        prefs.edit().putString("sub_state", o.toString()).apply()
    }
}
