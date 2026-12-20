package com.streamdropminer.app.miner

import android.content.Context
import com.streamdropminer.app.data.CampaignInfo
import com.streamdropminer.app.data.ClaimedRecordInfo
import com.streamdropminer.app.data.LocalConfig
import com.streamdropminer.app.data.LogEntryInfo
import com.streamdropminer.app.data.PlatformInfo
import com.streamdropminer.app.data.QueueItemInfo
import com.streamdropminer.app.data.RewardInfo
import com.streamdropminer.app.data.ServerSnapshot
import com.streamdropminer.app.data.SubRewardInfo
import com.streamdropminer.app.data.WatchSessionInfo
import com.streamdropminer.app.miner.providers.BilibiliLocalProvider
import com.streamdropminer.app.miner.providers.ChzzkLocalProvider
import com.streamdropminer.app.miner.providers.DouyuLocalProvider
import com.streamdropminer.app.miner.providers.KickLocalProvider
import com.streamdropminer.app.miner.providers.SoopLocalProvider
import com.streamdropminer.app.miner.providers.SteamLocalProvider
import com.streamdropminer.app.miner.providers.TwitchLocalProvider
import com.streamdropminer.app.miner.providers.VkVideoLocalProvider
import com.streamdropminer.app.miner.providers.YouTubeLocalProvider
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import okhttp3.OkHttpClient
import org.json.JSONObject
import java.net.URI
import java.time.Instant
import java.util.UUID
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger

private val GENERIC_GAMES = setOf("", "twitch", "kick", "chzzk", "soop", "steam", "youtube", "vkvideo", "bilibili", "douyu", "just chatting")

fun gamesMatch(a: String, b: String): Boolean {
    val na = a.trim().lowercase()
    val nb = b.trim().lowercase()
    if (na in GENERIC_GAMES || nb in GENERIC_GAMES) return false
    if (na.length < 3 || nb.length < 3) return na == nb
    return na == nb || na in nb || nb in na
}

fun selectCandidateCampaigns(campaigns: List<CampaignInfo>, cfg: LocalConfig, now: Instant = Instant.now()): List<CampaignInfo> {
    val prioMap = cfg.priorityGames.mapIndexedNotNull { idx, g -> g.trim().lowercase().takeIf { it.isNotBlank() }?.let { it to idx } }.toMap()
    val excluded = cfg.excludedGames.map { it.trim().lowercase() }.filter { it.isNotBlank() }.toSet()

    val eligible = campaigns.filter { c ->
        if (c.status != "active" || c.isFinished) return@filter false
        if (c.gameName.trim().lowercase() in excluded || c.name.trim().lowercase() in excluded) return@filter false
        if (cfg.skipUnlinked && !c.isAccountLinked) return@filter false
        if (!cfg.includeBadgesEmotes && c.hasOnlyBadgesOrEmotes) return@filter false
        if (c.nextEarnableReward() == null) return@filter false
        if (c.platform == "kick") {
            if (cfg.kickDropScope == "streamers_only" && c.isGeneral) return@filter false
            if (cfg.kickDropScope == "general_only" && !c.isGeneral) return@filter false
        }
        val inPrio = c.gameName.trim().lowercase() in prioMap
        if (cfg.priorityMode == "priority_only" && !inPrio) return@filter false
        true
    }

    return eligible.sortedWith(
        compareBy<CampaignInfo>(
            { if (it.gameName.trim().lowercase() in prioMap) 0 else 1 },
            { prioMap[it.gameName.trim().lowercase()] ?: 10_000 },
            {
                if (it.platform == "kick" && cfg.kickDropScope == "streamers_first") {
                    if (!it.isGeneral) 0 else 1
                } else 0
            },
            {
                if (cfg.priorityMode == "lowest_availability") {
                    val end = parseIsoInstant(it.endsAt)
                    val rem = it.totalRemainingMinutes.coerceAtLeast(1).toDouble()
                    if (end != null) {
                        val availMin = ((end.epochSecond - now.epochSecond).coerceAtLeast(0L)) / 60.0
                        availMin / rem
                    } else Double.POSITIVE_INFINITY
                } else 0.0
            },
            { parseIsoInstant(it.endsAt)?.epochSecond ?: Long.MAX_VALUE },
            { it.name.lowercase() },
        )
    )
}

fun parseQueueTarget(raw: String, defaultPlatform: String = "kick"): Triple<String, String, String> {
    val text = raw.trim()
    require(text.isNotBlank()) { "Kanal adı veya URL boş olamaz." }
    if ("://" in text) {
        val uri = try { URI(text) } catch (_: Exception) { null }
        val host = uri?.host?.lowercase().orEmpty()
        val parts = uri?.path?.split("/")?.filter { it.isNotBlank() }.orEmpty()
        if ("twitch.tv" in host && parts.isNotEmpty()) {
            val ch = parts[0].lowercase()
            return Triple("twitch", ch, "https://www.twitch.tv/$ch")
        }
        if ("kick.com" in host && parts.isNotEmpty()) {
            val ch = parts[0].lowercase()
            return Triple("kick", ch, "https://kick.com/$ch")
        }
        if ("chzzk.naver.com" in host && parts.isNotEmpty()) {
            val ch = if (parts[0] == "live" && parts.size > 1) parts[1] else parts[0]
            return Triple("chzzk", ch, "https://chzzk.naver.com/live/$ch")
        }
        if ("sooplive.com" in host && parts.isNotEmpty()) {
            return Triple("soop", parts[0], "https://play.sooplive.com/${parts[0]}")
        }
        if ("vkvideo.ru" in host && parts.isNotEmpty()) {
            return Triple("vkvideo", parts[0], "https://live.vkvideo.ru/${parts[0]}")
        }
        if ("bilibili.com" in host && parts.isNotEmpty()) {
            val ch = parts.lastOrNull { it.all(Char::isDigit) } ?: parts[0]
            return Triple("bilibili", ch, "https://live.bilibili.com/$ch")
        }
        if ("douyu.com" in host && parts.isNotEmpty()) {
            val ch = parts.lastOrNull { it.all(Char::isDigit) } ?: parts[0]
            return Triple("douyu", ch, "https://www.douyu.com/$ch")
        }
        if ("steamcommunity.com" in host && parts.isNotEmpty()) {
            val ch = parts.last()
            return Triple("steam", ch, "https://steamcommunity.com/broadcast/watch/$ch")
        }
        if ("youtube.com" in host || "youtu.be" in host) {
            return Triple("youtube", text, text)
        }
    }
    val plat = defaultPlatform.trim().lowercase()
    val clean = text.trimStart('@')
    val url = when (plat) {
        "twitch" -> "https://www.twitch.tv/${clean.lowercase()}"
        "kick" -> "https://kick.com/${clean.lowercase()}"
        "chzzk" -> "https://chzzk.naver.com/live/$clean"
        "soop" -> "https://play.sooplive.com/$clean"
        "vkvideo" -> "https://live.vkvideo.ru/$clean"
        "bilibili" -> "https://live.bilibili.com/$clean"
        "douyu" -> "https://www.douyu.com/$clean"
        "steam" -> "https://steamcommunity.com/broadcast/watch/$clean"
        else -> "https://www.youtube.com/@$clean/live"
    }
    val ch = if (plat == "twitch" || plat == "kick") clean.lowercase() else clean
    return Triple(plat, ch, url)
}

data class LocalEngineUiState(
    val snapshot: ServerSnapshot = ServerSnapshot(emptyList(), com.streamdropminer.app.data.BandwidthSummary(), false, 0),
    val campaigns: List<CampaignInfo> = emptyList(),
    val logs: List<LogEntryInfo> = emptyList(),
    val claimedHistory: List<ClaimedRecordInfo> = emptyList(),
    val config: LocalConfig = LocalConfig(),
)

private class PlatformRuntime(val provider: LocalPlatformProvider) {
    @Volatile var running: Boolean = false
    @Volatile var state: String = "idle"
    @Volatile var statusMessage: String = "Hazır"
    @Volatile var lastError: String? = null
    @Volatile var campaigns: MutableList<CampaignInfo> = mutableListOf()
    @Volatile var subRewards: List<SubRewardInfo> = emptyList()
    @Volatile var watchSession: WatchSessionInfo? = null
    @Volatile var activeCampaignId: String? = null
    @Volatile var activeRewardId: String? = null
    @Volatile var activeQueueItemId: String? = null
    @Volatile var manualCampaignId: String? = null
    @Volatile var manualChannelLogin: String? = null
    @Volatile var queueActive: Boolean = false
    @Volatile var channelPointsClaimed: Int = 0
    @Volatile var lastRefreshMs: Long = 0L
    @Volatile var lastProgressMs: Long = 0L
    @Volatile var lastProgressKey: String? = null
    @Volatile var lastProgressVal: Int = -1
    @Volatile var lastProgressChangedMs: Long = 0L
    @Volatile var consecutiveFailures: Int = 0
    val skippedChannels = ConcurrentHashMap<String, Long>()
    val claimCooldowns = ConcurrentHashMap<String, Long>()
    @Volatile var job: Job? = null
}

class LocalMinerEngine private constructor(context: Context) {
    private val appContext = context.applicationContext
    private val storage = LocalStorage(appContext)
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    val bandwidth = BandwidthCounter(storage.loadStats())
    private val httpClient: OkHttpClient = OkHttpClient.Builder()
        .connectTimeout(12, TimeUnit.SECONDS)
        .readTimeout(20, TimeUnit.SECONDS)
        .followRedirects(true)
        .addInterceptor(bandwidth.interceptor())
        .build()

    @Volatile var config: LocalConfig = storage.loadConfig()
    private val claimedHistory = storage.loadClaimedHistory()
    private val queue = storage.loadQueue()
    @Volatile var queueRunning = false
    private val subStatePair = storage.loadSubState()
    private val seenSubRewards = subStatePair.first
    private val dismissedSubRewards = subStatePair.second
    private val logSeq = AtomicInteger(0)
    private val logs = ArrayDeque<LogEntryInfo>(250)
    private val runtimes = linkedMapOf<String, PlatformRuntime>()
    @Volatile private var initialized = false

    @Volatile var onNotify: ((title: String, body: String, id: Int) -> Unit)? = null

    private val _uiState = MutableStateFlow(LocalEngineUiState())
    val uiState: StateFlow<LocalEngineUiState> = _uiState.asStateFlow()

    init {
        val logFn: (String, String, String) -> Unit = { lvl, plat, msg -> addLog(lvl, plat, msg) }
        val saveSess: (String, JSONObject?) -> Unit = { plat, data -> storage.saveSession(plat, data) }
        val cfgGet: () -> LocalConfig = { config }
        val providers: List<LocalPlatformProvider> = listOf(
            TwitchLocalProvider(httpClient, bandwidth, cfgGet, logFn, saveSess, storage.loadSession("twitch")),
            KickLocalProvider(httpClient, bandwidth, cfgGet, logFn, saveSess, storage.loadSession("kick")),
            ChzzkLocalProvider(httpClient, bandwidth, cfgGet, logFn, saveSess, storage.loadSession("chzzk")),
            SoopLocalProvider(httpClient, bandwidth, cfgGet, logFn, saveSess, storage.loadSession("soop")),
            VkVideoLocalProvider(httpClient, bandwidth, cfgGet, logFn, saveSess, storage.loadSession("vkvideo")),
            BilibiliLocalProvider(httpClient, bandwidth, cfgGet, logFn, saveSess, storage.loadSession("bilibili")),
            DouyuLocalProvider(httpClient, bandwidth, cfgGet, logFn, saveSess, storage.loadSession("douyu")),
            SteamLocalProvider(httpClient, bandwidth, cfgGet, logFn, saveSess, storage.loadSession("steam")),
            YouTubeLocalProvider(httpClient, bandwidth, cfgGet, logFn, saveSess, storage.loadSession("youtube")),
        )
        for (p in providers) {
            runtimes[p.name] = PlatformRuntime(p)
        }
        emitState()
    }

    fun ensureInitialized() {
        if (initialized) return
        initialized = true
        scope.launch {
            addLog("INFO", "system", "Yerel mobil madenci başlatılıyor (9 platform)...")
            runtimes.values.forEach { rt ->
                launch {
                    val p = rt.provider
                    if (p.hasSavedCredentials()) {
                        rt.state = "authenticating"
                        rt.statusMessage = "Oturum doğrulanıyor..."
                        emitState()
                        try {
                            val acc = p.validateSession()
                            if (acc.authenticated) {
                                rt.statusMessage = "Bağlı (${acc.username})"
                                rt.state = "idle"
                            } else {
                                rt.state = "auth_required"
                                rt.statusMessage = acc.error ?: "Tekrar giriş gerekiyor"
                            }
                        } catch (e: Exception) {
                            rt.lastError = e.message
                            rt.state = if (e is ChallengeRequiredException) "auth_required" else "idle"
                            rt.statusMessage = "Oturum doğrulanamadı"
                        }
                    } else {
                        rt.statusMessage = "Hesap bağlı değil"
                    }
                    if (p.account.authenticated || p.supportsPublicCampaigns) {
                        try { refreshCampaigns(p.name, quiet = true) } catch (_: Exception) {}
                    }
                    emitState()
                }
            }
        }
    }

    @Synchronized
    fun addLog(level: String, platform: String, message: String) {
        if (logs.size >= 250) logs.removeFirst()
        logs.addLast(LogEntryInfo(logSeq.incrementAndGet(), Instant.now().toString(), level, platform, message))
        emitState()
    }

    fun clearLogs() {
        synchronized(this) { logs.clear() }
        emitState()
    }

    private fun evaluateSubRewards(includeDismissed: Boolean = false): List<SubRewardInfo> {
        val prio = config.priorityGames
        val watching = runtimes.values.mapNotNull { it.watchSession?.gameName }
        val activeDrop = runtimes.values.flatMap { it.campaigns }.filter { it.status == "active" && !it.isFinished }.map { it.gameName }
        val claimed = synchronized(this) { claimedHistory.takeLast(40).map { it.gameName } }
        val seen = linkedSetOf<String>()
        val out = mutableListOf<SubRewardInfo>()
        for (rt in runtimes.values) {
            for (s in rt.subRewards) {
                if (!seen.add(s.id)) continue
                val dis = s.id in dismissedSubRewards
                if (dis && !includeDismissed) continue
                val (matched, reason) = when {
                    prio.any { gamesMatch(s.gameName, it) } -> true to "Öncelikli oyununuz"
                    watching.any { gamesMatch(s.gameName, it) } -> true to "Şu an izlediğiniz oyun"
                    activeDrop.any { gamesMatch(s.gameName, it) } -> true to "Aktif drop kampanyası olan oyun"
                    claimed.any { gamesMatch(s.gameName, it) } -> true to "Ödül aldığınız oyun"
                    s.isSitewide -> true to "Site geneli kampanya"
                    else -> false to ""
                }
                out.add(s.copy(matchesUserGame = matched, matchReason = reason, dismissed = dis))
            }
        }
        return out.sortedWith(compareBy({ if (it.matchesUserGame) 0 else 1 }, { it.endsAt ?: "9999" }, { it.name.lowercase() }))
    }

    private fun notifyNewSubRewards() {
        if (!config.remindSubRewards) return
        val items = evaluateSubRewards(includeDismissed = false)
        var dirty = false
        for (item in items) {
            if (!item.matchesUserGame) continue
            if (item.id in seenSubRewards) continue
            seenSubRewards.add(item.id)
            dirty = true
            addLog("INFO", item.platform, "ABONELİK ÖDÜLÜ HATIRLATMASI: ${item.gameName} — ${item.name} (${item.ruleLabel})")
            onNotify?.invoke("Abonelik Ödülü — ${item.gameName}", "${item.name} (${item.ruleLabel})", 1003)
        }
        if (dirty) storage.saveSubState(seenSubRewards, dismissedSubRewards)
    }

    fun dismissSubReward(id: String) {
        dismissedSubRewards.add(id)
        seenSubRewards.add(id)
        storage.saveSubState(seenSubRewards, dismissedSubRewards)
        emitState()
    }

    fun resetSubRewards() {
        dismissedSubRewards.clear()
        seenSubRewards.clear()
        storage.saveSubState(seenSubRewards, dismissedSubRewards)
        emitState()
    }

    fun updateConfig(newCfg: LocalConfig) {
        config = newCfg
        storage.saveConfig(newCfg)
        emitState()
    }

    fun resetBandwidth() {
        bandwidth.reset()
        storage.saveStats(bandwidth.exportJson())
        emitState()
    }

    private fun emitState() {
        val platInfos = runtimes.values.map { rt ->
            val p = rt.provider
            val camps = rt.campaigns.toList()
            val activeCnt = camps.count { it.status == "active" && !it.isFinished }
            val readyCnt = camps.sumOf { c -> c.rewards.count { it.isReadyToClaim && !it.isClaimed } }
            PlatformInfo(
                key = p.name,
                displayName = p.displayName,
                accentHex = p.accentHex,
                enabled = true,
                running = rt.running,
                state = rt.state,
                statusMessage = rt.statusMessage,
                authenticated = p.account.authenticated,
                username = p.account.username,
                activeCampaignsCount = activeCnt,
                readyRewardsCount = readyCnt,
                channelPointsClaimed = rt.channelPointsClaimed,
                watchMode = p.watchModeLabel(),
                tier = p.tier,
                tagline = p.tagline,
                loginUrl = p.loginUrl,
                cookieDomains = p.cookieDomains,
                lastError = rt.lastError,
                watchSession = rt.watchSession,
            )
        }
        val allCamps = runtimes.values.flatMap { it.campaigns.toList() }.sortedWith(
            compareBy(
                {
                    when {
                        it.status == "active" && !it.isFinished && it.isAccountLinked -> 0
                        it.status == "active" && !it.isFinished -> 1
                        it.status == "upcoming" -> 2
                        it.status == "active" && it.isFinished -> 3
                        else -> 4
                    }
                },
                { (if (it.status == "upcoming") it.startsAt else it.endsAt) ?: "9999" },
            )
        )
        val subs = evaluateSubRewards(includeDismissed = false)
        val snap = ServerSnapshot(
            platforms = platInfos,
            bandwidth = bandwidth.snapshot(config.referenceBitrateMbps),
            anyRunning = runtimes.values.any { it.running },
            claimedTotal = synchronized(this) { claimedHistory.size },
            subRewards = subs,
            subRewardsMatchedCount = subs.count { it.matchesUserGame },
            queue = synchronized(this) { queue.toList() },
            queueRunning = queueRunning,
        )
        val logCopy = synchronized(this) { logs.toList() }
        val histCopy = synchronized(this) { claimedHistory.toList().reversed() }
        _uiState.value = LocalEngineUiState(snap, allCamps, logCopy, histCopy, config)
    }

    suspend fun loginPlatform(platform: String, payload: JSONObject): AccountState {
        val rt = runtimes[platform] ?: throw ProviderException("Desteklenmeyen platform: $platform")
        rt.state = "authenticating"
        rt.lastError = null
        rt.statusMessage = "Giriş doğrulanıyor..."
        emitState()
        return try {
            val acc = rt.provider.loginWithCredentials(payload)
            rt.state = "idle"
            rt.statusMessage = "Bağlı (${acc.username})"
            emitState()
            try { refreshCampaigns(platform, quiet = true) } catch (_: Exception) {}
            acc
        } catch (e: Exception) {
            rt.state = "auth_required"
            rt.lastError = e.message
            rt.statusMessage = "Giriş başarısız"
            emitState()
            throw e
        }
    }

    suspend fun logoutPlatform(platform: String) {
        stopPlatform(platform)
        val rt = runtimes[platform] ?: return
        rt.provider.logout()
        rt.state = "idle"
        rt.lastError = null
        rt.statusMessage = "Hesap bağlı değil"
        rt.manualCampaignId = null
        rt.manualChannelLogin = null
        if (!rt.provider.supportsPublicCampaigns) rt.campaigns.clear()
        emitState()
    }

    suspend fun refreshCampaigns(platform: String, quiet: Boolean = false) {
        val rt = runtimes[platform] ?: return
        val prevState = rt.state
        if (rt.watchSession == null) {
            rt.state = "fetching"
            rt.statusMessage = "Kampanyalar taranıyor..."
            emitState()
        }
        try {
            val fetched = rt.provider.fetchCampaigns().toMutableList()
            rt.campaigns = fetched
            rt.subRewards = rt.provider.lastSubRewards
            rt.lastRefreshMs = System.currentTimeMillis()
            rt.lastError = null
            if (!quiet) addLog("INFO", platform, "${fetched.size} kampanya yüklendi.")
            if (config.autoClaim && rt.provider.account.authenticated) {
                processAutoClaims(rt)
            }
            notifyNewSubRewards()
            if (rt.watchSession == null) {
                rt.state = if (prevState == "fetching") "idle" else prevState
                if (!rt.running) {
                    rt.statusMessage = if (rt.provider.account.authenticated) "Bağlı (${rt.provider.account.username})" else "Hesap bağlı değil"
                }
            }
            emitState()
        } catch (e: AuthRequiredException) {
            rt.state = "auth_required"
            rt.lastError = e.message
            rt.statusMessage = "Giriş gerekiyor"
            addLog("WARNING", platform, e.message ?: "Oturum hatası")
            emitState()
            throw e
        } catch (e: ChallengeRequiredException) {
            rt.state = "auth_required"
            rt.lastError = e.message
            rt.statusMessage = "Doğrulama gerekiyor"
            addLog("WARNING", platform, e.message ?: "Doğrulama gerekli")
            emitState()
            throw e
        } catch (e: Exception) {
            rt.lastError = e.message
            if (rt.watchSession == null) {
                rt.state = if (rt.running) "error" else "idle"
                rt.statusMessage = "Kampanya tarama hatası"
            }
            addLog("ERROR", platform, "Kampanya hatası: ${e.message}")
            emitState()
            throw e
        }
    }

    suspend fun refreshAll() {
        for (rt in runtimes.values) {
            if (rt.provider.account.authenticated || rt.provider.supportsPublicCampaigns) {
                try { refreshCampaigns(rt.provider.name, quiet = true) } catch (_: Exception) {}
            }
        }
    }

    private suspend fun processAutoClaims(rt: PlatformRuntime) {
        val nowMs = System.currentTimeMillis()
        for (camp in rt.campaigns.toList()) {
            for (rw in camp.rewards) {
                if (!rw.isReadyToClaim || rw.isClaimed) continue
                if ((rt.claimCooldowns[rw.id] ?: 0L) > nowMs) continue
                val (ok, msg) = claimSingle(rt, camp.id, rw.id)
                if (!ok) {
                    rt.claimCooldowns[rw.id] = nowMs + 300_000L
                    addLog("WARNING", rt.provider.name, "Otomatik alım başarısız (${rw.name}): $msg")
                }
            }
        }
    }

    suspend fun claimReward(platform: String, campaignId: String, rewardId: String): Pair<Boolean, String> {
        val rt = runtimes[platform] ?: return false to "Platform bulunamadı."
        return claimSingle(rt, campaignId, rewardId)
    }

    private suspend fun claimSingle(rt: PlatformRuntime, campaignId: String, rewardId: String): Pair<Boolean, String> {
        val idx = rt.campaigns.indexOfFirst { it.id == campaignId }
        if (idx < 0) return false to "Kampanya bulunamadı."
        val camp = rt.campaigns[idx]
        val rw = camp.rewards.firstOrNull { it.id == rewardId } ?: return false to "Ödül bulunamadı."
        val (ok, msg) = rt.provider.claimReward(camp, rw)
        if (ok) {
            val newRewards = camp.rewards.map { r ->
                if (r.id == rewardId) r.copy(isClaimed = true, isReadyToClaim = false, currentMinutes = maxOf(r.currentMinutes, r.requiredMinutes), progressPercent = 100.0) else r
            }
            val finished = newRewards.all { it.isClaimed || it.requiredMinutes <= 0 }
            rt.campaigns[idx] = camp.copy(rewards = newRewards, isFinished = finished)
            val rec = ClaimedRecordInfo(rt.provider.name, camp.name, camp.gameName, rw.name, Instant.now().toString())
            synchronized(this) {
                claimedHistory.add(rec)
                storage.saveClaimedHistory(claimedHistory)
            }
            addLog("INFO", rt.provider.name, "ÖDÜL ALINDI: ${rw.name} (${camp.gameName})")
            onNotify?.invoke("Drop Kazanıldı — ${rt.provider.displayName}", "${camp.gameName}: ${rw.name}", 1001)
            emitState()
        }
        return ok to msg
    }

    fun startPlatform(platform: String) {
        val rt = runtimes[platform] ?: throw ProviderException("Platform bulunamadı.")
        if (rt.running) return
        if (!rt.provider.account.authenticated) {
            throw AuthRequiredException("${rt.provider.displayName} başlatmak için önce Hesaplar'dan giriş yapın.")
        }
        if (!config.simultaneousMining) {
            runtimes.keys.filter { it != platform }.forEach { stopPlatform(it) }
        }
        rt.running = true
        rt.lastError = null
        rt.statusMessage = "Başlatılıyor..."
        rt.consecutiveFailures = 0
        rt.job = scope.launch { workerLoop(rt) }
        LocalMinerService.ensureRunning(appContext)
        addLog("INFO", platform, "Madencilik başlatıldı (${rt.provider.watchModeLabel()}).")
        emitState()
    }

    fun stopPlatform(platform: String) {
        val rt = runtimes[platform] ?: return
        rt.running = false
        rt.queueActive = false
        rt.job?.cancel()
        rt.job = null
        scope.launch {
            try { rt.provider.stopWatch() } catch (_: Exception) {}
        }
        rt.watchSession = null
        rt.activeCampaignId = null
        rt.activeRewardId = null
        rt.activeQueueItemId = null
        if (rt.state != "auth_required") {
            rt.state = "idle"
            rt.statusMessage = if (rt.provider.account.authenticated) "Durduruldu (${rt.provider.account.username})" else "Hesap bağlı değil"
        }
        synchronized(this) {
            queue.replaceAll { if (it.platform == platform && it.status == "live") it.copy(status = "queued") else it }
            storage.saveQueue(queue)
        }
        storage.saveStats(bandwidth.exportJson())
        if (runtimes.values.none { it.running }) {
            queueRunning = false
            LocalMinerService.stopIfRunning(appContext)
        }
        emitState()
    }

    fun startAll(): Int {
        var count = 0
        for (rt in runtimes.values) {
            if (!rt.provider.account.authenticated) continue
            if (count > 0 && !config.simultaneousMining) break
            try {
                startPlatform(rt.provider.name)
                count++
            } catch (_: Exception) {}
        }
        return count
    }

    fun stopAll() {
        runtimes.keys.forEach { stopPlatform(it) }
        LocalMinerService.stopIfRunning(appContext)
    }

    fun pinCampaign(platform: String, campaignId: String) {
        val rt = runtimes[platform] ?: return
        rt.manualCampaignId = campaignId
        rt.manualChannelLogin = null
        rt.skippedChannels.clear()
        rt.consecutiveFailures = 99
        if (!rt.running && rt.provider.account.authenticated) {
            startPlatform(platform)
        }
        emitState()
    }

    fun clearManual(platform: String) {
        val rt = runtimes[platform] ?: return
        rt.manualCampaignId = null
        rt.manualChannelLogin = null
        rt.queueActive = false
        rt.consecutiveFailures = 99
        emitState()
    }

    // --- Kuyruk ---
    fun addQueueItem(target: String, defaultPlatform: String, targetMinutes: Int): QueueItemInfo {
        val (plat, ch, url) = parseQueueTarget(target, defaultPlatform)
        require(plat in runtimes) { "Desteklenmeyen platform: $plat" }
        val mins = targetMinutes.coerceIn(0, 10080)
        val item = QueueItemInfo(
            id = UUID.randomUUID().toString().take(8),
            platform = plat,
            channel = ch,
            url = url,
            label = ch,
            targetMinutes = mins,
        )
        synchronized(this) {
            queue.removeAll { it.platform == plat && it.channel.equals(ch, ignoreCase = true) }
            queue.add(item)
            storage.saveQueue(queue)
        }
        addLog("INFO", plat, "Kuyruğa eklendi: $ch (${if (mins > 0) "$mins dk" else "∞"}).")
        emitState()
        return item
    }

    fun queueAction(itemId: String, action: String) {
        synchronized(this) {
            val idx = queue.indexOfFirst { it.id == itemId }
            if (idx < 0) return
            val q = queue[idx]
            queue[idx] = when (action) {
                "pause" -> q.copy(status = "paused")
                "resume" -> q.copy(status = "queued", retryAfterMs = 0L, error = null)
                "reset" -> q.copy(status = "queued", elapsedSeconds = 0, retryAfterMs = 0L, error = null)
                "delete" -> { queue.removeAt(idx); storage.saveQueue(queue); emitState(); return }
                else -> q
            }
            storage.saveQueue(queue)
        }
        runtimes.values.forEach { rt ->
            if (rt.activeQueueItemId == itemId) rt.consecutiveFailures = 99
        }
        emitState()
    }

    fun startQueue(): Int {
        queueRunning = true
        val plats = synchronized(this) {
            queue.filter { it.status == "queued" || it.status == "retry" }.map { it.platform }.distinct()
        }
        var started = 0
        for (p in plats) {
            val rt = runtimes[p] ?: continue
            if (!rt.provider.account.authenticated) continue
            rt.queueActive = true
            if (!rt.running) {
                try { startPlatform(p); started++ } catch (_: Exception) {}
            } else {
                rt.consecutiveFailures = 99
                started++
            }
        }
        if (started == 0) queueRunning = false
        emitState()
        return started
    }

    fun stopQueue() {
        queueRunning = false
        runtimes.values.forEach { rt ->
            rt.queueActive = false
            if (rt.activeQueueItemId != null) rt.consecutiveFailures = 99
        }
        synchronized(this) {
            queue.replaceAll { if (it.status == "live") it.copy(status = "queued") else it }
            storage.saveQueue(queue)
        }
        emitState()
    }

    private suspend fun pickAndStartWatch(rt: PlatformRuntime): Boolean {
        val prov = rt.provider
        val nowMs = System.currentTimeMillis()
        rt.skippedChannels.entries.removeIf { it.value <= nowMs }

        // 0) Kuyruk
        if (queueRunning && rt.queueActive && rt.manualCampaignId == null) {
            while (true) {
                val qItem = synchronized(this) {
                    queue.firstOrNull { it.platform == prov.name && (it.status == "queued" || (it.status == "retry" && it.retryAfterMs <= nowMs)) }
                } ?: break
                val ch = try { prov.resolveChannel(qItem.channel) } catch (_: Exception) { null }
                if (ch == null || !ch.isLive) {
                    synchronized(this) {
                        val idx = queue.indexOfFirst { it.id == qItem.id }
                        if (idx >= 0) queue[idx] = queue[idx].copy(status = "retry", retryAfterMs = nowMs + 180_000L, error = "Çevrimdışı")
                        storage.saveQueue(queue)
                    }
                    continue
                }
                if (prov.startWatch(ch, null)) {
                    val actual = prov.currentChannel ?: ch
                    synchronized(this) {
                        val idx = queue.indexOfFirst { it.id == qItem.id }
                        if (idx >= 0) queue[idx] = queue[idx].copy(status = "live", error = null)
                        storage.saveQueue(queue)
                    }
                    rt.activeQueueItemId = qItem.id
                    rt.activeCampaignId = null
                    rt.activeRewardId = null
                    rt.watchSession = WatchSessionInfo(actual.displayName, actual.url, actual.gameName.ifBlank { "Canlı" }, "Kuyruk (${qItem.elapsedMinutes}/${if (qItem.targetMinutes > 0) "${qItem.targetMinutes}dk" else "∞"})", qItem.progressPercent, qItem.elapsedMinutes, qItem.targetMinutes, prov.watchModeLabel(), 0, true)
                    rt.state = "watching"
                    rt.statusMessage = "Kuyruk: ${actual.displayName}"
                    emitState()
                    return true
                }
            }
            rt.queueActive = false
        }

        // 1) Kampanya seçimi
        val cands = selectCandidateCampaigns(rt.campaigns, config).toMutableList()
        rt.manualCampaignId?.let { mid ->
            val pinned = rt.campaigns.firstOrNull { it.id == mid && !it.isFinished }
            if (pinned != null) {
                cands.removeAll { it.id == mid }
                cands.add(0, pinned)
            } else {
                rt.manualCampaignId = null
            }
        }
        if (cands.isEmpty()) {
            rt.state = "waiting"
            rt.statusMessage = "Uygun aktif kampanya yok — bekleniyor"
            emitState()
            return false
        }
        for (camp in cands) {
            if (!rt.running) return false
            val channels = try {
                prov.findLiveChannels(camp)
            } catch (e: AuthRequiredException) {
                throw e
            } catch (e: ChallengeRequiredException) {
                throw e
            } catch (e: Exception) {
                addLog("WARNING", prov.name, "${camp.gameName} kanal arama hatası: ${e.message}")
                continue
            }
            val filtered = channels.filter { !rt.skippedChannels.containsKey(it.login) }.ifEmpty { channels }
            for (ch in filtered.take(5)) {
                if (!rt.running) return false
                val ok = try {
                    prov.startWatch(ch, camp)
                } catch (e: AuthRequiredException) {
                    throw e
                } catch (e: ChallengeRequiredException) {
                    throw e
                } catch (_: Exception) {
                    rt.skippedChannels[ch.login] = System.currentTimeMillis() + 300_000L
                    false
                }
                if (ok) {
                    val actual = prov.currentChannel ?: ch
                    val rw = camp.nextEarnableReward()
                    rt.activeCampaignId = camp.id
                    rt.activeRewardId = rw?.id
                    rt.activeQueueItemId = null
                    rt.lastProgressKey = rw?.id
                    rt.lastProgressVal = rw?.currentMinutes ?: -1
                    rt.lastProgressChangedMs = System.currentTimeMillis()
                    rt.watchSession = WatchSessionInfo(
                        channelName = actual.displayName,
                        channelUrl = actual.url,
                        gameName = camp.gameName,
                        activeRewardName = rw?.name ?: camp.name,
                        activeRewardProgress = rw?.progressPercent ?: 0.0,
                        activeRewardCurrentMin = rw?.currentMinutes ?: 0,
                        activeRewardRequiredMin = rw?.requiredMinutes ?: 0,
                        modeLabel = prov.watchModeLabel(),
                        heartbeatsSent = 0,
                        manualOverride = rt.manualCampaignId == camp.id,
                    )
                    rt.state = "watching"
                    rt.statusMessage = "İzleniyor: ${actual.displayName} (${camp.gameName})"
                    addLog("INFO", prov.name, "İzleme başladı: ${actual.displayName} — ${camp.gameName} [${prov.watchModeLabel()}]")
                    emitState()
                    return true
                }
                rt.skippedChannels[ch.login] = System.currentTimeMillis() + 300_000L
            }
        }
        rt.state = "waiting"
        rt.statusMessage = "Canlı yayıncı bulunamadı — bekleniyor"
        emitState()
        return false
    }

    private suspend fun workerLoop(rt: PlatformRuntime) {
        val prov = rt.provider
        try {
            while (rt.running && scope.isActive) {
                val nowMs = System.currentTimeMillis()
                if (rt.campaigns.isEmpty() || (nowMs - rt.lastRefreshMs) >= 15 * 60_000L) {
                    try {
                        refreshCampaigns(prov.name, quiet = false)
                    } catch (e: AuthRequiredException) {
                        onNotify?.invoke("Oturum Uyarısı — ${prov.displayName}", e.message ?: "Tekrar giriş yapın.", 1002)
                        stopPlatform(prov.name)
                        return
                    } catch (e: ChallengeRequiredException) {
                        onNotify?.invoke("Doğrulama Gerekli — ${prov.displayName}", e.message ?: "Doğrulama gerekli.", 1002)
                        stopPlatform(prov.name)
                        return
                    } catch (_: Exception) {
                        if (rt.watchSession == null) {
                            delay(45_000L)
                            continue
                        }
                    }
                }

                if (rt.watchSession == null) {
                    val started = try {
                        pickAndStartWatch(rt)
                    } catch (e: AuthRequiredException) {
                        rt.state = "auth_required"
                        rt.lastError = e.message
                        onNotify?.invoke("Oturum Uyarısı — ${prov.displayName}", e.message ?: "Tekrar giriş yapın.", 1002)
                        stopPlatform(prov.name)
                        return
                    } catch (e: ChallengeRequiredException) {
                        rt.state = "auth_required"
                        rt.lastError = e.message
                        onNotify?.invoke("Doğrulama Gerekli — ${prov.displayName}", e.message ?: "Doğrulama gerekli.", 1002)
                        stopPlatform(prov.name)
                        return
                    }
                    if (!started) {
                        delay(75_000L)
                        continue
                    }
                    rt.consecutiveFailures = 0
                    rt.lastProgressMs = System.currentTimeMillis()
                }

                val intervalSec = prov.watchIntervalSeconds()
                val (ok, err) = try {
                    if (rt.consecutiveFailures >= 99) false to "Hedef değiştirildi"
                    else prov.tickWatch()
                } catch (e: AuthRequiredException) {
                    rt.state = "auth_required"
                    rt.lastError = e.message
                    stopPlatform(prov.name)
                    return
                } catch (e: ChallengeRequiredException) {
                    rt.state = "auth_required"
                    rt.lastError = e.message
                    stopPlatform(prov.name)
                    return
                } catch (e: Exception) {
                    false to e.message
                }

                val ws = rt.watchSession
                if (ws != null) {
                    if (ok) {
                        rt.consecutiveFailures = 0
                        bandwidth.recordWatchSeconds(intervalSec.toLong())
                        rt.watchSession = ws.copy(heartbeatsSent = ws.heartbeatsSent + 1)
                        val qid = rt.activeQueueItemId
                        if (qid != null) {
                            var finishedQueue = false
                            synchronized(this) {
                                val idx = queue.indexOfFirst { it.id == qid }
                                if (idx >= 0 && queue[idx].status == "live") {
                                    val updated = queue[idx].copy(elapsedSeconds = queue[idx].elapsedSeconds + intervalSec)
                                    if (updated.targetMinutes > 0 && updated.elapsedSeconds >= updated.targetMinutes * 60) {
                                        queue[idx] = updated.copy(status = "finished")
                                        finishedQueue = true
                                    } else {
                                        queue[idx] = updated
                                        rt.watchSession = rt.watchSession?.copy(
                                            activeRewardName = "Kuyruk (${updated.elapsedMinutes}/${if (updated.targetMinutes > 0) "${updated.targetMinutes}dk" else "∞"})",
                                            activeRewardProgress = updated.progressPercent,
                                        )
                                    }
                                    storage.saveQueue(queue)
                                }
                            }
                            if (finishedQueue) {
                                prov.stopWatch()
                                rt.watchSession = null
                                rt.activeQueueItemId = null
                                emitState()
                                continue
                            }
                        }
                    } else {
                        rt.consecutiveFailures++
                        if (rt.consecutiveFailures >= 3) {
                            val qid = rt.activeQueueItemId
                            if (qid != null && rt.consecutiveFailures < 99) {
                                synchronized(this) {
                                    val idx = queue.indexOfFirst { it.id == qid }
                                    if (idx >= 0 && queue[idx].status == "live") {
                                        queue[idx] = queue[idx].copy(status = "retry", retryAfterMs = System.currentTimeMillis() + 180_000L, error = err)
                                        storage.saveQueue(queue)
                                    }
                                }
                            }
                            if (err != null && rt.consecutiveFailures < 99) {
                                addLog("WARNING", prov.name, "Kanal değiştiriliyor (${ws.channelName}): $err")
                                prov.currentChannel?.login?.let { rt.skippedChannels[it] = System.currentTimeMillis() + 300_000L }
                            }
                            prov.stopWatch()
                            rt.watchSession = null
                            rt.activeQueueItemId = null
                            rt.consecutiveFailures = 0
                            emitState()
                            delay(3000L)
                            continue
                        }
                    }
                }

                // İlerleme yoklaması (60 sn)
                val pollNow = System.currentTimeMillis()
                if (rt.watchSession != null && (pollNow - rt.lastProgressMs) >= 60_000L) {
                    rt.lastProgressMs = pollNow
                    storage.saveStats(bandwidth.exportJson())
                    val (pOk, updates) = try {
                        prov.refreshProgress(rt.campaigns, prov.currentChannel)
                    } catch (e: AuthRequiredException) {
                        rt.state = "auth_required"
                        rt.lastError = e.message
                        stopPlatform(prov.name)
                        return
                    } catch (_: Exception) {
                        false to emptyMap()
                    }
                    if (pOk && updates.isNotEmpty()) {
                        for (i in rt.campaigns.indices) {
                            val c = rt.campaigns[i]
                            var changed = false
                            val nRws = c.rewards.map { r ->
                                val mins = updates[r.id]
                                if (mins != null && !r.isClaimed) {
                                    changed = true
                                    val cl = if (r.requiredMinutes > 0) mins.coerceAtMost(r.requiredMinutes) else mins
                                    val pct = if (r.requiredMinutes > 0) ((cl.toDouble() / r.requiredMinutes) * 100.0).coerceIn(0.0, 100.0) else 0.0
                                    val ready = r.claimId != null || (r.requiredMinutes > 0 && cl >= r.requiredMinutes)
                                    r.copy(currentMinutes = cl, progressPercent = pct, isReadyToClaim = ready)
                                } else r
                            }
                            if (changed) rt.campaigns[i] = c.copy(rewards = nRws)
                        }
                        if (config.autoClaim) processAutoClaims(rt)
                    }
                    if (config.autoClaimChannelPoints) {
                        prov.currentChannel?.let { cur ->
                            val cp = try { prov.checkAndClaimChannelPoints(cur) } catch (_: Exception) { 0 }
                            if (cp > 0) rt.channelPointsClaimed += cp
                        }
                    }
                    // Aktif ödül / duraklama kontrolü
                    val cid = rt.activeCampaignId
                    val camp = if (cid != null) rt.campaigns.firstOrNull { it.id == cid } else null
                    if (camp != null) {
                        val nextR = camp.nextEarnableReward()
                        if (nextR == null) {
                            addLog("INFO", prov.name, "Kampanya tamamlandı: ${camp.name}.")
                            prov.stopWatch()
                            rt.watchSession = null
                            rt.lastRefreshMs = 0L
                            emitState()
                            continue
                        }
                        rt.activeRewardId = nextR.id
                        rt.watchSession = rt.watchSession?.copy(
                            activeRewardName = nextR.name,
                            activeRewardProgress = nextR.progressPercent,
                            activeRewardCurrentMin = nextR.currentMinutes,
                            activeRewardRequiredMin = nextR.requiredMinutes,
                        )
                        if (prov.tier == "full") {
                            if (rt.lastProgressKey != nextR.id || nextR.currentMinutes > rt.lastProgressVal) {
                                rt.lastProgressKey = nextR.id
                                rt.lastProgressVal = nextR.currentMinutes
                                rt.lastProgressChangedMs = pollNow
                            } else if ((pollNow - rt.lastProgressChangedMs) >= 12 * 60_000L) {
                                addLog("WARNING", prov.name, "12 dk ilerleme artmadı, başka kanala geçiliyor.")
                                prov.currentChannel?.login?.let { rt.skippedChannels[it] = pollNow + 600_000L }
                                prov.stopWatch()
                                rt.watchSession = null
                                emitState()
                                continue
                            }
                        }
                    }
                }

                emitState()
                delay(intervalSec * 1000L)
            }
        } catch (_: CancellationException) {
            // Normal durdurma
        } catch (e: Exception) {
            rt.state = "error"
            rt.lastError = e.message
            rt.running = false
            addLog("ERROR", prov.name, "İşçi döngüsü durdu: ${e.message}")
            try { prov.stopWatch() } catch (_: Exception) {}
            rt.watchSession = null
            emitState()
        }
    }

    companion object {
        @Volatile private var INSTANCE: LocalMinerEngine? = null

        fun getInstance(context: Context): LocalMinerEngine =
            INSTANCE ?: synchronized(this) {
                INSTANCE ?: LocalMinerEngine(context).also { INSTANCE = it }
            }
    }
}
