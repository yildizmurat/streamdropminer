package com.streamdropminer.app.ui

import android.Manifest
import android.annotation.SuppressLint
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import android.webkit.CookieManager
import android.webkit.WebChromeClient
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.CardGiftcard
import androidx.compose.material.icons.filled.Dashboard
import androidx.compose.material.icons.filled.Key
import androidx.compose.material.icons.filled.Language
import androidx.compose.material.icons.filled.QueuePlayNext
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.TopAppBarDefaults
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import com.streamdropminer.app.data.ApiClient
import com.streamdropminer.app.data.CampaignInfo
import com.streamdropminer.app.data.ClaimedRecordInfo
import com.streamdropminer.app.data.LocalConfig
import com.streamdropminer.app.data.LogEntryInfo
import com.streamdropminer.app.data.PlatformInfo
import com.streamdropminer.app.data.QueueItemInfo
import com.streamdropminer.app.data.ServerPrefs
import com.streamdropminer.app.data.ServerSnapshot
import com.streamdropminer.app.data.SubRewardInfo
import com.streamdropminer.app.data.formatBytes
import com.streamdropminer.app.data.formatTimeLeft
import com.streamdropminer.app.data.normalizeServerUrl
import com.streamdropminer.app.miner.AppNotifier
import com.streamdropminer.app.miner.LocalMinerEngine
import com.streamdropminer.app.worker.DropPollWorker
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import org.json.JSONObject

private val DarkPalette = darkColorScheme(
    primary = Color(0xFF9146FF),
    secondary = Color(0xFF53FC18),
    background = Color(0xFF0B0E14),
    surface = Color(0xFF151B29),
    onPrimary = Color.White,
    onBackground = Color(0xFFEEF2F8),
    onSurface = Color(0xFFEEF2F8),
)

class MainActivity : ComponentActivity() {
    private val notifPerm = registerForActivityResult(ActivityResultContracts.RequestPermission()) {}

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            notifPerm.launch(Manifest.permission.POST_NOTIFICATIONS)
        }
        AppNotifier.ensureChannels(this)
        val prefs = ServerPrefs(this)
        val engine = LocalMinerEngine.getInstance(this)
        engine.onNotify = { title, body, id -> AppNotifier.showAlert(applicationContext, title, body, id) }
        if (prefs.appMode == ServerPrefs.MODE_STANDALONE) {
            engine.ensureInitialized()
            DropPollWorker.schedule(this, false)
        } else {
            DropPollWorker.schedule(this, prefs.notificationsEnabled)
        }
        setContent {
            MaterialTheme(colorScheme = DarkPalette) {
                StreamDropMinerApp(prefs, engine)
            }
        }
    }
}

private fun parseHexColor(hex: String): Color {
    return try {
        Color(android.graphics.Color.parseColor(hex))
    } catch (_: Exception) {
        Color(0xFF38BDF8)
    }
}

private fun openExternalUrl(context: Context, url: String) {
    try {
        val intent = Intent(Intent.ACTION_VIEW, Uri.parse(url))
        context.startActivity(intent)
    } catch (_: Exception) {
    }
}

private fun parseCsvList(raw: String): List<String> =
    raw.split(",", "\n").map { it.trim() }.filter { it.isNotBlank() }

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun StreamDropMinerApp(prefs: ServerPrefs, engine: LocalMinerEngine) {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    val snackbar = remember { SnackbarHostState() }

    val localState by engine.uiState.collectAsState()

    var appMode by remember { mutableStateOf(prefs.appMode) }
    var serverUrl by remember { mutableStateOf(prefs.serverUrl) }
    var apiPassword by remember { mutableStateOf(prefs.apiPassword) }
    var notifEnabled by remember { mutableStateOf(prefs.notificationsEnabled) }

    var selectedTab by remember { mutableIntStateOf(0) }
    var campaignFilter by remember { mutableStateOf("all") }
    var remoteSnapshot by remember { mutableStateOf<ServerSnapshot?>(null) }
    var remoteCampaigns by remember { mutableStateOf<List<CampaignInfo>>(emptyList()) }
    var remoteError by remember { mutableStateOf<String?>(null) }
    var loginPlatform by remember { mutableStateOf<PlatformInfo?>(null) }

    val isStandalone = appMode == ServerPrefs.MODE_STANDALONE
    val apiClient = remember(serverUrl, apiPassword) { ApiClient(serverUrl, apiPassword) }

    suspend fun refreshRemote(withCampaigns: Boolean = false) {
        if (isStandalone || serverUrl.isBlank()) return
        try {
            remoteSnapshot = apiClient.fetchState()
            if (withCampaigns || selectedTab == 1) {
                remoteCampaigns = apiClient.fetchCampaigns()
            }
            remoteError = null
        } catch (e: Exception) {
            remoteError = e.message ?: "Bağlantı hatası"
        }
    }

    LaunchedEffect(appMode) {
        if (appMode == ServerPrefs.MODE_STANDALONE) {
            engine.ensureInitialized()
            DropPollWorker.schedule(ctx, false)
        } else {
            DropPollWorker.schedule(ctx, notifEnabled)
        }
    }

    LaunchedEffect(appMode, serverUrl, apiPassword) {
        if (appMode != ServerPrefs.MODE_REMOTE) return@LaunchedEffect
        while (true) {
            refreshRemote(withCampaigns = false)
            delay(10_000)
        }
    }

    LaunchedEffect(selectedTab, appMode) {
        if (appMode == ServerPrefs.MODE_REMOTE && selectedTab == 1) {
            refreshRemote(withCampaigns = true)
        }
    }

    val snapshot = if (isStandalone) localState.snapshot else remoteSnapshot
    val campaigns = if (isStandalone) localState.campaigns else remoteCampaigns
    val errorMsg = if (isStandalone) null else remoteError

    val tabs = listOf(
        "Panel" to Icons.Default.Dashboard,
        "Kampanya" to Icons.Default.CardGiftcard,
        (if (isStandalone) "Kuyruk" else "Web") to (if (isStandalone) Icons.Default.QueuePlayNext else Icons.Default.Language),
        "Hesaplar" to Icons.Default.Key,
        "Ayarlar" to Icons.Default.Settings,
    )

    Scaffold(
        containerColor = Color(0xFF0B0E14),
        snackbarHost = { SnackbarHost(snackbar) },
        topBar = {
            TopAppBar(
                title = {
                    Column {
                        Text("streamdropminer", fontWeight = FontWeight.Bold, style = MaterialTheme.typography.titleMedium)
                        Text(
                            if (isStandalone) "📱 Telefonda Bağımsız" else "🌐 Uzak Sunucu",
                            style = MaterialTheme.typography.labelSmall,
                            color = if (isStandalone) Color(0xFF53FC18) else Color(0xFF38BDF8),
                        )
                    }
                },
                colors = TopAppBarDefaults.topAppBarColors(
                    containerColor = Color(0xFF111622),
                    titleContentColor = Color.White,
                ),
                actions = {
                    val snap = snapshot
                    if (snap != null) {
                        Button(
                            onClick = {
                                scope.launch {
                                    try {
                                        if (isStandalone) {
                                            if (snap.anyRunning) {
                                                engine.stopAll()
                                                snackbar.showSnackbar("Madencilik durduruldu")
                                            } else {
                                                val started = engine.startAll()
                                                if (started == 0) {
                                                    snackbar.showSnackbar("Önce Hesaplar sekmesinden bir platforma giriş yapın")
                                                    selectedTab = 3
                                                } else {
                                                    snackbar.showSnackbar("$started platform arka planda başlatıldı")
                                                }
                                            }
                                        } else {
                                            val path = if (snap.anyRunning) "/api/miner/stop" else "/api/miner/start"
                                            apiClient.post(path)
                                            refreshRemote()
                                        }
                                    } catch (e: Exception) {
                                        snackbar.showSnackbar(e.message ?: "Hata")
                                    }
                                }
                            },
                            colors = ButtonDefaults.buttonColors(
                                containerColor = if (snap.anyRunning) Color(0xFFEF4444) else Color(0xFF7C3AED)
                            ),
                            contentPadding = PaddingValues(horizontal = 12.dp, vertical = 4.dp),
                        ) {
                            Text(if (snap.anyRunning) "Durdur" else "Başlat")
                        }
                    }
                    IconButton(onClick = {
                        scope.launch {
                            if (isStandalone) {
                                snackbar.showSnackbar("Kampanyalar yenileniyor...")
                                engine.refreshAll()
                            } else {
                                refreshRemote(withCampaigns = true)
                            }
                        }
                    }) {
                        Icon(Icons.Default.Refresh, contentDescription = "Yenile", tint = Color.White)
                    }
                },
            )
        },
        bottomBar = {
            NavigationBar(containerColor = Color(0xFF111622)) {
                tabs.forEachIndexed { idx, (label, icon) ->
                    NavigationBarItem(
                        selected = selectedTab == idx,
                        onClick = { selectedTab = idx },
                        icon = { Icon(icon, contentDescription = label) },
                        label = { Text(label) },
                    )
                }
            }
        },
    ) { inner ->
        Box(modifier = Modifier.fillMaxSize().padding(inner)) {
            when (selectedTab) {
                0 -> DashboardTab(
                    isStandalone = isStandalone,
                    snapshot = snapshot,
                    errorMsg = errorMsg,
                    onOpenSettings = { selectedTab = 4 },
                    onOpenAccounts = { selectedTab = 3 },
                    onOpenSubRewards = {
                        campaignFilter = "sub"
                        selectedTab = 1
                    },
                    onTogglePlatform = { p ->
                        scope.launch {
                            try {
                                if (isStandalone) {
                                    if (p.running) engine.stopPlatform(p.key) else engine.startPlatform(p.key)
                                } else {
                                    val act = if (p.running) "stop" else "start"
                                    apiClient.post("/api/miner/${p.key}/$act")
                                    refreshRemote()
                                }
                            } catch (e: Exception) {
                                snackbar.showSnackbar(e.message ?: "Hata")
                            }
                        }
                    },
                    onClearManual = { p ->
                        scope.launch {
                            if (isStandalone) {
                                engine.clearManual(p.key)
                                snackbar.showSnackbar("${p.displayName} otomatik seçime döndü")
                            } else {
                                try {
                                    apiClient.post("/api/miner/${p.key}/auto")
                                    refreshRemote()
                                } catch (e: Exception) {
                                    snackbar.showSnackbar(e.message ?: "Hata")
                                }
                            }
                        }
                    },
                    onConnectPlatform = { loginPlatform = it },
                )

                1 -> CampaignsTab(
                    isStandalone = isStandalone,
                    campaigns = campaigns,
                    subRewards = snapshot?.subRewards.orEmpty(),
                    priorityGames = localState.config.priorityGames,
                    filter = campaignFilter,
                    onFilterChange = { campaignFilter = it },
                    onWatch = { c ->
                        scope.launch {
                            try {
                                if (isStandalone) {
                                    engine.pinCampaign(c.platform, c.id)
                                    snackbar.showSnackbar("${c.gameName} izlemeye alındı")
                                    selectedTab = 0
                                } else {
                                    apiClient.post(
                                        "/api/miner/${c.platform}/watch",
                                        JSONObject().put("campaign_id", c.id),
                                    )
                                    snackbar.showSnackbar("${c.gameName} izlemeye alındı")
                                    selectedTab = 0
                                    refreshRemote()
                                }
                            } catch (e: Exception) {
                                snackbar.showSnackbar(e.message ?: "Hata")
                            }
                        }
                    },
                    onClaim = { c, rid ->
                        scope.launch {
                            try {
                                if (isStandalone) {
                                    val (_, msg) = engine.claimReward(c.platform, c.id, rid)
                                    snackbar.showSnackbar(msg)
                                } else {
                                    val r = apiClient.post(
                                        "/api/rewards/claim",
                                        JSONObject()
                                            .put("platform", c.platform)
                                            .put("campaign_id", c.id)
                                            .put("reward_id", rid),
                                    )
                                    snackbar.showSnackbar(r.optString("message", "İşlem tamamlandı"))
                                    refreshRemote(withCampaigns = true)
                                }
                            } catch (e: Exception) {
                                snackbar.showSnackbar(e.message ?: "Hata")
                            }
                        }
                    },
                    onTogglePriority = { game ->
                        if (isStandalone) {
                            val cur = localState.config.priorityGames.toMutableList()
                            val idx = cur.indexOfFirst { it.equals(game, ignoreCase = true) }
                            if (idx >= 0) cur.removeAt(idx) else cur.add(game)
                            engine.updateConfig(localState.config.copy(priorityGames = cur))
                            scope.launch {
                                snackbar.showSnackbar(if (idx >= 0) "$game öncelikten çıkarıldı" else "$game öncelikli oyunlara eklendi")
                            }
                        }
                    },
                    onDismissSub = { sub ->
                        scope.launch {
                            if (isStandalone) {
                                engine.dismissSubReward(sub.id)
                            } else {
                                try {
                                    apiClient.post("/api/sub-rewards/dismiss", JSONObject().put("id", sub.id))
                                    refreshRemote()
                                } catch (e: Exception) {
                                    snackbar.showSnackbar(e.message ?: "Hata")
                                }
                            }
                        }
                    },
                    onResetSubs = {
                        scope.launch {
                            if (isStandalone) {
                                engine.resetSubRewards()
                                snackbar.showSnackbar("Gizlenen abonelik bildirimleri sıfırlandı")
                            } else {
                                try {
                                    apiClient.post("/api/sub-rewards/reset")
                                    refreshRemote()
                                } catch (e: Exception) {
                                    snackbar.showSnackbar(e.message ?: "Hata")
                                }
                            }
                        }
                    },
                )

                2 -> if (isStandalone) {
                    QueueAndLogsTab(
                        queue = snapshot?.queue.orEmpty(),
                        queueRunning = snapshot?.queueRunning == true,
                        logs = localState.logs,
                        claimedHistory = localState.claimedHistory,
                        onAddQueue = { target, plat, mins ->
                            try {
                                engine.addQueueItem(target, plat, mins)
                                scope.launch { snackbar.showSnackbar("Kuyruğa eklendi: $target") }
                            } catch (e: Exception) {
                                scope.launch { snackbar.showSnackbar(e.message ?: "Geçersiz hedef") }
                            }
                        },
                        onStartQueue = {
                            val cnt = engine.startQueue()
                            scope.launch {
                                snackbar.showSnackbar(if (cnt > 0) "Kuyruk başlatıldı ($cnt platform)" else "Kuyruktaki platform için önce giriş yapın")
                            }
                        },
                        onStopQueue = {
                            engine.stopQueue()
                            scope.launch { snackbar.showSnackbar("Kuyruk durduruldu") }
                        },
                        onQueueAction = { id, act -> engine.queueAction(id, act) },
                        onClearLogs = { engine.clearLogs() },
                    )
                } else {
                    FullWebTab(serverUrl = serverUrl, apiPassword = apiPassword)
                }

                3 -> AccountsTab(
                    isStandalone = isStandalone,
                    platforms = snapshot?.platforms.orEmpty(),
                    onLogin = { loginPlatform = it },
                    onLogout = { p ->
                        scope.launch {
                            try {
                                if (isStandalone) {
                                    engine.logoutPlatform(p.key)
                                } else {
                                    apiClient.post("/api/auth/${p.key}/logout")
                                    refreshRemote()
                                }
                                snackbar.showSnackbar("${p.displayName} çıkışı yapıldı")
                            } catch (e: Exception) {
                                snackbar.showSnackbar(e.message ?: "Hata")
                            }
                        }
                    },
                )

                4 -> SettingsTab(
                    appMode = appMode,
                    localConfig = localState.config,
                    url = serverUrl,
                    password = apiPassword,
                    notifEnabled = notifEnabled,
                    onModeChange = { newMode ->
                        appMode = newMode
                        prefs.appMode = newMode
                        if (newMode == ServerPrefs.MODE_STANDALONE) {
                            engine.ensureInitialized()
                            DropPollWorker.schedule(ctx, false)
                        } else {
                            engine.stopAll()
                            DropPollWorker.schedule(ctx, notifEnabled)
                        }
                    },
                    onSaveLocalConfig = { newCfg ->
                        engine.updateConfig(newCfg)
                        scope.launch { snackbar.showSnackbar("Ayarlar kaydedildi") }
                    },
                    onResetBandwidth = {
                        engine.resetBandwidth()
                        scope.launch { snackbar.showSnackbar("Kota istatistikleri sıfırlandı") }
                    },
                    onSaveRemote = { newUrl, newPw, newNotif ->
                        val norm = normalizeServerUrl(newUrl)
                        serverUrl = norm
                        apiPassword = newPw.trim()
                        notifEnabled = newNotif
                        prefs.serverUrl = norm
                        prefs.apiPassword = apiPassword
                        prefs.notificationsEnabled = newNotif
                        DropPollWorker.schedule(ctx, newNotif)
                        scope.launch {
                            refreshRemote(withCampaigns = true)
                            snackbar.showSnackbar("Sunucu ayarları kaydedildi")
                        }
                    },
                )
            }
        }
    }

    loginPlatform?.let { plat ->
        BrowserLoginDialog(
            platform = plat,
            onDismiss = { loginPlatform = null },
            onCaptured = { payload ->
                loginPlatform = null
                scope.launch {
                    try {
                        if (isStandalone) {
                            val acc = engine.loginPlatform(plat.key, payload)
                            snackbar.showSnackbar("${plat.displayName} bağlandı: ${acc.username ?: "OK"}")
                        } else {
                            val res = apiClient.sendPlatformCredentials(plat.key, payload)
                            val user = res.optJSONObject("account")?.optString("username").orEmpty()
                            snackbar.showSnackbar("${plat.displayName} bağlandı: $user")
                            refreshRemote(withCampaigns = true)
                        }
                    } catch (e: Exception) {
                        snackbar.showSnackbar("Giriş hatası: ${e.message}")
                    }
                }
            },
        )
    }
}

@Composable
private fun DashboardTab(
    isStandalone: Boolean,
    snapshot: ServerSnapshot?,
    errorMsg: String?,
    onOpenSettings: () -> Unit,
    onOpenAccounts: () -> Unit,
    onOpenSubRewards: () -> Unit,
    onTogglePlatform: (PlatformInfo) -> Unit,
    onClearManual: (PlatformInfo) -> Unit,
    onConnectPlatform: (PlatformInfo) -> Unit,
) {
    LazyColumn(
        contentPadding = PaddingValues(14.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        if (!isStandalone && errorMsg != null) {
            item {
                Card(colors = CardDefaults.cardColors(containerColor = Color(0xFF2B161B))) {
                    Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                        Text("Uzak sunucuya bağlanılamadı", fontWeight = FontWeight.Bold, color = Color(0xFFFCA5A5))
                        Text(errorMsg, color = Color(0xFFFECACA), style = MaterialTheme.typography.bodySmall)
                        OutlinedButton(onClick = onOpenSettings) { Text("Sunucu Adresini Ayarla") }
                    }
                }
            }
        }

        if (snapshot != null) {
            if (isStandalone && snapshot.platforms.none { it.authenticated }) {
                item {
                    Card(colors = CardDefaults.cardColors(containerColor = Color(0xFF14213D))) {
                        Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                            Text("📱 Telefonda Bağımsız Mod Aktif", fontWeight = FontWeight.Bold, color = Color(0xFF53FC18))
                            Text(
                                "PC, Raspberry Pi veya Termux gerekmeden doğrudan telefonunuzda video indirmeden (~%99,9 kota tasarrufu) drop kasabilirsiniz. Başlamak için Twitch, Kick veya diğer platformlara giriş yapın.",
                                style = MaterialTheme.typography.bodySmall,
                                color = Color(0xFFCBD5E1),
                            )
                            Button(onClick = onOpenAccounts) { Text("Hesap Bağla") }
                        }
                    }
                }
            }

            if (snapshot.subRewardsMatchedCount > 0) {
                item {
                    Card(colors = CardDefaults.cardColors(containerColor = Color(0xFF2A2112))) {
                        Row(
                            modifier = Modifier.fillMaxWidth().padding(12.dp),
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.SpaceBetween,
                        ) {
                            Column(modifier = Modifier.weight(1f)) {
                                Text("💎 Abonelik Ödülü Hatırlatıcısı", fontWeight = FontWeight.Bold, color = Color(0xFFFBBF24))
                                Text(
                                    "İlgilendiğiniz oyunlar için ${snapshot.subRewardsMatchedCount} abonelik/hediye ödülü var.",
                                    style = MaterialTheme.typography.bodySmall,
                                    color = Color(0xFFFDE68A),
                                )
                            }
                            TextButton(onClick = onOpenSubRewards) { Text("İncele") }
                        }
                    }
                }
            }

            item {
                val bw = snapshot.bandwidth
                val watchingCount = snapshot.platforms.count { it.watchSession != null }
                Card(colors = CardDefaults.cardColors(containerColor = Color(0xFF151B29))) {
                    Row(
                        modifier = Modifier.fillMaxWidth().padding(14.dp),
                        horizontalArrangement = Arrangement.SpaceBetween,
                    ) {
                        KpiBlock("Kullanılan", formatBytes(bw.totalBytes))
                        KpiBlock("Tasarruf", formatBytes(bw.savedBytes))
                        KpiBlock("İzlenen", "$watchingCount")
                        KpiBlock("Alınan", "${snapshot.claimedTotal}")
                    }
                }
            }

            items(snapshot.platforms, key = { it.key }) { p ->
                val accent = parseHexColor(p.accentHex)
                Card(colors = CardDefaults.cardColors(containerColor = Color(0xFF151B29))) {
                    Column(Modifier.fillMaxWidth().padding(14.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.SpaceBetween,
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Text(p.displayName, fontWeight = FontWeight.Bold, color = accent)
                            Text(
                                p.username ?: "Bağlı değil",
                                style = MaterialTheme.typography.bodySmall,
                                color = if (p.authenticated) Color(0xFF86EFAC) else Color(0xFF93A1B8),
                            )
                        }
                        val ws = p.watchSession
                        if (ws != null) {
                            Text("${ws.gameName} • ${ws.channelName}", fontWeight = FontWeight.SemiBold)
                            if (ws.activeRewardName.isNotBlank()) {
                                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                                    Text(ws.activeRewardName, style = MaterialTheme.typography.bodySmall, color = Color(0xFFCBD5E1), modifier = Modifier.weight(1f))
                                    if (ws.activeRewardRequiredMinutes > 0) {
                                        Text("${ws.activeRewardMinutes}/${ws.activeRewardRequiredMinutes} dk", style = MaterialTheme.typography.labelSmall, color = Color(0xFF93A1B8))
                                    }
                                }
                                LinearProgressIndicator(
                                    progress = { (ws.activeRewardProgress / 100.0).toFloat().coerceIn(0f, 1f) },
                                    modifier = Modifier.fillMaxWidth().height(5.dp),
                                )
                            }
                            val pts = if (p.channelPointsClaimed > 0) " • +${p.channelPointsClaimed} Puan" else ""
                            Text(
                                "${ws.modeLabel} • Sinyal: ${ws.heartbeatsSent}$pts",
                                style = MaterialTheme.typography.labelSmall,
                                color = Color(0xFF93A1B8),
                            )
                        } else {
                            Text(p.statusMessage, style = MaterialTheme.typography.bodySmall, color = Color(0xFF93A1B8))
                            if (!p.lastError.isNullOrBlank()) {
                                Text(p.lastError, style = MaterialTheme.typography.labelSmall, color = Color(0xFFFCA5A5))
                            }
                        }
                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            if (!p.authenticated) {
                                Button(onClick = { onConnectPlatform(p) }) { Text("Hesap Bağla") }
                            } else {
                                Button(
                                    onClick = { onTogglePlatform(p) },
                                    colors = ButtonDefaults.buttonColors(
                                        containerColor = if (p.running) Color(0xFFEF4444) else accent,
                                        contentColor = if (p.key == "kick" || p.key == "chzzk") Color.Black else Color.White,
                                    ),
                                ) { Text(if (p.running) "Durdur" else "Başlat") }
                                if (ws?.isManual == true) {
                                    OutlinedButton(onClick = { onClearManual(p) }) { Text("Otomatiğe Dön") }
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun KpiBlock(label: String, value: String) {
    Column(horizontalAlignment = Alignment.CenterHorizontally) {
        Text(label, style = MaterialTheme.typography.labelSmall, color = Color(0xFF93A1B8))
        Text(value, style = MaterialTheme.typography.titleSmall, fontWeight = FontWeight.Bold, color = Color.White)
    }
}

@Composable
private fun CampaignsTab(
    isStandalone: Boolean,
    campaigns: List<CampaignInfo>,
    subRewards: List<SubRewardInfo>,
    priorityGames: List<String>,
    filter: String,
    onFilterChange: (String) -> Unit,
    onWatch: (CampaignInfo) -> Unit,
    onClaim: (CampaignInfo, String) -> Unit,
    onTogglePriority: (String) -> Unit,
    onDismissSub: (SubRewardInfo) -> Unit,
    onResetSubs: () -> Unit,
) {
    val ctx = LocalContext.current
    val activeCnt = campaigns.count { it.status == "active" && !it.isFinished }
    val unlinkedCnt = campaigns.count { !it.isAccountLinked && it.status != "expired" }
    val upcomingCnt = campaigns.count { it.status == "upcoming" }
    val finishedCnt = campaigns.count { it.isFinished }
    val expiredCnt = campaigns.count { it.status == "expired" }

    val chips = listOf(
        "all" to "Hepsi (${campaigns.size})",
        "active" to "Aktif ($activeCnt)",
        "unlinked" to "Bağlantı ($unlinkedCnt)",
        "upcoming" to "Yaklaşan ($upcomingCnt)",
        "finished" to "Tamamlanan ($finishedCnt)",
        "expired" to "Biten ($expiredCnt)",
        "sub" to "💎 Abonelik (${subRewards.size})",
    )

    Column(modifier = Modifier.fillMaxSize()) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .horizontalScroll(rememberScrollState())
                .padding(horizontal = 12.dp, vertical = 8.dp),
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            chips.forEach { (key, label) ->
                FilterChip(
                    selected = filter == key,
                    onClick = { onFilterChange(key) },
                    label = { Text(label) },
                )
            }
        }

        if (filter == "sub") {
            LazyColumn(contentPadding = PaddingValues(14.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                item {
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
                        Text("Abonelik / Hediye Ödülleri", fontWeight = FontWeight.Bold)
                        TextButton(onClick = onResetSubs) { Text("Gizlenenleri Sıfırla") }
                    }
                }
                if (subRewards.isEmpty()) {
                    item {
                        Text(
                            "Şu an listelenen abonelik ödülü yok. Twitch/Kick/CHZZK kampanyalarını yenilediğinizde abonelikle alınan ödüller burada görünür.",
                            color = Color(0xFF93A1B8),
                            style = MaterialTheme.typography.bodySmall,
                        )
                    }
                }
                items(subRewards, key = { it.id }) { s ->
                    Card(colors = CardDefaults.cardColors(containerColor = if (s.matchesUserGame) Color(0xFF261F12) else Color(0xFF151B29))) {
                        Column(Modifier.fillMaxWidth().padding(14.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                                Text(s.platform.uppercase(), style = MaterialTheme.typography.labelSmall, color = Color(0xFFFBBF24))
                                if (s.matchesUserGame) {
                                    Text("★ ${s.matchReason}", style = MaterialTheme.typography.labelSmall, color = Color(0xFFFDE68A))
                                }
                            }
                            Text("${s.gameName} — ${s.name}", fontWeight = FontWeight.Bold)
                            Text(s.ruleLabel, style = MaterialTheme.typography.bodySmall, color = Color(0xFFFCD34D))
                            if (s.rewardNames.isNotEmpty()) {
                                Text("Ödüller: ${s.rewardNames.joinToString(", ")}", style = MaterialTheme.typography.bodySmall, color = Color(0xFFCBD5E1))
                            }
                            val left = formatTimeLeft(s.endsAt)
                            if (left.isNotBlank()) {
                                Text("Kalan süre: $left", style = MaterialTheme.typography.labelSmall, color = Color(0xFF93A1B8))
                            }
                            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                if (!s.externalUrl.isNullOrBlank()) {
                                    Button(onClick = { openExternalUrl(ctx, s.externalUrl) }) { Text("Kampanyayı Aç ↗") }
                                }
                                OutlinedButton(onClick = { onDismissSub(s) }) { Text("Gizle") }
                            }
                        }
                    }
                }
            }
            return
        }

        val filtered = campaigns.filter { c ->
            when (filter) {
                "active" -> c.status == "active" && !c.isFinished
                "unlinked" -> !c.isAccountLinked && c.status != "expired"
                "upcoming" -> c.status == "upcoming"
                "finished" -> c.isFinished
                "expired" -> c.status == "expired"
                else -> true
            }
        }

        LazyColumn(contentPadding = PaddingValues(14.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            if (filtered.isEmpty()) {
                item {
                    Text(
                        "Bu filtrede kampanya bulunamadı. Hesaplarınızı bağlayıp üstten yenileyin.",
                        color = Color(0xFF93A1B8),
                        modifier = Modifier.padding(16.dp),
                    )
                }
            }
            items(filtered, key = { "${it.platform}-${it.id}" }) { c ->
                val isPrio = priorityGames.any { it.equals(c.gameName, ignoreCase = true) }
                val statusLabel = when {
                    c.isFinished -> "Tamamlandı"
                    c.status == "upcoming" -> "Yaklaşan"
                    c.status == "expired" -> "Süresi Dolan"
                    else -> "Aktif"
                }
                val statusColor = when {
                    c.isFinished -> Color(0xFF22C55E)
                    c.status == "upcoming" -> Color(0xFF38BDF8)
                    c.status == "expired" -> Color(0xFF94A3B8)
                    else -> Color(0xFF53FC18)
                }
                Card(colors = CardDefaults.cardColors(containerColor = Color(0xFF151B29))) {
                    Column(Modifier.fillMaxWidth().padding(14.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                            Text("${c.platform.uppercase()} • $statusLabel", style = MaterialTheme.typography.labelSmall, color = statusColor)
                            val left = formatTimeLeft(if (c.status == "upcoming") c.startsAt else c.endsAt)
                            if (left.isNotBlank()) {
                                Text(if (c.status == "upcoming") "Başlar: $left" else "Kalan: $left", style = MaterialTheme.typography.labelSmall, color = Color(0xFF93A1B8))
                            }
                        }
                        if (!c.isAccountLinked) {
                            Text("🔗 Oyun hesabı bağlı değil (ödül almak için bağlayın)", style = MaterialTheme.typography.labelSmall, color = Color(0xFFFCD34D))
                        }
                        Text(c.gameName, fontWeight = FontWeight.Bold)
                        Text(c.name, style = MaterialTheme.typography.bodySmall, color = Color(0xFF93A1B8))
                        if (c.rewards.isEmpty()) {
                            Text("Henüz ödül zamanı / ayrıntısı açıklanmadı.", style = MaterialTheme.typography.labelSmall, color = Color(0xFF66758F))
                        }
                        c.rewards.forEach { r ->
                            Column(
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .background(Color(0xFF0F1420), RoundedCornerShape(8.dp))
                                    .padding(8.dp),
                            ) {
                                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
                                    Text(r.name, style = MaterialTheme.typography.bodySmall, modifier = Modifier.weight(1f))
                                    when {
                                        r.isClaimed -> Text("Alındı ✓", color = Color(0xFF22C55E), style = MaterialTheme.typography.labelSmall)
                                        r.isReadyToClaim -> Button(
                                            onClick = { onClaim(c, r.id) },
                                            contentPadding = PaddingValues(horizontal = 10.dp, vertical = 2.dp),
                                        ) { Text("Al") }
                                        else -> Text("${r.currentMinutes}/${r.requiredMinutes} dk", style = MaterialTheme.typography.labelSmall, color = Color(0xFF93A1B8))
                                    }
                                }
                                Spacer(Modifier.height(4.dp))
                                LinearProgressIndicator(
                                    progress = { (r.progressPercent / 100.0).toFloat().coerceIn(0f, 1f) },
                                    modifier = Modifier.fillMaxWidth().height(5.dp),
                                )
                            }
                        }
                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            if (c.status == "active" && !c.isFinished) {
                                Button(onClick = { onWatch(c) }, modifier = Modifier.weight(1f)) {
                                    Text("İzle")
                                }
                            }
                            if (!c.isAccountLinked && !c.accountLinkUrl.isNullOrBlank()) {
                                OutlinedButton(onClick = { openExternalUrl(ctx, c.accountLinkUrl) }) {
                                    Text("Bağla ↗")
                                }
                            }
                            if (isStandalone) {
                                OutlinedButton(onClick = { onTogglePriority(c.gameName) }) {
                                    Text(if (isPrio) "★ Öncelikli" else "☆ Öncelik")
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun QueueAndLogsTab(
    queue: List<QueueItemInfo>,
    queueRunning: Boolean,
    logs: List<LogEntryInfo>,
    claimedHistory: List<ClaimedRecordInfo>,
    onAddQueue: (String, String, Int) -> Unit,
    onStartQueue: () -> Unit,
    onStopQueue: () -> Unit,
    onQueueAction: (String, String) -> Unit,
    onClearLogs: () -> Unit,
) {
    var subTab by remember { mutableIntStateOf(0) }
    var targetInput by remember { mutableStateOf("") }
    var selectedPlatform by remember { mutableStateOf("kick") }
    var minutesInput by remember { mutableStateOf("120") }
    val allPlats = listOf("kick", "twitch", "chzzk", "soop", "vkvideo", "bilibili", "douyu", "steam", "youtube")

    Column(Modifier.fillMaxSize()) {
        Row(
            modifier = Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 8.dp),
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            FilterChip(selected = subTab == 0, onClick = { subTab = 0 }, label = { Text("Kuyruk (${queue.size})") })
            FilterChip(selected = subTab == 1, onClick = { subTab = 1 }, label = { Text("Günlük (${logs.size})") })
            FilterChip(selected = subTab == 2, onClick = { subTab = 2 }, label = { Text("Alınanlar (${claimedHistory.size})") })
        }

        when (subTab) {
            0 -> LazyColumn(contentPadding = PaddingValues(14.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                item {
                    Card(colors = CardDefaults.cardColors(containerColor = Color(0xFF151B29))) {
                        Column(Modifier.fillMaxWidth().padding(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                            Text("Özel Kanal İzleme Kuyruğu", fontWeight = FontWeight.Bold)
                            OutlinedTextField(
                                value = targetInput,
                                onValueChange = { targetInput = it },
                                label = { Text("Kanal adı veya yayın URL'si") },
                                singleLine = true,
                                modifier = Modifier.fillMaxWidth(),
                            )
                            Row(
                                modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
                                horizontalArrangement = Arrangement.spacedBy(6.dp),
                            ) {
                                allPlats.forEach { p ->
                                    FilterChip(
                                        selected = selectedPlatform == p,
                                        onClick = { selectedPlatform = p },
                                        label = { Text(p) },
                                    )
                                }
                            }
                            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                                OutlinedTextField(
                                    value = minutesInput,
                                    onValueChange = { minutesInput = it.filter(Char::isDigit) },
                                    label = { Text("Süre (dk, 0=∞)") },
                                    singleLine = true,
                                    modifier = Modifier.weight(1f),
                                )
                                Button(onClick = {
                                    if (targetInput.isNotBlank()) {
                                        onAddQueue(targetInput, selectedPlatform, minutesInput.toIntOrNull() ?: 0)
                                        targetInput = ""
                                    }
                                }) { Text("Ekle") }
                            }
                            Button(
                                onClick = { if (queueRunning) onStopQueue() else onStartQueue() },
                                colors = ButtonDefaults.buttonColors(
                                    containerColor = if (queueRunning) Color(0xFFEF4444) else Color(0xFF22C55E),
                                ),
                                modifier = Modifier.fillMaxWidth(),
                            ) {
                                Text(if (queueRunning) "Kuyruğu Durdur" else "Kuyruğu Başlat")
                            }
                        }
                    }
                }
                items(queue, key = { it.id }) { q ->
                    Card(colors = CardDefaults.cardColors(containerColor = Color(0xFF151B29))) {
                        Column(Modifier.fillMaxWidth().padding(12.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                                Text("${q.platform.uppercase()} • ${q.label}", fontWeight = FontWeight.Bold)
                                Text(q.status, style = MaterialTheme.typography.labelSmall, color = Color(0xFF38BDF8))
                            }
                            val targetStr = if (q.targetMinutes > 0) "${q.targetMinutes} dk" else "∞"
                            Text("İlerleme: ${q.elapsedMinutes} / $targetStr", style = MaterialTheme.typography.bodySmall, color = Color(0xFF93A1B8))
                            if (q.targetMinutes > 0) {
                                LinearProgressIndicator(
                                    progress = { (q.progressPercent / 100.0).toFloat().coerceIn(0f, 1f) },
                                    modifier = Modifier.fillMaxWidth().height(5.dp),
                                )
                            }
                            Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                                if (q.status == "paused") {
                                    OutlinedButton(onClick = { onQueueAction(q.id, "resume") }) { Text("Devam") }
                                } else {
                                    OutlinedButton(onClick = { onQueueAction(q.id, "pause") }) { Text("Duraklat") }
                                }
                                OutlinedButton(onClick = { onQueueAction(q.id, "reset") }) { Text("Sıfırla") }
                                OutlinedButton(onClick = { onQueueAction(q.id, "delete") }) { Text("Sil") }
                            }
                        }
                    }
                }
            }

            1 -> LazyColumn(contentPadding = PaddingValues(14.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                item {
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
                        Text("Canlı Motor Günlüğü", fontWeight = FontWeight.Bold)
                        TextButton(onClick = onClearLogs) { Text("Temizle") }
                    }
                }
                items(logs.reversed(), key = { it.id }) { entry ->
                    val col = when (entry.level) {
                        "ERROR" -> Color(0xFFFCA5A5)
                        "WARNING" -> Color(0xFFFCD34D)
                        else -> Color(0xFFCBD5E1)
                    }
                    Text(
                        "[${entry.platform}] ${entry.message}",
                        style = MaterialTheme.typography.bodySmall,
                        color = col,
                    )
                }
            }

            else -> LazyColumn(contentPadding = PaddingValues(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                if (claimedHistory.isEmpty()) {
                    item { Text("Henüz alınan ödül kaydı yok.", color = Color(0xFF93A1B8)) }
                }
                items(claimedHistory) { h ->
                    Card(colors = CardDefaults.cardColors(containerColor = Color(0xFF151B29))) {
                        Column(Modifier.fillMaxWidth().padding(12.dp)) {
                            Text("${h.platform.uppercase()} • ${h.gameName}", style = MaterialTheme.typography.labelSmall, color = Color(0xFF53FC18))
                            Text(h.rewardName, fontWeight = FontWeight.Bold)
                            Text(h.campaignName, style = MaterialTheme.typography.bodySmall, color = Color(0xFF93A1B8))
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun AccountsTab(
    isStandalone: Boolean,
    platforms: List<PlatformInfo>,
    onLogin: (PlatformInfo) -> Unit,
    onLogout: (PlatformInfo) -> Unit,
) {
    LazyColumn(contentPadding = PaddingValues(14.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        item {
            Card(colors = CardDefaults.cardColors(containerColor = Color(0xFF241D14))) {
                Text(
                    "Not: Twitch aynı hesapla aynı anda yalnızca tek oyunda drop ilerlemesi sayar. Kick/Twitch doğrulama isterse 'Tarayıcıyla Giriş' içinde doğrulamayı tamamlayın veya 'Token / cookies.txt' sekmesini kullanın.",
                    style = MaterialTheme.typography.bodySmall,
                    color = Color(0xFFFDE68A),
                    modifier = Modifier.padding(12.dp),
                )
            }
        }
        items(platforms, key = { it.key }) { p ->
            Card(colors = CardDefaults.cardColors(containerColor = Color(0xFF151B29))) {
                Column(Modifier.fillMaxWidth().padding(14.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                        Text(p.displayName, fontWeight = FontWeight.Bold, color = parseHexColor(p.accentHex))
                        Text(
                            if (p.authenticated) "Bağlı" else "Bağlı değil",
                            style = MaterialTheme.typography.labelSmall,
                            color = if (p.authenticated) Color(0xFF86EFAC) else Color(0xFF93A1B8),
                        )
                    }
                    if (p.tagline.isNotBlank()) {
                        Text(p.tagline, style = MaterialTheme.typography.bodySmall, color = Color(0xFF93A1B8))
                    }
                    if (p.username != null) {
                        Text("Hesap: ${p.username}", style = MaterialTheme.typography.bodySmall)
                    }
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        Button(onClick = { onLogin(p) }) {
                            Text(if (isStandalone) "Giriş Yap / Token" else "Giriş Yap & Sunucuya Aktar")
                        }
                        if (p.authenticated) {
                            OutlinedButton(onClick = { onLogout(p) }) { Text("Çıkış") }
                        }
                    }
                }
            }
        }
    }
}

@SuppressLint("SetJavaScriptEnabled")
@Composable
private fun FullWebTab(serverUrl: String, apiPassword: String) {
    if (serverUrl.isBlank()) {
        Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
            Text("Önce Ayarlar'dan sunucu adresini girin.", color = Color(0xFF93A1B8))
        }
        return
    }
    val headers = remember(apiPassword) {
        if (apiPassword.isNotBlank()) mapOf("X-API-Key" to apiPassword) else emptyMap()
    }
    AndroidView(
        modifier = Modifier.fillMaxSize(),
        factory = { ctx ->
            WebView(ctx).apply {
                CookieManager.getInstance().setAcceptCookie(true)
                settings.javaScriptEnabled = true
                settings.domStorageEnabled = true
                webViewClient = WebViewClient()
                webChromeClient = WebChromeClient()
                tag = serverUrl
                loadUrl(serverUrl, headers)
            }
        },
        update = { wv ->
            if (wv.tag != serverUrl) {
                wv.tag = serverUrl
                wv.loadUrl(serverUrl, headers)
            }
        },
    )
}

@Composable
private fun SettingsTab(
    appMode: String,
    localConfig: LocalConfig,
    url: String,
    password: String,
    notifEnabled: Boolean,
    onModeChange: (String) -> Unit,
    onSaveLocalConfig: (LocalConfig) -> Unit,
    onResetBandwidth: () -> Unit,
    onSaveRemote: (String, String, Boolean) -> Unit,
) {
    val ctx = LocalContext.current
    var draftUrl by remember(url) { mutableStateOf(url) }
    var draftPw by remember(password) { mutableStateOf(password) }
    var draftNotif by remember(notifEnabled) { mutableStateOf(notifEnabled) }

    var priorityMode by remember(localConfig) { mutableStateOf(localConfig.priorityMode) }
    var priorityGames by remember(localConfig) { mutableStateOf(localConfig.priorityGames.joinToString(", ")) }
    var excludedGames by remember(localConfig) { mutableStateOf(localConfig.excludedGames.joinToString(", ")) }
    var kickScope by remember(localConfig) { mutableStateOf(localConfig.kickDropScope) }
    var simultaneous by remember(localConfig) { mutableStateOf(localConfig.simultaneousMining) }
    var autoClaim by remember(localConfig) { mutableStateOf(localConfig.autoClaim) }
    var autoPoints by remember(localConfig) { mutableStateOf(localConfig.autoClaimChannelPoints) }
    var skipUnlinked by remember(localConfig) { mutableStateOf(localConfig.skipUnlinked) }
    var includeBadges by remember(localConfig) { mutableStateOf(localConfig.includeBadgesEmotes) }
    var availDrops by remember(localConfig) { mutableStateOf(localConfig.availableDropsCheck) }
    var remindSubs by remember(localConfig) { mutableStateOf(localConfig.remindSubRewards) }

    var steamList by remember(localConfig) { mutableStateOf(localConfig.steamWatchlist.joinToString(", ")) }
    var soopList by remember(localConfig) { mutableStateOf(localConfig.soopWatchlist.joinToString(", ")) }
    var ytList by remember(localConfig) { mutableStateOf(localConfig.youtubeWatchlist.joinToString(", ")) }
    var vkList by remember(localConfig) { mutableStateOf(localConfig.vkvideoWatchlist.joinToString(", ")) }
    var biliList by remember(localConfig) { mutableStateOf(localConfig.bilibiliWatchlist.joinToString(", ")) }
    var douyuList by remember(localConfig) { mutableStateOf(localConfig.douyuWatchlist.joinToString(", ")) }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Text("Çalışma Modu", style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.Bold)
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            FilterChip(
                selected = appMode == ServerPrefs.MODE_STANDALONE,
                onClick = { onModeChange(ServerPrefs.MODE_STANDALONE) },
                label = { Text("📱 Telefonda Bağımsız") },
            )
            FilterChip(
                selected = appMode == ServerPrefs.MODE_REMOTE,
                onClick = { onModeChange(ServerPrefs.MODE_REMOTE) },
                label = { Text("🌐 Uzak Sunucu") },
            )
        }

        if (appMode == ServerPrefs.MODE_STANDALONE) {
            Text("Kampanya Önceliği", style = MaterialTheme.typography.titleSmall, fontWeight = FontWeight.Bold)
            Row(
                modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
                horizontalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                listOf(
                    "ending_soonest" to "En Yakın Biten",
                    "lowest_availability" to "En Dar Süreli",
                    "priority_only" to "Sadece Öncelikli",
                ).forEach { (k, lbl) ->
                    FilterChip(selected = priorityMode == k, onClick = { priorityMode = k }, label = { Text(lbl) })
                }
            }

            OutlinedTextField(
                value = priorityGames,
                onValueChange = { priorityGames = it },
                label = { Text("Öncelikli Oyunlar (virgülle ayırın)") },
                modifier = Modifier.fillMaxWidth(),
            )
            OutlinedTextField(
                value = excludedGames,
                onValueChange = { excludedGames = it },
                label = { Text("Hariç Tutulan Oyunlar (virgülle ayırın)") },
                modifier = Modifier.fillMaxWidth(),
            )

            Text("Kick Drop Kapsamı", style = MaterialTheme.typography.titleSmall, fontWeight = FontWeight.Bold)
            Row(
                modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
                horizontalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                listOf(
                    "all" to "Hepsi",
                    "streamers_first" to "Yayıncı Önce",
                    "streamers_only" to "Sadece Yayıncı",
                    "general_only" to "Sadece Genel",
                ).forEach { (k, lbl) ->
                    FilterChip(selected = kickScope == k, onClick = { kickScope = k }, label = { Text(lbl) })
                }
            }

            SettingToggle("Eşzamanlı Çoklu Platform Madenciliği", simultaneous) { simultaneous = it }
            SettingToggle("Ödülleri Otomatik Topla (Auto-Claim)", autoClaim) { autoClaim = it }
            SettingToggle("Twitch Kanal Puanı Bonuslarını Topla", autoPoints) { autoPoints = it }
            SettingToggle("Oyun Hesabı Bağlı Olmayanları Atla", skipUnlinked) { skipUnlinked = it }
            SettingToggle("Rozet / Emote Kampanyalarını Dahil Et", includeBadges) { includeBadges = it }
            SettingToggle("Twitch AvailableDrops Kontrolü", availDrops) { availDrops = it }
            SettingToggle("Abonelik / Hediye Ödülü Hatırlatıcısı", remindSubs) { remindSubs = it }

            Text("İzleme Listeleri (İsteğe Bağlı)", style = MaterialTheme.typography.titleSmall, fontWeight = FontWeight.Bold)
            OutlinedTextField(value = steamList, onValueChange = { steamList = it }, label = { Text("Steam ID64 / Broadcast URL") }, modifier = Modifier.fillMaxWidth())
            OutlinedTextField(value = soopList, onValueChange = { soopList = it }, label = { Text("SOOP Yayıncı ID'leri") }, modifier = Modifier.fillMaxWidth())
            OutlinedTextField(value = ytList, onValueChange = { ytList = it }, label = { Text("YouTube Kanal/Canlı URL") }, modifier = Modifier.fillMaxWidth())
            OutlinedTextField(value = vkList, onValueChange = { vkList = it }, label = { Text("VK Video Live Kanalları") }, modifier = Modifier.fillMaxWidth())
            OutlinedTextField(value = biliList, onValueChange = { biliList = it }, label = { Text("Bilibili Oda ID'leri") }, modifier = Modifier.fillMaxWidth())
            OutlinedTextField(value = douyuList, onValueChange = { douyuList = it }, label = { Text("Douyu Oda ID'leri") }, modifier = Modifier.fillMaxWidth())

            Button(
                onClick = {
                    onSaveLocalConfig(
                        localConfig.copy(
                            priorityMode = priorityMode,
                            priorityGames = parseCsvList(priorityGames),
                            excludedGames = parseCsvList(excludedGames),
                            kickDropScope = kickScope,
                            simultaneousMining = simultaneous,
                            autoClaim = autoClaim,
                            autoClaimChannelPoints = autoPoints,
                            skipUnlinked = skipUnlinked,
                            includeBadgesEmotes = includeBadges,
                            availableDropsCheck = availDrops,
                            remindSubRewards = remindSubs,
                            steamWatchlist = parseCsvList(steamList),
                            soopWatchlist = parseCsvList(soopList),
                            youtubeWatchlist = parseCsvList(ytList),
                            vkvideoWatchlist = parseCsvList(vkList),
                            bilibiliWatchlist = parseCsvList(biliList),
                            douyuWatchlist = parseCsvList(douyuList),
                        )
                    )
                },
                modifier = Modifier.fillMaxWidth(),
            ) {
                Text("Ayarları Kaydet")
            }

            OutlinedButton(
                onClick = {
                    try {
                        ctx.startActivity(Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS))
                    } catch (_: Exception) {
                    }
                },
                modifier = Modifier.fillMaxWidth(),
            ) {
                Text("Pil Optimizasyonunu Kapat (Arka Plan İçin)")
            }

            OutlinedButton(
                onClick = onResetBandwidth,
                modifier = Modifier.fillMaxWidth(),
            ) {
                Text("Kota İstatistiklerini Sıfırla")
            }

            Text(
                "Not: Facebook Gaming, Meta'nın standart HTTP isteklerini reddetmesi ve merkezi Drops API'sini kapatması nedeniyle yalnızca masaüstü (PyQt6-WebEngine) sürümünde desteklenir.",
                style = MaterialTheme.typography.bodySmall,
                color = Color(0xFF93A1B8),
            )
        } else {
            Text("Uzak Sunucu Bağlantısı", style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.Bold)
            OutlinedTextField(
                value = draftUrl,
                onValueChange = { draftUrl = it },
                label = { Text("Sunucu Adresi (PC / Raspberry Pi)") },
                placeholder = { Text("http://192.168.1.50:8765") },
                singleLine = true,
                modifier = Modifier.fillMaxWidth(),
            )
            OutlinedTextField(
                value = draftPw,
                onValueChange = { draftPw = it },
                label = { Text("Panel Şifresi (SDM_WEB_PASSWORD)") },
                visualTransformation = PasswordVisualTransformation(),
                singleLine = true,
                modifier = Modifier.fillMaxWidth(),
            )
            SettingToggle("Arka planda drop bildirimleri (15 dk)", draftNotif) { draftNotif = it }
            Button(
                onClick = { onSaveRemote(draftUrl, draftPw, draftNotif) },
                modifier = Modifier.fillMaxWidth(),
            ) {
                Text("Kaydet ve Bağlan")
            }
        }
        Spacer(Modifier.height(16.dp))
    }
}

@Composable
private fun SettingToggle(label: String, checked: Boolean, onCheckedChange: (Boolean) -> Unit) {
    Row(
        modifier = Modifier.fillMaxWidth(),
        horizontalArrangement = Arrangement.SpaceBetween,
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(label, modifier = Modifier.weight(1f), style = MaterialTheme.typography.bodyMedium)
        Switch(checked = checked, onCheckedChange = onCheckedChange)
    }
}
