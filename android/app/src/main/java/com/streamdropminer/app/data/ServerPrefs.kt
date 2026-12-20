package com.streamdropminer.app.data

import android.content.Context

const val MODE_STANDALONE = "standalone"
const val MODE_REMOTE = "remote"

fun normalizeServerUrl(raw: String): String {
    val trimmed = raw.trim().trimEnd('/')
    if (trimmed.isBlank()) return ""
    return if (trimmed.startsWith("http://", ignoreCase = true) || trimmed.startsWith("https://", ignoreCase = true)) {
        trimmed
    } else {
        "http://$trimmed"
    }
}

class ServerPrefs(context: Context) {
    private val prefs = context.getSharedPreferences("sdm_prefs", Context.MODE_PRIVATE)

    var appMode: String
        get() = prefs.getString("app_mode", MODE_STANDALONE) ?: MODE_STANDALONE
        set(value) = prefs.edit().putString("app_mode", if (value == MODE_REMOTE) MODE_REMOTE else MODE_STANDALONE).apply()

    var serverUrl: String
        get() = normalizeServerUrl(prefs.getString("server_url", "") ?: "")
        set(value) = prefs.edit().putString("server_url", normalizeServerUrl(value)).apply()

    var apiPassword: String
        get() = prefs.getString("api_password", "") ?: ""
        set(value) = prefs.edit().putString("api_password", value.trim()).apply()

    var notificationsEnabled: Boolean
        get() = prefs.getBoolean("notif_enabled", true)
        set(value) = prefs.edit().putBoolean("notif_enabled", value).apply()

    var lastClaimedCount: Int
        get() = prefs.getInt("last_claimed_count", -1)
        set(value) = prefs.edit().putInt("last_claimed_count", value).apply()

    companion object {
        const val MODE_STANDALONE = com.streamdropminer.app.data.MODE_STANDALONE
        const val MODE_REMOTE = com.streamdropminer.app.data.MODE_REMOTE
    }
}
