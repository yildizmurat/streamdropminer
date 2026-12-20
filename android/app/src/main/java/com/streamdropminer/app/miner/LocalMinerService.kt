package com.streamdropminer.app.miner

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import androidx.core.app.NotificationCompat
import androidx.core.app.ServiceCompat
import androidx.core.content.ContextCompat
import com.streamdropminer.app.R
import com.streamdropminer.app.data.formatBytes
import com.streamdropminer.app.ui.MainActivity
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch

class LocalMinerService : Service() {
    private val serviceScope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
    private var updateJob: Job? = null

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        AppNotifier.ensureChannels(applicationContext)
        val engine = LocalMinerEngine.getInstance(applicationContext)
        engine.onNotify = { title, body, id -> AppNotifier.showAlert(applicationContext, title, body, id) }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) {
            LocalMinerEngine.getInstance(applicationContext).stopAll()
            stopForeground(STOP_FOREGROUND_REMOVE)
            stopSelf()
            return START_NOT_STICKY
        }

        val notif = buildForegroundNotification()
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            ServiceCompat.startForeground(this, FG_NOTIF_ID, notif, ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC)
        } else {
            startForeground(FG_NOTIF_ID, notif)
        }

        if (updateJob == null || updateJob?.isActive != true) {
            updateJob = serviceScope.launch {
                val mgr = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
                while (isActive) {
                    delay(5000L)
                    val snap = LocalMinerEngine.getInstance(applicationContext).uiState.value.snapshot
                    if (!snap.anyRunning) {
                        stopForeground(STOP_FOREGROUND_REMOVE)
                        stopSelf()
                        break
                    }
                    mgr.notify(FG_NOTIF_ID, buildForegroundNotification())
                }
            }
        }
        return START_STICKY
    }

    override fun onDestroy() {
        updateJob?.cancel()
        serviceScope.cancel()
        super.onDestroy()
    }

    private fun buildForegroundNotification(): Notification {
        val snap = LocalMinerEngine.getInstance(applicationContext).uiState.value.snapshot
        val watching = snap.platforms.filter { it.watchSession != null }
        val text = if (watching.isNotEmpty()) {
            watching.joinToString(" | ") { "${it.displayName}: ${it.watchSession!!.channelName}" }
        } else if (snap.anyRunning) {
            "Uygun canlı yayın bekleniyor..."
        } else {
            "Hazır"
        }
        val sub = "${formatBytes(snap.bandwidth.totalBytes)} kullanıldı • ${formatBytes(snap.bandwidth.savedBytes)} tasarruf"

        val openIntent = Intent(this, MainActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP
        }
        val openPi = PendingIntent.getActivity(this, 0, openIntent, PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)

        val stopIntent = Intent(this, LocalMinerService::class.java).apply { action = ACTION_STOP }
        val stopPi = PendingIntent.getService(this, 1, stopIntent, PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)

        return NotificationCompat.Builder(this, AppNotifier.CH_FG)
            .setSmallIcon(R.mipmap.ic_launcher)
            .setContentTitle("streamdropminer — $sub")
            .setContentText(text)
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setContentIntent(openPi)
            .addAction(android.R.drawable.ic_media_pause, "Durdur", stopPi)
            .build()
    }

    companion object {
        private const val FG_NOTIF_ID = 2001
        private const val ACTION_STOP = "com.streamdropminer.app.ACTION_STOP_MINER"

        fun ensureRunning(context: Context) {
            val intent = Intent(context, LocalMinerService::class.java)
            try {
                ContextCompat.startForegroundService(context, intent)
            } catch (_: Exception) {
            }
        }

        fun stopIfRunning(context: Context) {
            try {
                context.stopService(Intent(context, LocalMinerService::class.java))
            } catch (_: Exception) {
            }
        }
    }
}
