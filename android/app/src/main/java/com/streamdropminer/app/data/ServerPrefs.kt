package com.streamdropminer.app.data

import android.content.Context

class ServerPrefs(context: Context) {
    private val prefs = context.getSharedPreferences("sdm_prefs", Context.MODE_PRIVATE)

    var serverUrl: String
        get() = (prefs.getString("server_url", "http://192.168.1.50:8765") ?: "").trimEnd('/')
        set(value) = prefs.edit().putString("server_url", value.trim().trimEnd('/')).apply()

    var apiPassword: String
        get() = prefs.getString("api_password", "") ?: ""
        set(value) = prefs.edit().putString("api_password", value.trim()).apply()

    var notificationsEnabled: Boolean
        get() = prefs.getBoolean("notif_enabled", true)
        set(value) = prefs.edit().putBoolean("notif_enabled", value).apply()

    var lastClaimedCount: Int
        get() = prefs.getInt("last_claimed_count", -1)
        set(value) = prefs.edit().putInt("last_claimed_count", value).apply()
}
