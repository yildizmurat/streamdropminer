package com.streamdropminer.app.miner

import com.streamdropminer.app.data.BandwidthSummary
import okhttp3.Interceptor
import okhttp3.Response
import org.json.JSONObject
import java.util.concurrent.atomic.AtomicLong
import kotlin.math.round

class BandwidthCounter(initial: JSONObject? = null) {
    private val bytesSent = AtomicLong(initial?.optLong("bytes_sent", 0L) ?: 0L)
    private val bytesReceived = AtomicLong(initial?.optLong("bytes_received", 0L) ?: 0L)
    private val requestsCount = AtomicLong(initial?.optLong("requests_count", 0L) ?: 0L)
    private val headRequestsCount = AtomicLong(initial?.optLong("head_requests_count", 0L) ?: 0L)
    private val wsMessagesCount = AtomicLong(initial?.optLong("ws_messages_count", 0L) ?: 0L)
    private val watchSeconds = AtomicLong(initial?.optLong("watch_seconds", 0L) ?: 0L)

    fun recordHttp(method: String, sent: Long, received: Long) {
        bytesSent.addAndGet(sent.coerceAtLeast(0L))
        bytesReceived.addAndGet(received.coerceAtLeast(0L))
        requestsCount.incrementAndGet()
        if (method.equals("HEAD", ignoreCase = true)) {
            headRequestsCount.incrementAndGet()
        }
    }

    fun recordWs(sent: Long = 0L, received: Long = 0L) {
        bytesSent.addAndGet(sent.coerceAtLeast(0L))
        bytesReceived.addAndGet(received.coerceAtLeast(0L))
        wsMessagesCount.incrementAndGet()
    }

    fun recordWatchSeconds(seconds: Long) {
        watchSeconds.addAndGet(seconds.coerceAtLeast(0L))
    }

    fun reset() {
        bytesSent.set(0L)
        bytesReceived.set(0L)
        requestsCount.set(0L)
        headRequestsCount.set(0L)
        wsMessagesCount.set(0L)
        watchSeconds.set(0L)
    }

    fun exportJson(): JSONObject = JSONObject()
        .put("bytes_sent", bytesSent.get())
        .put("bytes_received", bytesReceived.get())
        .put("requests_count", requestsCount.get())
        .put("head_requests_count", headRequestsCount.get())
        .put("ws_messages_count", wsMessagesCount.get())
        .put("watch_seconds", watchSeconds.get())

    fun snapshot(referenceBitrateMbps: Double = 6.0): BandwidthSummary {
        val sent = bytesSent.get()
        val recv = bytesReceived.get()
        val total = sent + recv
        val secs = watchSeconds.get()
        val videoBytes = (secs.toDouble() * (referenceBitrateMbps * 1_000_000.0 / 8.0)).toLong()
        val saved = (videoBytes - total).coerceAtLeast(0L)
        val pct = if (videoBytes > 0L) {
            round((saved.toDouble() / videoBytes.toDouble()) * 1000.0) / 10.0
        } else 0.0
        return BandwidthSummary(
            totalBytes = total,
            bytesSent = sent,
            bytesReceived = recv,
            savedBytes = saved,
            savedPercent = pct.coerceIn(0.0, 99.99),
            watchSeconds = secs,
            requestsCount = requestsCount.get(),
            headRequestsCount = headRequestsCount.get(),
            wsMessagesCount = wsMessagesCount.get(),
        )
    }

    fun interceptor(): Interceptor = Interceptor { chain ->
        val req = chain.request()
        val sentHdr = req.headers.byteCount() + req.url.toString().length + 24L
        val sentBody = try {
            req.body?.contentLength()?.coerceAtLeast(0L) ?: 0L
        } catch (_: Exception) {
            0L
        }
        val resp: Response = chain.proceed(req)
        val recvHdr = resp.headers.byteCount() + 32L
        val recvBody = if (req.method.equals("HEAD", ignoreCase = true)) {
            0L
        } else {
            resp.body?.contentLength()?.coerceAtLeast(0L) ?: 0L
        }
        recordHttp(req.method, sentHdr + sentBody, recvHdr + recvBody)
        resp
    }
}
