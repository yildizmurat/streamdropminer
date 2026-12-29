package com.streamdropminer.app.data

import java.time.Duration
import java.time.Instant
import java.util.Locale

data class BandwidthSummary(
    val totalBytes: Long = 0L,
    val bytesSent: Long = 0L,
    val bytesReceived: Long = 0L,
    val savedBytes: Long = 0L,
    val savedPercent: Double = 0.0,
    val watchSeconds: Long = 0L,
    val requestsCount: Long = 0L,
    val headRequestsCount: Long = 0L,
    val wsMessagesCount: Long = 0L,
)

data class WatchSessionInfo(
    val channelName: String,
    val channelUrl: String = "",
    val gameName: String,
    val activeRewardName: String,
    val activeRewardProgress: Double = 0.0,
    val activeRewardCurrentMin: Int = 0,
    val activeRewardRequiredMin: Int = 0,
    val modeLabel: String,
    val heartbeatsSent: Int,
    val manualOverride: Boolean = false,
)

data class PlatformInfo(
    val key: String,
    val displayName: String,
    val accentHex: String,
    val enabled: Boolean,
    val running: Boolean,
    val state: String,
    val statusMessage: String,
    val authenticated: Boolean,
    val username: String?,
    val activeCampaignsCount: Int,
    val readyRewardsCount: Int,
    val channelPointsClaimed: Int = 0,
    val watchMode: String,
    val tier: String,
    val tagline: String,
    val loginUrl: String?,
    val cookieDomains: List<String>,
    val lastError: String?,
    val watchSession: WatchSessionInfo?,
)

data class RewardInfo(
    val id: String,
    val campaignId: String = "",
    val platform: String = "",
    val name: String,
    val requiredMinutes: Int,
    val currentMinutes: Int,
    val progressPercent: Double,
    val isClaimed: Boolean,
    val isReadyToClaim: Boolean,
    val claimId: String? = null,
    val isBadgeOrEmote: Boolean = false,
    val preconditionIds: List<String> = emptyList(),
) {
    val remainingMinutes: Int
        get() = if (isClaimed || requiredMinutes <= 0) 0 else (requiredMinutes - currentMinutes).coerceAtLeast(0)
}

data class CampaignInfo(
    val id: String,
    val platform: String,
    val name: String,
    val gameName: String,
    val gameId: String? = null,
    val gameSlug: String? = null,
    val imageUrl: String? = null,
    val status: String, // active | upcoming | expired
    val startsAt: String? = null,
    val endsAt: String? = null,
    val isFinished: Boolean,
    val isAccountLinked: Boolean,
    val accountLinkUrl: String? = null,
    val isGeneral: Boolean = true,
    val allowedChannelLogins: List<String> = emptyList(),
    val rewards: List<RewardInfo>,
    val extra: Map<String, String> = emptyMap(),
) {
    val hasOnlyBadgesOrEmotes: Boolean
        get() = rewards.isNotEmpty() && rewards.all { it.isBadgeOrEmote }

    val totalRemainingMinutes: Int
        get() = rewards.filter { !it.isClaimed && it.requiredMinutes > 0 }.maxOfOrNull { it.remainingMinutes } ?: 0

    fun nextEarnableReward(): RewardInfo? {
        val claimedIds = rewards.filter { it.isClaimed }.map { it.id }.toSet()
        return rewards
            .filter { r ->
                !r.isClaimed &&
                    r.requiredMinutes > 0 &&
                    r.preconditionIds.all { it in claimedIds }
            }
            .minWithOrNull(compareBy<RewardInfo>({ it.remainingMinutes }, { it.requiredMinutes }))
    }
}

data class SubRewardInfo(
    val id: String,
    val platform: String,
    val name: String,
    val gameName: String,
    val summary: String = "",
    val ruleLabel: String = "Abonelik / Hediye Abonelik",
    val requiredSubs: Int = 0,
    val rewardNames: List<String> = emptyList(),
    val status: String = "active",
    val endsAt: String? = null,
    val externalUrl: String? = null,
    val isSitewide: Boolean = false,
    val matchesUserGame: Boolean = false,
    val matchReason: String = "",
    val dismissed: Boolean = false,
)

data class QueueItemInfo(
    val id: String,
    val platform: String,
    val channel: String,
    val url: String = "",
    val label: String = "",
    val targetMinutes: Int = 0,
    val elapsedSeconds: Int = 0,
    val status: String = "queued", // queued | live | paused | retry | finished | stopped
    val campaignId: String? = null,
    val retryAfterMs: Long = 0L,
    val error: String? = null,
) {
    val elapsedMinutes: Int get() = elapsedSeconds / 60
    val progressPercent: Double
        get() = when {
            status == "finished" -> 100.0
            targetMinutes <= 0 -> 0.0
            else -> ((elapsedSeconds / (targetMinutes * 60.0)) * 100.0).coerceIn(0.0, 100.0)
        }
}

data class ClaimedRecordInfo(
    val platform: String,
    val campaignName: String,
    val gameName: String,
    val rewardName: String,
    val claimedAt: String,
)

data class LogEntryInfo(
    val id: Int,
    val timestamp: String,
    val level: String,
    val platform: String,
    val message: String,
)

data class LocalConfig(
    val priorityMode: String = "ending_soonest", // ending_soonest | lowest_availability | priority_only
    val priorityGames: List<String> = emptyList(),
    val excludedGames: List<String> = emptyList(),
    val simultaneousMining: Boolean = true,
    val autoClaim: Boolean = true,
    val autoClaimChannelPoints: Boolean = true,
    val skipUnlinked: Boolean = true,
    val includeBadgesEmotes: Boolean = true,
    val availableDropsCheck: Boolean = false,
    val preemptHigherPriority: Boolean = true,
    val remindSubRewards: Boolean = true,
    val kickDropScope: String = "all", // all | streamers_first | streamers_only | general_only
    val referenceBitrateMbps: Double = 6.0,
    val steamWatchIds: List<String> = emptyList(),
    val soopWatchChannels: List<String> = emptyList(),
    val youtubeWatchChannels: List<String> = emptyList(),
    val vkvideoWatchChannels: List<String> = emptyList(),
    val bilibiliWatchRooms: List<String> = emptyList(),
    val douyuWatchRooms: List<String> = emptyList(),
)

data class ServerSnapshot(
    val platforms: List<PlatformInfo>,
    val bandwidth: BandwidthSummary,
    val anyRunning: Boolean,
    val claimedTotal: Int,
    val subRewards: List<SubRewardInfo> = emptyList(),
    val subRewardsMatchedCount: Int = 0,
    val queue: List<QueueItemInfo> = emptyList(),
    val queueRunning: Boolean = false,
)

fun formatBytes(bytes: Long): String {
    val v = bytes.coerceAtLeast(0L).toDouble()
    return when {
        v < 1024.0 -> "${bytes.coerceAtLeast(0L)} B"
        v < 1024.0 * 1024.0 -> String.format(Locale.US, "%.1f KB", v / 1024.0)
        v < 1024.0 * 1024.0 * 1024.0 -> String.format(Locale.US, "%.2f MB", v / (1024.0 * 1024.0))
        else -> String.format(Locale.US, "%.2f GB", v / (1024.0 * 1024.0 * 1024.0))
    }
}

fun formatDuration(seconds: Long): String {
    val s = seconds.coerceAtLeast(0L)
    val h = s / 3600
    val m = (s % 3600) / 60
    return when {
        h > 0 -> "${h}sa ${m}dk"
        m > 0 -> "${m}dk"
        else -> "${s}sn"
    }
}

fun formatTimeLeft(iso: String?, status: String): String {
    if (status == "expired") return "Süresi doldu"
    if (iso.isNullOrBlank()) return ""
    val target = try {
        Instant.parse(iso)
    } catch (_: Exception) {
        return ""
    }
    val mins = Duration.between(Instant.now(), target).toMinutes()
    if (mins <= 0) return if (status == "upcoming") "Başlamak üzere" else "Süresi doldu"
    val days = mins / 1440
    val hrs = (mins % 1440) / 60
    val remM = mins % 60
    val prefix = if (status == "upcoming") "Başlamasına " else "Bitmesine "
    return when {
        days > 0 -> "${prefix}${days}g ${hrs}s"
        hrs > 0 -> "${prefix}${hrs}s ${remM}dk"
        else -> "${prefix}${remM}dk"
    }
}
