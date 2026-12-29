package com.streamdropminer.app.miner

import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import androidx.core.app.NotificationCompat
import com.streamdropminer.app.R
import com.streamdropminer.app.ui.MainActivity

object AppNotifier {
    const val CH_FG = "sdm_miner_fg"
    const val CH_ALERTS = "sdm_drops"

    fun ensureChannels(context: Context) {
        val mgr = context.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        if (mgr.getNotificationChannel(CH_FG) == null) {
            mgr.createNotificationChannel(
                NotificationChannel(CH_FG, "Arka Plan Madencisi", NotificationManager.IMPORTANCE_LOW).apply {
                    setShowBadge(false)
                }
            )
        }
        if (mgr.getNotificationChannel(CH_ALERTS) == null) {
            mgr.createNotificationChannel(
                NotificationChannel(CH_ALERTS, "Drop & Abonelik Bildirimleri", NotificationManager.IMPORTANCE_DEFAULT)
            )
        }
    }

    fun showAlert(context: Context, title: String, body: String, id: Int = 1001) {
        try {
            ensureChannels(context)
            val mgr = context.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
            val openIntent = Intent(context, MainActivity::class.java).apply {
                flags = Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP
            }
            val pi = PendingIntent.getActivity(
                context,
                id,
                openIntent,
                PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
            )
            val notif = NotificationCompat.Builder(context, CH_ALERTS)
                .setSmallIcon(R.mipmap.ic_launcher)
                .setContentTitle(title)
                .setContentText(body)
                .setStyle(NotificationCompat.BigTextStyle().bigText(body))
                .setAutoCancel(true)
                .setContentIntent(pi)
                .build()
            mgr.notify(id, notif)
        } catch (_: Exception) {
        }
    }
}
