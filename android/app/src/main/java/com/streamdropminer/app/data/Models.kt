package com.streamdropminer.app.data

import java.util.Locale

data class BandwidthSummary(
    val totalBytes: Long = 0L,
    val savedBytes: Long = 0L,
    val savedPercent: Double = 0.0,
    val watchSeconds: Long = 0L,
    val requestsCount: Long = 0L,
    val headRequestsCount: Long = 0L,
)

data class WatchSessionInfo(
    val channelName: String,
    val gameName: String,
    val activeRewardName: String,
    val modeLabel: String,
    val heartbeatsSent: Int,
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
    val name: String,
    val requiredMinutes: Int,
    val currentMinutes: Int,
    val progressPercent: Double,
    val isClaimed: Boolean,
    val isReadyToClaim: Boolean,
)

data class CampaignInfo(
    val id: String,
    val platform: String,
    val name: String,
    val gameName: String,
    val status: String,
    val isFinished: Boolean,
    val isAccountLinked: Boolean,
    val rewards: List<RewardInfo>,
)

data class ServerSnapshot(
    val platforms: List<PlatformInfo>,
    val bandwidth: BandwidthSummary,
    val anyRunning: Boolean,
    val claimedTotal: Int,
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
