package com.snaplink.app

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.ClipData
import android.content.ClipboardManager
import android.content.ContentUris
import android.content.ContentValues
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.database.ContentObserver
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.net.NetworkRequest
import android.net.Uri
import android.os.Build
import android.os.Environment
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.provider.MediaStore
import androidx.core.app.NotificationCompat
import java.io.File
import java.io.FileOutputStream
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean

class ScreenshotSyncService : Service() {

    private lateinit var prefs: PrefsStore
    private val mainHandler = Handler(Looper.getMainLooper())
    private val worker = Executors.newSingleThreadExecutor()
    private val outboxRunning = AtomicBoolean(false)
    private var outboxThread: Thread? = null
    private var observer: ContentObserver? = null
    private var networkCallback: ConnectivityManager.NetworkCallback? = null

    private val scanRunnable = Runnable {
        worker.execute { scanNewScreenshots() }
    }

    private val updateCheckRunnable = object : Runnable {
        override fun run() {
            worker.execute {
                UpdateManager.checkAndDownloadIfNeeded(applicationContext, prefs)
            }
            mainHandler.postDelayed(this, UPDATE_CHECK_INTERVAL_MS)
        }
    }

    override fun onCreate() {
        super.onCreate()
        isRunning = true
        prefs = PrefsStore(this)
        ensureNotificationChannel()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) {
            prefs.autoSyncEnabled = false
            stopForeground(STOP_FOREGROUND_REMOVE)
            stopSelf()
            return START_NOT_STICKY
        }
        if (!prefs.autoSyncEnabled) {
            stopSelf()
            return START_NOT_STICKY
        }

        if (prefs.lastSentTimestampSec == 0L) {
            // Avoid uploading old screenshots already sitting on the phone
            prefs.lastSentTimestampSec = System.currentTimeMillis() / 1000L
        }

        val notif = buildNotification("Đang chờ ảnh chụp màn hình mới...")
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
            startForeground(
                NOTIF_ID,
                notif,
                ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE
            )
        } else {
            startForeground(NOTIF_ID, notif)
        }

        registerMediaObserver()
        registerWifiReconnectCallback()
        startOutboxLoop()
        mainHandler.removeCallbacks(updateCheckRunnable)
        mainHandler.postDelayed(updateCheckRunnable, 15_000L)
        isRunning = true
        return START_STICKY
    }

    private fun registerMediaObserver() {
        if (observer != null) return
        val obs = object : ContentObserver(mainHandler) {
            override fun onChange(selfChange: Boolean, uri: Uri?) {
                super.onChange(selfChange, uri)
                mainHandler.removeCallbacks(scanRunnable)
                // Debounce so Samsung finishes flushing PNG bytes before upload
                mainHandler.postDelayed(scanRunnable, 800L)
            }
        }
        contentResolver.registerContentObserver(
            MediaStore.Images.Media.EXTERNAL_CONTENT_URI,
            true,
            obs
        )
        observer = obs
    }

    private fun registerWifiReconnectCallback() {
        if (networkCallback != null) return
        val cm = getSystemService(Context.CONNECTIVITY_SERVICE) as? ConnectivityManager ?: return
        val req = NetworkRequest.Builder()
            .addTransportType(NetworkCapabilities.TRANSPORT_WIFI)
            .build()
        val cb = object : ConnectivityManager.NetworkCallback() {
            override fun onAvailable(network: Network) {
                if (!prefs.autoSyncEnabled || prefs.token.isBlank()) return
                worker.execute {
                    val res = LanClient.tryReconnectSavedLaptop(applicationContext, prefs)
                    if (res.ok) {
                        updateNotification("Đã tự kết nối lại ${res.serverName}")
                        scanNewScreenshots()
                    }
                }
            }
        }
        try {
            cm.registerNetworkCallback(req, cb)
            networkCallback = cb
        } catch (_: Exception) {
        }
    }

    private fun scanNewScreenshots() {
        if (!prefs.autoSyncEnabled || !prefs.isPaired) return
        val sinceSec = (prefs.lastSentTimestampSec - 2L).coerceAtLeast(0L)

        val projection = mutableListOf(
            MediaStore.Images.Media._ID,
            MediaStore.Images.Media.DISPLAY_NAME,
            MediaStore.Images.Media.DATE_ADDED,
            MediaStore.Images.Media.SIZE
        )
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            projection.add(MediaStore.Images.Media.RELATIVE_PATH)
            projection.add(MediaStore.Images.Media.IS_PENDING)
        } else {
            @Suppress("DEPRECATION")
            projection.add(MediaStore.Images.Media.DATA)
        }

        val selection = "${MediaStore.Images.Media.DATE_ADDED} >= ?"
        val args = arrayOf(sinceSec.toString())
        val sort = "${MediaStore.Images.Media.DATE_ADDED} ASC"

        try {
            contentResolver.query(
                MediaStore.Images.Media.EXTERNAL_CONTENT_URI,
                projection.toTypedArray(),
                selection,
                args,
                sort
            )?.use { cursor ->
                val idCol = cursor.getColumnIndexOrThrow(MediaStore.Images.Media._ID)
                val nameCol = cursor.getColumnIndexOrThrow(MediaStore.Images.Media.DISPLAY_NAME)
                val dateCol = cursor.getColumnIndexOrThrow(MediaStore.Images.Media.DATE_ADDED)
                val sizeCol = cursor.getColumnIndexOrThrow(MediaStore.Images.Media.SIZE)
                val relCol = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                    cursor.getColumnIndex(MediaStore.Images.Media.RELATIVE_PATH)
                } else -1
                val pendingCol = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                    cursor.getColumnIndex(MediaStore.Images.Media.IS_PENDING)
                } else -1
                @Suppress("DEPRECATION")
                val dataCol = if (Build.VERSION.SDK_INT < Build.VERSION_CODES.Q) {
                    cursor.getColumnIndex(MediaStore.Images.Media.DATA)
                } else -1

                while (cursor.moveToNext()) {
                    val id = cursor.getLong(idCol)
                    val fileId = "media-$id"
                    if (prefs.hasSentId(fileId)) continue

                    val name = cursor.getString(nameCol) ?: ""
                    val dateAdded = cursor.getLong(dateCol)
                    val size = cursor.getLong(sizeCol)

                    if (pendingCol >= 0 && cursor.getInt(pendingCol) == 1) {
                        scheduleRetry()
                        continue
                    }

                    val folderPath = when {
                        relCol >= 0 -> cursor.getString(relCol) ?: ""
                        dataCol >= 0 -> cursor.getString(dataCol) ?: ""
                        else -> ""
                    }
                    if (!isScreenshot(folderPath, name)) continue

                    if (size <= 0L) {
                        scheduleRetry()
                        continue
                    }

                    val uri = ContentUris.withAppendedId(
                        MediaStore.Images.Media.EXTERNAL_CONTENT_URI,
                        id
                    )

                    val res = LanClient.uploadImage(this, prefs, uri, name, fileId)
                    if (res.ok) {
                        prefs.markSentId(fileId)
                        if (dateAdded > prefs.lastSentTimestampSec) {
                            prefs.lastSentTimestampSec = dateAdded
                        }
                        val timeStr = SimpleDateFormat("HH:mm:ss", Locale.getDefault()).format(Date())
                        val status = if (res.copied) "Ctrl+V sẵn sàng" else "đã gửi"
                        prefs.lastSentSummary = "$timeStr — $name ($status)"
                        updateNotification("Đã gửi lúc $timeStr ($status)")
                    } else {
                        // Laptop IP may have changed on DHCP — silently reconnect with saved token & retry once
                        val reconnected = LanClient.tryReconnectSavedLaptop(applicationContext, prefs)
                        if (reconnected.ok) {
                            val retryRes = LanClient.uploadImage(this, prefs, uri, name, fileId)
                            if (retryRes.ok) {
                                prefs.markSentId(fileId)
                                if (dateAdded > prefs.lastSentTimestampSec) {
                                    prefs.lastSentTimestampSec = dateAdded
                                }
                                val timeStr = SimpleDateFormat("HH:mm:ss", Locale.getDefault()).format(Date())
                                val status = if (retryRes.copied) "Ctrl+V sẵn sàng" else "đã gửi"
                                prefs.lastSentSummary = "$timeStr — $name ($status)"
                                updateNotification("Đã tự kết nối & gửi lúc $timeStr")
                                continue
                            }
                        }
                        updateNotification("Gửi thất bại: ${res.error}")
                        scheduleRetry()
                    }
                }
            }
        } catch (_: SecurityException) {
            updateNotification("Thiếu quyền đọc ảnh chụp màn hình")
        } catch (_: Exception) {
        }
    }

    private fun startOutboxLoop() {
        if (!outboxRunning.compareAndSet(false, true)) return
        outboxThread = Thread {
            while (outboxRunning.get()) {
                if (!prefs.autoSyncEnabled || !prefs.isPaired) {
                    try {
                        Thread.sleep(2000L)
                    } catch (_: InterruptedException) {
                        break
                    }
                    continue
                }
                val items = LanClient.pollOutbox(prefs, waitSec = 15)
                if (items == null) {
                    // Network error or laptop IP changed — try silent reconnect then back off briefly
                    val rec = LanClient.tryReconnectSavedLaptop(applicationContext, prefs)
                    if (!rec.ok) {
                        try {
                            Thread.sleep(3000L)
                        } catch (_: InterruptedException) {
                            break
                        }
                    }
                    continue
                }
                if (items.isEmpty()) {
                    continue
                }
                for (item in items) {
                    if (!outboxRunning.get()) break
                    val bytes = LanClient.downloadOutboxBytes(prefs, item.id) ?: continue
                    val savedUri = saveLaptopImageToGallery(bytes, item.filename)
                    if (savedUri != null) {
                        prefs.markSentId("pc-${item.id}")
                        copyUriToClipboard(savedUri)
                        showReceivedFromLaptopNotification(savedUri, item.sizeBytes)
                        val timeStr = SimpleDateFormat("HH:mm:ss", Locale.getDefault()).format(Date())
                        updateNotification("Đã nhận ảnh từ laptop lúc $timeStr")
                        LanClient.ackOutboxItem(prefs, item.id)
                    }
                }
            }
        }.apply {
            isDaemon = true
            name = "SnapLinkOutbox"
            start()
        }
    }

    private fun saveLaptopImageToGallery(bytes: ByteArray, fileName: String): Uri? {
        return try {
            val cleanName = fileName.ifBlank { "laptop_${System.currentTimeMillis()}.png" }
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                val values = ContentValues().apply {
                    put(MediaStore.Images.Media.DISPLAY_NAME, cleanName)
                    put(MediaStore.Images.Media.MIME_TYPE, "image/png")
                    put(MediaStore.Images.Media.RELATIVE_PATH, "${Environment.DIRECTORY_PICTURES}/SnapLink")
                    put(MediaStore.Images.Media.IS_PENDING, 1)
                }
                val uri = contentResolver.insert(MediaStore.Images.Media.EXTERNAL_CONTENT_URI, values)
                    ?: return null
                contentResolver.openOutputStream(uri)?.use { it.write(bytes) }
                values.clear()
                values.put(MediaStore.Images.Media.IS_PENDING, 0)
                contentResolver.update(uri, values, null, null)
                uri
            } else {
                val dir = File(
                    Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_PICTURES),
                    "SnapLink"
                ).apply { mkdirs() }
                val file = File(dir, cleanName)
                FileOutputStream(file).use { it.write(bytes) }
                val values = ContentValues().apply {
                    put(MediaStore.Images.Media.DISPLAY_NAME, cleanName)
                    put(MediaStore.Images.Media.MIME_TYPE, "image/png")
                    @Suppress("DEPRECATION")
                    put(MediaStore.Images.Media.DATA, file.absolutePath)
                }
                contentResolver.insert(MediaStore.Images.Media.EXTERNAL_CONTENT_URI, values)
            }
        } catch (_: Exception) {
            null
        }
    }

    private fun copyUriToClipboard(uri: Uri) {
        mainHandler.post {
            try {
                val cm = getSystemService(Context.CLIPBOARD_SERVICE) as? ClipboardManager ?: return@post
                cm.setPrimaryClip(ClipData.newUri(contentResolver, "SnapLink", uri))
            } catch (_: Exception) {
            }
        }
    }

    private fun showReceivedFromLaptopNotification(uri: Uri, sizeBytes: Long) {
        val nm = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val channel = NotificationChannel(
                RECEIVED_CHANNEL_ID,
                "Ảnh nhận từ laptop",
                NotificationManager.IMPORTANCE_HIGH
            )
            nm.createNotificationChannel(channel)
        }
        val viewIntent = Intent(Intent.ACTION_VIEW).apply {
            setDataAndType(uri, "image/*")
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        }
        val pi = PendingIntent.getActivity(
            this,
            uri.hashCode(),
            viewIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
        val notif = NotificationCompat.Builder(this, RECEIVED_CHANNEL_ID)
            .setSmallIcon(R.drawable.ic_stat_snaplink)
            .setContentTitle("Đã nhận ảnh từ laptop")
            .setContentText("Đã lưu vào Gallery (Pictures/SnapLink) • ${sizeBytes / 1024} KB")
            .setAutoCancel(true)
            .setContentIntent(pi)
            .build()
        nm.notify(RECEIVED_NOTIF_ID_BASE + (System.currentTimeMillis() % 1000).toInt(), notif)
    }

    private fun isScreenshot(folderPath: String, fileName: String): Boolean {
        val p = folderPath.lowercase(Locale.getDefault())
        val n = fileName.lowercase(Locale.getDefault())
        if (n.startsWith(".pending-")) return false
        if (p.contains("pictures/snaplink") || n.startsWith("laptop_")) return false
        return p.contains("screenshots") ||
            p.contains("screen_shots") ||
            n.startsWith("screenshot_") ||
            n.startsWith("screen_")
    }

    private fun scheduleRetry() {
        mainHandler.removeCallbacks(scanRunnable)
        mainHandler.postDelayed(scanRunnable, 2000L)
    }

    private fun ensureNotificationChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val nm = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
            val channel = NotificationChannel(
                CHANNEL_ID,
                getString(R.string.notif_channel_sync),
                NotificationManager.IMPORTANCE_LOW
            )
            nm.createNotificationChannel(channel)
        }
    }

    private fun buildNotification(text: String): Notification {
        val pi = PendingIntent.getActivity(
            this,
            0,
            Intent(this, MainActivity::class.java),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
        val stopIntent = Intent(this, ScreenshotSyncService::class.java).apply {
            action = ACTION_STOP
        }
        val stopPi = PendingIntent.getService(
            this,
            1,
            stopIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
        return NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(R.drawable.ic_stat_snaplink)
            .setContentTitle("SnapLink đang đồng bộ")
            .setContentText(text)
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setContentIntent(pi)
            .addAction(0, "Tắt", stopPi)
            .build()
    }

    private fun updateNotification(text: String) {
        val nm = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        nm.notify(NOTIF_ID, buildNotification(text))
    }

    override fun onDestroy() {
        isRunning = false
        outboxRunning.set(false)
        outboxThread?.interrupt()
        observer?.let {
            try {
                contentResolver.unregisterContentObserver(it)
            } catch (_: Exception) {
            }
        }
        observer = null
        networkCallback?.let {
            try {
                val cm = getSystemService(Context.CONNECTIVITY_SERVICE) as? ConnectivityManager
                cm?.unregisterNetworkCallback(it)
            } catch (_: Exception) {
            }
        }
        networkCallback = null
        mainHandler.removeCallbacksAndMessages(null)
        worker.shutdownNow()
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    companion object {
        private const val CHANNEL_ID = "snaplink_sync"
        private const val RECEIVED_CHANNEL_ID = "snaplink_received"
        private const val NOTIF_ID = 1001
        private const val RECEIVED_NOTIF_ID_BASE = 3000
        private const val ACTION_STOP = "com.snaplink.app.STOP_SYNC"
        private const val UPDATE_CHECK_INTERVAL_MS = 30 * 60 * 1000L

        @Volatile
        var isRunning: Boolean = false
            private set

        fun start(context: Context): Boolean {
            return try {
                val intent = Intent(context, ScreenshotSyncService::class.java)
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                    context.startForegroundService(intent)
                } else {
                    context.startService(intent)
                }
                true
            } catch (_: Exception) {
                false
            }
        }

        fun stop(context: Context) {
            context.stopService(Intent(context, ScreenshotSyncService::class.java))
        }
    }
}
