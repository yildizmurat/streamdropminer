package com.streamdropminer.app.ui

import android.annotation.SuppressLint
import android.webkit.CookieManager
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.FilterChip
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import com.streamdropminer.app.data.PlatformInfo
import com.streamdropminer.app.miner.parseNetscapeOrJsonCookies
import org.json.JSONObject

private val TWITCH_TOKEN_REGEX = Regex("[#&]access_token=([A-Za-z0-9_\\-]+)", RegexOption.IGNORE_CASE)

@SuppressLint("SetJavaScriptEnabled")
@Composable
fun BrowserLoginDialog(
    platform: PlatformInfo,
    onDismiss: () -> Unit,
    onCaptured: (JSONObject) -> Unit,
) {
    val startUrl = platform.loginUrl ?: "https://${platform.key}.com"
    var modeTab by remember { mutableIntStateOf(if (platform.key == "youtube") 1 else 0) }
    var capturedTwitchToken by remember { mutableStateOf<String?>(null) }
    var manualInput by remember { mutableStateOf("") }
    var manualSecondary by remember { mutableStateOf("") }

    val defaultHint = when (platform.key) {
        "youtube" -> "Not: Google gömülü WebView girişini engelleyebilir; 'Token / Çerez' sekmesinden cookies.txt yapıştırabilirsiniz."
        "kick" -> "Giriş yaptıktan sonra (varsa doğrulamayı tamamlayın) 'Oturumu Aktar'a dokunun."
        else -> "Giriş yaptıktan sonra 'Oturumu Aktar'a dokunun veya 'Token / Çerez' sekmesini kullanın."
    }
    var statusText by remember { mutableStateOf(defaultHint) }

    fun payloadFromCookies(merged: Map<String, String>): JSONObject? {
        val header = merged.entries.joinToString("; ") { "${it.key}=${it.value}" }
        return when (platform.key) {
            "twitch" -> {
                val tok = capturedTwitchToken ?: merged["auth-token"] ?: return null
                JSONObject().put("token", tok).apply {
                    merged["unique_id"]?.let { put("device_id", it) }
                }
            }
            "kick" -> {
                val tok = merged["session_token"] ?: return null
                JSONObject().put("token", tok).put("cookie_header", header)
            }
            "chzzk" -> {
                val aut = merged["NID_AUT"] ?: return null
                val ses = merged["NID_SES"] ?: return null
                JSONObject().put("nid_aut", aut).put("nid_ses", ses)
            }
            "steam" -> {
                val sec = merged["steamLoginSecure"] ?: return null
                JSONObject().put("steam_login_secure", sec).put("sessionid", merged["sessionid"] ?: "")
            }
            "bilibili" -> {
                val sess = merged["SESSDATA"] ?: return null
                JSONObject()
                    .put("sessdata", sess)
                    .put("bili_jct", merged["bili_jct"] ?: "")
                    .put("dedeuserid", merged["DedeUserID"] ?: "")
                    .put("cookie_header", header)
            }
            "facebook" -> {
                if (merged["c_user"].isNullOrBlank() || merged["xs"].isNullOrBlank()) return null
                JSONObject().put("cookie_header", header)
            }
            else -> {
                if (header.isBlank()) null else JSONObject().put("cookie_header", header)
            }
        }
    }

    fun buildWebViewPayload(): JSONObject? {
        val cm = CookieManager.getInstance()
        cm.flush()
        val domains = if (platform.cookieDomains.isNotEmpty()) platform.cookieDomains else listOf(startUrl)
        val merged = linkedMapOf<String, String>()
        for (d in domains) {
            val u = if (d.startsWith("http")) d else "https://$d/"
            val raw = cm.getCookie(u) ?: continue
            for (part in raw.split(";")) {
                val idx = part.indexOf('=')
                if (idx > 0) {
                    merged[part.substring(0, idx).trim()] = part.substring(idx + 1).trim()
                }
            }
        }
        return payloadFromCookies(merged)
    }

    fun buildManualPayload(): JSONObject? {
        val raw = manualInput.trim()
        val sec = manualSecondary.trim()
        if (raw.isBlank()) return null

        val parsedCookies = parseNetscapeOrJsonCookies(raw, platform.cookieDomains)
        if (parsedCookies.isNotEmpty() && ("=" in raw || "\t" in raw || raw.startsWith("[") || raw.startsWith("{"))) {
            payloadFromCookies(parsedCookies)?.let { return it }
            val hdr = parsedCookies.entries.joinToString("; ") { "${it.key}=${it.value}" }
            if (hdr.isNotBlank() && platform.key !in setOf("twitch", "chzzk", "steam")) {
                return JSONObject().put("cookie_header", hdr)
            }
        }

        return when (platform.key) {
            "twitch" -> JSONObject().put("token", raw.removePrefix("OAuth ").removePrefix("Bearer ").trim())
            "kick" -> JSONObject().put("token", raw.removePrefix("Bearer ").trim()).apply {
                if (sec.isNotBlank()) put("cookie_header", sec)
            }
            "chzzk" -> {
                if (sec.isBlank()) return null
                JSONObject().put("nid_aut", raw).put("nid_ses", sec)
            }
            "steam" -> JSONObject().put("steam_login_secure", raw).put("sessionid", sec)
            "bilibili" -> JSONObject().put("sessdata", raw).put("bili_jct", sec)
            else -> JSONObject().put("cookie_header", raw)
        }
    }

    Dialog(
        onDismissRequest = onDismiss,
        properties = DialogProperties(usePlatformDefaultWidth = false),
    ) {
        Surface(modifier = Modifier.fillMaxSize(), color = Color(0xFF0B0E14)) {
            Column(modifier = Modifier.fillMaxSize()) {
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .background(Color(0xFF151B29))
                        .padding(10.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        Column(modifier = Modifier.weight(1f)) {
                            Text(platform.displayName, style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.Bold, color = Color.White)
                            Text(statusText, style = MaterialTheme.typography.bodySmall, color = Color(0xFF93A1B8))
                        }
                        if (modeTab == 0) {
                            Button(onClick = {
                                val payload = buildWebViewPayload()
                                if (payload != null) {
                                    onCaptured(payload)
                                } else {
                                    statusText = "Oturum çerezi henüz bulunamadı. Önce giriş yapın veya 'Token / Çerez' sekmesini kullanın."
                                }
                            }) {
                                Text("Aktar")
                            }
                        }
                        OutlinedButton(onClick = onDismiss) {
                            Text("Kapat")
                        }
                    }
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        FilterChip(
                            selected = modeTab == 0,
                            onClick = { modeTab = 0 },
                            label = { Text("Tarayıcıyla Giriş") },
                        )
                        FilterChip(
                            selected = modeTab == 1,
                            onClick = { modeTab = 1 },
                            label = { Text("Token / cookies.txt") },
                        )
                    }
                }

                if (modeTab == 0) {
                    AndroidView(
                        modifier = Modifier.weight(1f).fillMaxWidth(),
                        factory = { ctx ->
                            WebView(ctx).apply {
                                val cm = CookieManager.getInstance()
                                cm.setAcceptCookie(true)
                                cm.setAcceptThirdPartyCookies(this, true)
                                settings.javaScriptEnabled = true
                                settings.domStorageEnabled = true
                                settings.userAgentString =
                                    "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/136.0.0.0 Mobile Safari/537.36"
                                webViewClient = object : WebViewClient() {
                                    private fun checkTwitchUrl(url: String?) {
                                        if (platform.key == "twitch" && url != null && capturedTwitchToken == null) {
                                            val m = TWITCH_TOKEN_REGEX.find(url)
                                            if (m != null) {
                                                capturedTwitchToken = m.groupValues[1]
                                                buildWebViewPayload()?.let(onCaptured)
                                            }
                                        }
                                    }

                                    override fun doUpdateVisitedHistory(view: WebView?, url: String?, isReload: Boolean) {
                                        super.doUpdateVisitedHistory(view, url, isReload)
                                        checkTwitchUrl(url)
                                    }

                                    override fun onPageFinished(view: WebView?, url: String?) {
                                        super.onPageFinished(view, url)
                                        checkTwitchUrl(url)
                                    }
                                }
                                loadUrl(startUrl)
                            }
                        },
                    )
                } else {
                    Column(
                        modifier = Modifier
                            .weight(1f)
                            .fillMaxWidth()
                            .verticalScroll(rememberScrollState())
                            .padding(16.dp),
                        verticalArrangement = Arrangement.spacedBy(12.dp),
                    ) {
                        val primaryLabel = when (platform.key) {
                            "twitch" -> "Twitch OAuth Token (auth-token) veya cookies.txt"
                            "kick" -> "Kick session_token veya Cookie / cookies.txt"
                            "chzzk" -> "NID_AUT değeri veya cookies.txt"
                            "steam" -> "steamLoginSecure veya cookies.txt"
                            "bilibili" -> "SESSDATA veya Cookie / cookies.txt"
                            else -> "Cookie başlığı, Netscape cookies.txt veya JSON çerez"
                        }
                        val secondaryLabel = when (platform.key) {
                            "kick" -> "İsteğe bağlı tam Cookie başlığı (XSRF-TOKEN vb.)"
                            "chzzk" -> "NID_SES değeri (cookies.txt yapıştırdıysanız boş bırakın)"
                            "steam" -> "sessionid (isteğe bağlı)"
                            "bilibili" -> "bili_jct (isteğe bağlı)"
                            else -> null
                        }
                        Text(
                            "Masaüstü tarayıcıdan dışa aktardığınız Netscape cookies.txt, JSON çerez dizisi, Cookie: başlığı veya ham oturum token'ını buraya yapıştırabilirsiniz.",
                            style = MaterialTheme.typography.bodySmall,
                            color = Color(0xFF93A1B8),
                        )
                        OutlinedTextField(
                            value = manualInput,
                            onValueChange = { manualInput = it },
                            label = { Text(primaryLabel) },
                            minLines = 3,
                            maxLines = 8,
                            modifier = Modifier.fillMaxWidth(),
                        )
                        if (secondaryLabel != null) {
                            OutlinedTextField(
                                value = manualSecondary,
                                onValueChange = { manualSecondary = it },
                                label = { Text(secondaryLabel) },
                                singleLine = true,
                                modifier = Modifier.fillMaxWidth(),
                            )
                        }
                        Spacer(Modifier.height(4.dp))
                        Button(
                            onClick = {
                                val payload = buildManualPayload()
                                if (payload != null) {
                                    onCaptured(payload)
                                } else {
                                    statusText = "Geçerli token veya çerez bulunamadı. Gerekli alanları kontrol edin."
                                }
                            },
                            modifier = Modifier.fillMaxWidth(),
                        ) {
                            Text("Oturumu Kaydet ve Doğrula")
                        }
                    }
                }
            }
        }
    }
}
