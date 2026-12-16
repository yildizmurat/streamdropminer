package com.streamdropminer.app.ui

import android.annotation.SuppressLint
import android.webkit.CookieManager
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import com.streamdropminer.app.data.PlatformInfo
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
    var capturedTwitchToken by remember { mutableStateOf<String?>(null) }
    val defaultHint = if (platform.key == "youtube") {
        "Not: Google gömülü WebView girişini engelleyebilir; öyleyse tarayıcı eklentisini kullanın."
    } else {
        "Giriş yaptıktan sonra 'Oturumu Aktar'a dokunun."
    }
    var statusText by remember { mutableStateOf(defaultHint) }

    fun buildPayload(): JSONObject? {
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
            else -> {
                if (header.isBlank()) null else JSONObject().put("cookie_header", header)
            }
        }
    }

    Dialog(
        onDismissRequest = onDismiss,
        properties = DialogProperties(usePlatformDefaultWidth = false),
    ) {
        Surface(modifier = Modifier.fillMaxSize(), color = Color(0xFF0B0E14)) {
            Column(modifier = Modifier.fillMaxSize()) {
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .background(Color(0xFF151B29))
                        .padding(10.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    Column(modifier = Modifier.weight(1f)) {
                        Text(platform.displayName, style = MaterialTheme.typography.titleMedium, color = Color.White)
                        Text(statusText, style = MaterialTheme.typography.bodySmall, color = Color(0xFF93A1B8))
                    }
                    Button(onClick = {
                        val payload = buildPayload()
                        if (payload != null) {
                            onCaptured(payload)
                        } else {
                            statusText = "Oturum çerezi henüz bulunamadı. Önce giriş yapın."
                        }
                    }) {
                        Text("Oturumu Aktar")
                    }
                    OutlinedButton(onClick = onDismiss) {
                        Text("Kapat")
                    }
                }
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
                                "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Mobile Safari/537.36"
                            webViewClient = object : WebViewClient() {
                                private fun checkTwitchUrl(url: String?) {
                                    if (platform.key == "twitch" && url != null && capturedTwitchToken == null) {
                                        val m = TWITCH_TOKEN_REGEX.find(url)
                                        if (m != null) {
                                            capturedTwitchToken = m.groupValues[1]
                                            buildPayload()?.let(onCaptured)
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
            }
        }
    }
}
