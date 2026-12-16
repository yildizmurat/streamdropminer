package com.streamdropminer.app.worker

import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import androidx.core.app.NotificationCompat
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.NetworkType
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import com.streamdropminer.app.R
import com.streamdropminer.app.data.ApiClient
import com.streamdropminer.app.data.ServerPrefs
import com.streamdropminer.app.ui.MainActivity
import java.util.concurrent.TimeUnit

class DropPollWorker(
    appContext: Context,
    params: WorkerParameters,
) : CoroutineWorker(appContext, params) {

    override suspend fun doWork(): Result {
        val prefs = ServerPrefs(applicationContext)
        if (!prefs.notificationsEnabled || prefs.serverUrl.isBlank()) {
            return Result.success()
        }
        return try {
            val api = ApiClient(prefs.serverUrl, prefs.apiPassword)
            val snap = api.fetchState()
            val prev = prefs.lastClaimedCount
            if (prev >= 0 && snap.claimedTotal > prev) {
                val diff = snap.claimedTotal - prev
                showNotification(
                    title = "Yeni Drop Kazanıldı!",
                    body = "Sunucunuzda $diff yeni ödül alındı. Ayrıntılar için dokunun.",
                )
            }
            prefs.lastClaimedCount = snap.claimedTotal

            val needAuth = snap.platforms.filter { it.state == "auth_required" }
            if (needAuth.isNotEmpty()) {
                val names = needAuth.joinToString(", ") { it.displayName }
                showNotification(
                    title = "Oturum Yenileme Gerekli",
                    body = "$names için tekrar giriş yapmanız gerekiyor.",
                    id = 1002,
                )
            }
            Result.success()
        } catch (_: Exception) {
            Result.retry()
        }
    }

    private fun showNotification(title: String, body: String, id: Int = 1001) {
        val mgr = applicationContext.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        val channelId = "sdm_drops"
        if (mgr.getNotificationChannel(channelId) == null) {
            mgr.createNotificationChannel(
                NotificationChannel(channelId, "Drop Bildirimleri", NotificationManager.IMPORTANCE_DEFAULT)
            )
        }
        val intent = Intent(applicationContext, MainActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP
        }
        val pi = PendingIntent.getActivity(
            applicationContext,
            0,
            intent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
        val notif = NotificationCompat.Builder(applicationContext, channelId)
            .setSmallIcon(R.mipmap.ic_launcher)
            .setContentTitle(title)
            .setContentText(body)
            .setAutoCancel(true)
            .setContentIntent(pi)
            .build()
        mgr.notify(id, notif)
    }

    companion object {
        private const val WORK_NAME = "sdm_drop_poll"

        fun schedule(context: Context, enabled: Boolean) {
            val wm = WorkManager.getInstance(context)
            if (!enabled) {
                wm.cancelUniqueWork(WORK_NAME)
                return
            }
            val req = PeriodicWorkRequestBuilder<DropPollWorker>(15, TimeUnit.MINUTES)
                .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
                .build()
            wm.enqueueUniquePeriodicWork(WORK_NAME, ExistingPeriodicWorkPolicy.UPDATE, req)
        }
    }
}
