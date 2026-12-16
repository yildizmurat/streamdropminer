package com.streamdropminer.app.ui

import android.Manifest
import android.annotation.SuppressLint
import android.os.Build
import android.os.Bundle
import android.webkit.CookieManager
import android.webkit.WebChromeClient
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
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
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.CardGiftcard
import androidx.compose.material.icons.filled.Dashboard
import androidx.compose.material.icons.filled.Key
import androidx.compose.material.icons.filled.Language
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.ExperimentalMaterial3Api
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
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.TopAppBarDefaults
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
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
import com.streamdropminer.app.data.PlatformInfo
import com.streamdropminer.app.data.ServerPrefs
import com.streamdropminer.app.data.ServerSnapshot
import com.streamdropminer.app.data.formatBytes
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
        val prefs = ServerPrefs(this)
        DropPollWorker.schedule(this, prefs.notificationsEnabled)
        setContent {
            MaterialTheme(colorScheme = DarkPalette) {
                StreamDropMinerApp(prefs)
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

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun StreamDropMinerApp(prefs: ServerPrefs) {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    val snackbar = remember { SnackbarHostState() }

    var serverUrl by remember { mutableStateOf(prefs.serverUrl) }
    var apiPassword by remember { mutableStateOf(prefs.apiPassword) }
    var notifEnabled by remember { mutableStateOf(prefs.notificationsEnabled) }

    var selectedTab by remember { mutableIntStateOf(0) }
    var snapshot by remember { mutableStateOf<ServerSnapshot?>(null) }
    var campaigns by remember { mutableStateOf<List<CampaignInfo>>(emptyList()) }
    var errorMsg by remember { mutableStateOf<String?>(null) }
    var loginPlatform by remember { mutableStateOf<PlatformInfo?>(null) }

    // Her istekte yeni OkHttpClient thread/connection havuzu oluşturmamak için remember ile sakla
    val apiClient = remember(serverUrl, apiPassword) { ApiClient(serverUrl, apiPassword) }
    fun client() = apiClient

    suspend fun refresh(withCampaigns: Boolean = false) {
        if (serverUrl.isBlank()) return
        try {
            snapshot = client().fetchState()
            if (withCampaigns || selectedTab == 1) {
                campaigns = client().fetchCampaigns()
            }
            errorMsg = null
        } catch (e: Exception) {
            errorMsg = e.message ?: "Bağlantı hatası"
        }
    }

    LaunchedEffect(serverUrl, apiPassword) {
        while (true) {
            refresh(withCampaigns = false)
            delay(10_000)
        }
    }

    LaunchedEffect(selectedTab) {
        if (selectedTab == 1) refresh(withCampaigns = true)
    }

    val tabs = listOf(
        "Panel" to Icons.Default.Dashboard,
        "Kampanya" to Icons.Default.CardGiftcard,
        "Hesaplar" to Icons.Default.Key,
        "Web" to Icons.Default.Language,
        "Ayarlar" to Icons.Default.Settings,
    )

    Scaffold(
        containerColor = Color(0xFF0B0E14),
        snackbarHost = { SnackbarHost(snackbar) },
        topBar = {
            TopAppBar(
                title = { Text("StreamDropMiner", fontWeight = FontWeight.Bold) },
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
                                        val path = if (snap.anyRunning) "/api/miner/stop" else "/api/miner/start"
                                        client().post(path)
                                        refresh()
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
                    IconButton(onClick = { scope.launch { refresh(withCampaigns = true) } }) {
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
                    snapshot = snapshot,
                    errorMsg = errorMsg,
                    onOpenSettings = { selectedTab = 4 },
                    onTogglePlatform = { p ->
                        scope.launch {
                            try {
                                val act = if (p.running) "stop" else "start"
                                client().post("/api/miner/${p.key}/$act")
                                refresh()
                            } catch (e: Exception) {
                                snackbar.showSnackbar(e.message ?: "Hata")
                            }
                        }
                    },
                    onConnectPlatform = { loginPlatform = it },
                )
                1 -> CampaignsTab(
                    campaigns = campaigns,
                    onWatch = { c ->
                        scope.launch {
                            try {
                                client().post(
                                    "/api/miner/${c.platform}/watch",
                                    JSONObject().put("campaign_id", c.id),
                                )
                                snackbar.showSnackbar("${c.gameName} izlemeye alındı")
                                selectedTab = 0
                                refresh()
                            } catch (e: Exception) {
                                snackbar.showSnackbar(e.message ?: "Hata")
                            }
                        }
                    },
                    onClaim = { c, rid ->
                        scope.launch {
                            try {
                                val r = client().post(
                                    "/api/rewards/claim",
                                    JSONObject()
                                        .put("platform", c.platform)
                                        .put("campaign_id", c.id)
                                        .put("reward_id", rid),
                                )
                                snackbar.showSnackbar(r.optString("message", "İşlem tamamlandı"))
                                refresh(withCampaigns = true)
                            } catch (e: Exception) {
                                snackbar.showSnackbar(e.message ?: "Hata")
                            }
                        }
                    },
                )
                2 -> AccountsTab(
                    platforms = snapshot?.platforms.orEmpty(),
                    onLogin = { loginPlatform = it },
                    onLogout = { p ->
                        scope.launch {
                            try {
                                client().post("/api/auth/${p.key}/logout")
                                snackbar.showSnackbar("${p.displayName} çıkışı yapıldı")
                                refresh()
                            } catch (e: Exception) {
                                snackbar.showSnackbar(e.message ?: "Hata")
                            }
                        }
                    },
                )
                3 -> FullWebTab(serverUrl = serverUrl, apiPassword = apiPassword)
                4 -> SettingsTab(
                    url = serverUrl,
                    password = apiPassword,
                    notifEnabled = notifEnabled,
                    onSave = { newUrl, newPw, newNotif ->
                        serverUrl = newUrl.trim().trimEnd('/')
                        apiPassword = newPw.trim()
                        notifEnabled = newNotif
                        prefs.serverUrl = serverUrl
                        prefs.apiPassword = apiPassword
                        prefs.notificationsEnabled = newNotif
                        DropPollWorker.schedule(ctx, newNotif)
                        scope.launch {
                            refresh(withCampaigns = true)
                            snackbar.showSnackbar("Kaydedildi")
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
                        val res = client().sendPlatformCredentials(plat.key, payload)
                        val user = res.optJSONObject("account")?.optString("username").orEmpty()
                        snackbar.showSnackbar("${plat.displayName} bağlandı: $user")
                        refresh(withCampaigns = true)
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
    snapshot: ServerSnapshot?,
    errorMsg: String?,
    onOpenSettings: () -> Unit,
    onTogglePlatform: (PlatformInfo) -> Unit,
    onConnectPlatform: (PlatformInfo) -> Unit,
) {
    LazyColumn(
        contentPadding = PaddingValues(14.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        if (errorMsg != null) {
            item {
                Card(colors = CardDefaults.cardColors(containerColor = Color(0xFF2B161B))) {
                    Column(Modifier.padding(14.dp)) {
                        Text("Sunucuya bağlanılamadı", fontWeight = FontWeight.Bold, color = Color(0xFFFCA5A5))
                        Text(errorMsg, color = Color(0xFFFECACA), style = MaterialTheme.typography.bodySmall)
                        Spacer(Modifier.height(8.dp))
                        OutlinedButton(onClick = onOpenSettings) { Text("Sunucu Adresini Ayarla") }
                    }
                }
            }
        }
        if (snapshot != null) {
            item {
                val bw = snapshot.bandwidth
                Card(colors = CardDefaults.cardColors(containerColor = Color(0xFF151B29))) {
                    Row(
                        modifier = Modifier.fillMaxWidth().padding(14.dp),
                        horizontalArrangement = Arrangement.SpaceBetween,
                    ) {
                        KpiBlock("Kullanılan", formatBytes(bw.totalBytes))
                        KpiBlock("Tasarruf", formatBytes(bw.savedBytes))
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
                                color = Color(0xFF93A1B8),
                            )
                        }
                        val ws = p.watchSession
                        if (ws != null) {
                            Text("${ws.gameName} • ${ws.channelName}", fontWeight = FontWeight.SemiBold)
                            if (ws.activeRewardName.isNotBlank()) {
                                Text(ws.activeRewardName, style = MaterialTheme.typography.bodySmall, color = Color(0xFF93A1B8))
                            }
                            Text(
                                "${ws.modeLabel} • Sinyal: ${ws.heartbeatsSent}",
                                style = MaterialTheme.typography.labelSmall,
                                color = Color(0xFF66758F),
                            )
                        } else {
                            Text(p.statusMessage, style = MaterialTheme.typography.bodySmall, color = Color(0xFF93A1B8))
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
        Text(value, style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.Bold, color = Color.White)
    }
}

@Composable
private fun CampaignsTab(
    campaigns: List<CampaignInfo>,
    onWatch: (CampaignInfo) -> Unit,
    onClaim: (CampaignInfo, String) -> Unit,
) {
    val active = campaigns.filter { it.status == "active" && !it.isFinished }
    LazyColumn(contentPadding = PaddingValues(14.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        if (active.isEmpty()) {
            item {
                Text(
                    "Aktif kampanya bulunamadı. Hesaplarınızı bağlayıp yenileyin.",
                    color = Color(0xFF93A1B8),
                    modifier = Modifier.padding(16.dp),
                )
            }
        }
        items(active, key = { "${it.platform}-${it.id}" }) { c ->
            Card(colors = CardDefaults.cardColors(containerColor = Color(0xFF151B29))) {
                Column(Modifier.fillMaxWidth().padding(14.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                        Text(c.platform.uppercase(), style = MaterialTheme.typography.labelSmall, color = Color(0xFF38BDF8))
                        if (!c.isAccountLinked) {
                            Text("Hesap bağlı değil", style = MaterialTheme.typography.labelSmall, color = Color(0xFFFCD34D))
                        }
                    }
                    Text(c.gameName, fontWeight = FontWeight.Bold)
                    Text(c.name, style = MaterialTheme.typography.bodySmall, color = Color(0xFF93A1B8))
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
                    Button(onClick = { onWatch(c) }, modifier = Modifier.fillMaxWidth()) {
                        Text("Bu Kampanyayı İzle")
                    }
                }
            }
        }
    }
}

@Composable
private fun AccountsTab(
    platforms: List<PlatformInfo>,
    onLogin: (PlatformInfo) -> Unit,
    onLogout: (PlatformInfo) -> Unit,
) {
    LazyColumn(contentPadding = PaddingValues(14.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        items(platforms, key = { it.key }) { p ->
            Card(colors = CardDefaults.cardColors(containerColor = Color(0xFF151B29))) {
                Column(Modifier.fillMaxWidth().padding(14.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                        Text(p.displayName, fontWeight = FontWeight.Bold, color = parseHexColor(p.accentHex))
                        Text(if (p.authenticated) "Bağlı" else "Bağlı değil", style = MaterialTheme.typography.labelSmall, color = Color(0xFF93A1B8))
                    }
                    if (p.tagline.isNotBlank()) {
                        Text(p.tagline, style = MaterialTheme.typography.bodySmall, color = Color(0xFF93A1B8))
                    }
                    if (p.username != null) {
                        Text("Hesap: ${p.username}", style = MaterialTheme.typography.bodySmall)
                    }
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        Button(onClick = { onLogin(p) }) {
                            Text("Telefonla Giriş Yap & Aktar")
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
    url: String,
    password: String,
    notifEnabled: Boolean,
    onSave: (String, String, Boolean) -> Unit,
) {
    var draftUrl by remember(url) { mutableStateOf(url) }
    var draftPw by remember(password) { mutableStateOf(password) }
    var draftNotif by remember(notifEnabled) { mutableStateOf(notifEnabled) }

    Column(
        modifier = Modifier.fillMaxSize().padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Text("Sunucu Bağlantısı", style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.Bold)
        OutlinedTextField(
            value = draftUrl,
            onValueChange = { draftUrl = it },
            label = { Text("Sunucu Adresi (PC / Raspberry Pi / Termux)") },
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
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text("Arka planda drop bildirimleri (15 dk)")
            Switch(checked = draftNotif, onCheckedChange = { draftNotif = it })
        }
        Button(
            onClick = { onSave(draftUrl, draftPw, draftNotif) },
            modifier = Modifier.fillMaxWidth(),
        ) {
            Text("Kaydet ve Bağlan")
        }
        Spacer(Modifier.height(8.dp))
        Text(
            "İpucu: Sunucuyu doğrudan telefonda (PC/Pi olmadan) çalıştırmak isterseniz Termux'ta deploy/install-termux.sh betiğini çalıştırıp adres olarak http://127.0.0.1:8765 girebilirsiniz.",
            style = MaterialTheme.typography.bodySmall,
            color = Color(0xFF93A1B8),
        )
    }
}
