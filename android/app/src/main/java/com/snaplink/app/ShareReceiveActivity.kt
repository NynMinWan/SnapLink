package com.snaplink.app

import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.widget.Toast
import androidx.appcompat.app.AppCompatActivity
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.UUID
import java.util.concurrent.Executors

class ShareReceiveActivity : AppCompatActivity() {

    private val executor = Executors.newSingleThreadExecutor()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        val prefs = PrefsStore(this)
        if (!prefs.isPaired) {
            Toast.makeText(this, "SnapLink: Hãy ghép đôi với laptop trước", Toast.LENGTH_LONG).show()
            startActivity(Intent(this, MainActivity::class.java))
            finish()
            return
        }

        val sharedText = extractSharedText(intent)
        if (!sharedText.isNullOrBlank()) {
            sendText(prefs, sharedText)
            return
        }

        val uris = extractUris(intent)
        if (uris.isEmpty()) {
            Toast.makeText(this, "SnapLink: Không tìm thấy ảnh hoặc chữ để gửi", Toast.LENGTH_SHORT).show()
            finish()
            return
        }

        Toast.makeText(this, "Đang gửi ${uris.size} ảnh sang laptop...", Toast.LENGTH_SHORT).show()
        val appCtx = applicationContext
        executor.execute {
            var okCount = 0
            var lastError = ""
            uris.forEachIndexed { idx, uri ->
                val res = LanClient.uploadImage(
                    appCtx,
                    prefs,
                    uri,
                    "share_${System.currentTimeMillis()}_$idx.png",
                    "share-${UUID.randomUUID()}"
                )
                if (res.ok) okCount++ else lastError = res.error
            }
            runOnUiThread {
                val msg = if (okCount == uris.size) {
                    if (okCount == 1) "Đã gửi — Ctrl+V trên laptop luôn!"
                    else "Đã gửi $okCount ảnh sang laptop!"
                } else {
                    "Gửi $okCount/${uris.size} ảnh ($lastError)"
                }
                Toast.makeText(appCtx, msg, Toast.LENGTH_LONG).show()
                finish()
            }
        }
    }

    private fun sendText(prefs: PrefsStore, text: String) {
        prefs.addTextHistory(text)
        val appCtx = applicationContext
        executor.execute {
            var res = LanClient.uploadText(prefs, text)
            if (!res.ok) {
                val rec = LanClient.tryReconnectSavedLaptop(appCtx, prefs)
                if (rec.ok) res = LanClient.uploadText(prefs, text)
            }
            if (res.ok) {
                val timeStr = SimpleDateFormat("HH:mm:ss", Locale.getDefault()).format(Date())
                val status = if (res.copied) "Ctrl+V sẵn sàng" else "đã gửi"
                prefs.lastSentSummary = "$timeStr — tin nhắn (${text.length} ký tự, $status)"
            }
            runOnUiThread {
                val msg = if (res.ok) "Đã gửi tin nhắn — Ctrl+V trên laptop luôn!" else "Gửi lỗi: ${res.error}"
                Toast.makeText(appCtx, msg, Toast.LENGTH_SHORT).show()
                finish()
            }
        }
    }

    private fun extractSharedText(intent: Intent?): String? {
        if (intent == null) return null
        return when (intent.action) {
            Intent.ACTION_PROCESS_TEXT -> intent.getCharSequenceExtra(Intent.EXTRA_PROCESS_TEXT)?.toString()
            Intent.ACTION_SEND -> {
                if (intent.type?.startsWith("text/") == true) {
                    intent.getStringExtra(Intent.EXTRA_TEXT)
                } else null
            }
            else -> null
        }
    }

    private fun extractUris(intent: Intent?): List<Uri> {
        if (intent == null) return emptyList()
        return when (intent.action) {
            Intent.ACTION_SEND -> {
                val uri = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                    intent.getParcelableExtra(Intent.EXTRA_STREAM, Uri::class.java)
                } else {
                    @Suppress("DEPRECATION")
                    intent.getParcelableExtra(Intent.EXTRA_STREAM)
                }
                listOfNotNull(uri)
            }
            Intent.ACTION_SEND_MULTIPLE -> {
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                    intent.getParcelableArrayListExtra(Intent.EXTRA_STREAM, Uri::class.java) ?: emptyList()
                } else {
                    @Suppress("DEPRECATION")
                    intent.getParcelableArrayListExtra(Intent.EXTRA_STREAM) ?: emptyList()
                }
            }
            else -> emptyList()
        }
    }

    override fun onDestroy() {
        executor.shutdownNow()
        super.onDestroy()
    }
}
