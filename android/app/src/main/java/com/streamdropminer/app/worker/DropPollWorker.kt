package com.streamdropminer.app.worker

import android.content.Context
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.NetworkType
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import com.streamdropminer.app.data.ApiClient
import com.streamdropminer.app.data.ServerPrefs
import com.streamdropminer.app.miner.AppNotifier
import java.util.concurrent.TimeUnit

class DropPollWorker(
    appContext: Context,
    params: WorkerParameters,
) : CoroutineWorker(appContext, params) {

    override suspend fun doWork(): Result {
        val prefs = ServerPrefs(applicationContext)
        if (prefs.appMode != ServerPrefs.MODE_REMOTE || !prefs.notificationsEnabled || prefs.serverUrl.isBlank()) {
            return Result.success()
        }
        return try {
            val api = ApiClient(prefs.serverUrl, prefs.apiPassword)
            val snap = api.fetchState()
            val prev = prefs.lastClaimedCount
            if (prev >= 0 && snap.claimedTotal > prev) {
                val diff = snap.claimedTotal - prev
                AppNotifier.showAlert(
                    context = applicationContext,
                    title = "Yeni Drop Kazanıldı!",
                    body = "Sunucunuzda $diff yeni ödül alındı. Ayrıntılar için dokunun.",
                    id = 1001,
                )
            }
            prefs.lastClaimedCount = snap.claimedTotal

            val needAuth = snap.platforms.filter { it.state == "auth_required" }
            if (needAuth.isNotEmpty()) {
                val names = needAuth.joinToString(", ") { it.displayName }
                AppNotifier.showAlert(
                    context = applicationContext,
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
