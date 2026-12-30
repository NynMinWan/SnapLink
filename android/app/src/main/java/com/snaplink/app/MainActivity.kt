package com.snaplink.app

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.PowerManager
import android.provider.Settings
import android.view.View
import android.widget.Button
import android.widget.EditText
import android.widget.TextView
import android.widget.Toast
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.appcompat.widget.SwitchCompat
import androidx.core.content.ContextCompat
import androidx.core.view.ViewCompat
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.UUID
import java.util.concurrent.Executors

class MainActivity : AppCompatActivity() {

    private lateinit var prefs: PrefsStore
    private val executor = Executors.newSingleThreadExecutor()

    private lateinit var statusDot: View
    private lateinit var txtStatusTitle: TextView
    private lateinit var txtStatusDetail: TextView
    private lateinit var txtVersionBadge: TextView
    private lateinit var txtHeaderStatePill: TextView
    private lateinit var txtServiceState: TextView
    private lateinit var txtLastSent: TextView
    private lateinit var txtUpdateStatus: TextView
    private lateinit var edtServerAddress: EditText
    private lateinit var edtPairCode: EditText
    private lateinit var switchAutoSync: SwitchCompat
    private lateinit var btnInstallUpdate: Button
    private lateinit var btnTextHistory: Button
    private lateinit var cardPairing: View
    private lateinit var btnTogglePair: TextView
    private lateinit var avatarHalo: AvatarHaloView
    private var playedEntrance = false

    private var pendingApkFile: File? = null
    private var suppressSwitchCallback = false

    private val permissionLauncher =
        registerForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { results ->
            val mediaGranted = hasMediaPermission()
            if (mediaGranted && prefs.autoSyncEnabled && prefs.isPaired) {
                ScreenshotSyncService.start(this)
                ensureSyncServiceIfEnabled()
            } else if (!mediaGranted) {
                suppressSwitchCallback = true
                switchAutoSync.isChecked = false
                suppressSwitchCallback = false
                prefs.autoSyncEnabled = false
                Toast.makeText(
                    this,
                    "Cần cấp quyền đọc ảnh để tự bắn ảnh chụp màn hình",
                    Toast.LENGTH_LONG
                ).show()
            }
        }

    private val pickImagesLauncher =
        registerForActivityResult(ActivityResultContracts.GetMultipleContents()) { uris ->
            if (uris.isEmpty()) return@registerForActivityResult
            if (!prefs.isPaired) {
                Toast.makeText(this, "Hãy ghép đôi với laptop trước", Toast.LENGTH_SHORT).show()
                return@registerForActivityResult
            }
            sendManualImages(uris)
        }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        WindowCompat.setDecorFitsSystemWindows(window, false)
        setContentView(R.layout.activity_main)
        applySystemBarInsets()
        prefs = PrefsStore(this)

        bindViews()
        renderInitialState()
        wireActions()
        playEntranceAnimations()

        if (prefs.isPaired) {
            checkConnectionAndUpdates(silent = true)
        } else {
            checkUpdates(silent = true)
        }
    }

    private fun applySystemBarInsets() {
        val controller = WindowInsetsControllerCompat(window, window.decorView)
        controller.isAppearanceLightStatusBars = false
        controller.isAppearanceLightNavigationBars = false

        val content = findViewById<View>(R.id.rootContent)
        val baseH = (18 * resources.displayMetrics.density).toInt()
        val baseTop = (14 * resources.displayMetrics.density).toInt()
        val baseBottom = (24 * resources.displayMetrics.density).toInt()

        ViewCompat.setOnApplyWindowInsetsListener(content) { v, insets ->
            val bars = insets.getInsets(
                WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout()
            )
            val ime = insets.getInsets(WindowInsetsCompat.Type.ime())
            v.setPadding(
                baseH + bars.left,
                baseTop + bars.top,
                baseH + bars.right,
                baseBottom + maxOf(bars.bottom, ime.bottom)
            )
            insets
        }
    }

    override fun onResume() {
        super.onResume()
        txtLastSent.text = "Lần gửi gần nhất: ${prefs.lastSentSummary}"
        suppressSwitchCallback = true
        switchAutoSync.isChecked = prefs.autoSyncEnabled
        suppressSwitchCallback = false
        ensureSyncServiceIfEnabled()
        captureClipboardToHistory()
        updateTextHistoryButtonLabel()
        val pending = UpdateManager.getPendingApkFile(prefs)
        if (pending != null) {
            pendingApkFile = pending
            txtUpdateStatus.text =
                "Đã tải xong v${prefs.downloadedUpdateName} — bấm Cài bản mới!"
            btnInstallUpdate.visibility = View.VISIBLE
        }
    }

    override fun onWindowFocusChanged(hasFocus: Boolean) {
        super.onWindowFocusChanged(hasFocus)
        if (hasFocus) {
            captureClipboardToHistory()
            updateTextHistoryButtonLabel()
        }
    }

    private fun ensureSyncServiceIfEnabled() {
        if (prefs.autoSyncEnabled && prefs.isPaired) {
            if (hasMediaPermission()) {
                val started = ScreenshotSyncService.start(this)
                if (started) {
                    txtServiceState.text = "● Dịch vụ chạy nền: ĐANG CHẠY (2 chiều)"
                    txtServiceState.setTextColor(android.graphics.Color.parseColor("#4ADE80"))
                } else {
                    txtServiceState.text = "● Không bật được dịch vụ nền (kiểm tra pin/quyền)"
                    txtServiceState.setTextColor(android.graphics.Color.parseColor("#F87171"))
                }
            } else {
                txtServiceState.text = "● Thiếu quyền đọc ảnh — hãy gạt lại công tắc để cấp"
                txtServiceState.setTextColor(android.graphics.Color.parseColor("#FBBF24"))
            }
        } else {
            txtServiceState.text = "● Dịch vụ chạy nền: đang tắt"
            txtServiceState.setTextColor(android.graphics.Color.parseColor("#94A3B8"))
        }
    }

    private fun bindViews() {
        statusDot = findViewById(R.id.statusDot)
        txtStatusTitle = findViewById(R.id.txtStatusTitle)
        txtStatusDetail = findViewById(R.id.txtStatusDetail)
        txtVersionBadge = findViewById(R.id.txtVersionBadge)
        txtHeaderStatePill = findViewById(R.id.txtHeaderStatePill)
        txtServiceState = findViewById(R.id.txtServiceState)
        txtLastSent = findViewById(R.id.txtLastSent)
        txtUpdateStatus = findViewById(R.id.txtUpdateStatus)
        edtServerAddress = findViewById(R.id.edtServerAddress)
        edtPairCode = findViewById(R.id.edtPairCode)
        switchAutoSync = findViewById(R.id.switchAutoSync)
        btnInstallUpdate = findViewById(R.id.btnInstallUpdate)
        btnTextHistory = findViewById(R.id.btnTextHistory)
        cardPairing = findViewById(R.id.cardPairing)
        btnTogglePair = findViewById(R.id.btnTogglePair)
        avatarHalo = findViewById(R.id.avatarHalo)
    }

    private fun playEntranceAnimations() {
        if (playedEntrance) return
        playedEntrance = true
        avatarHalo.playEntranceAnimation()

        val root = findViewById<android.widget.LinearLayout>(R.id.rootContent)
        var delay = 60L
        for (i in 0 until root.childCount) {
            val child = root.getChildAt(i)
            if (child.visibility != View.VISIBLE) continue
            child.alpha = 0f
            child.translationY = 26f * resources.displayMetrics.density
            child.animate()
                .alpha(1f)
                .translationY(0f)
                .setStartDelay(delay)
                .setDuration(420L)
                .setInterpolator(android.view.animation.DecelerateInterpolator(2.0f))
                .start()
            delay += 55L
        }
    }

    private fun setPairingExpanded(expanded: Boolean) {
        cardPairing.visibility = if (expanded) View.VISIBLE else View.GONE
        if (prefs.isPaired) {
            btnTogglePair.visibility = View.VISIBLE
            btnTogglePair.text = if (expanded) "Thu gọn" else "Đổi laptop"
        } else {
            btnTogglePair.visibility = View.GONE
        }
    }

    private fun setConnectedPill(connected: Boolean) {
        if (connected) {
            txtHeaderStatePill.text = "● Đã kết nối"
            txtHeaderStatePill.setTextColor(android.graphics.Color.parseColor("#4ADE80"))
            txtHeaderStatePill.setBackgroundResource(R.drawable.bg_pill_status_on)
            statusDot.setBackgroundResource(R.drawable.bg_status_dot_on)
        } else {
            txtHeaderStatePill.text = "● Chưa ghép"
            txtHeaderStatePill.setTextColor(android.graphics.Color.parseColor("#FBBF24"))
            txtHeaderStatePill.setBackgroundResource(R.drawable.bg_pill_status_off)
            statusDot.setBackgroundResource(R.drawable.bg_status_dot_off)
        }
    }

    private fun renderInitialState() {
        txtVersionBadge.text = "v${BuildConfig.VERSION_NAME}"
        txtUpdateStatus.text = "Phiên bản hiện tại: v${BuildConfig.VERSION_NAME}"
        edtServerAddress.setText(prefs.serverAddressLabel())
        txtLastSent.text = "Lần gửi gần nhất: ${prefs.lastSentSummary}"

        if (prefs.isPaired) {
            txtStatusTitle.text = "Đã kết nối: ${prefs.serverName.ifBlank { prefs.serverHost }}"
            txtStatusDetail.text = "Địa chỉ: http://${prefs.serverAddressLabel()}"
            setConnectedPill(true)
            setPairingExpanded(false)
        } else {
            txtStatusTitle.text = "Chưa ghép đôi laptop"
            txtStatusDetail.text = "Mở SnapLink trên laptop cùng Wi-Fi rồi bấm Tìm laptop."
            setConnectedPill(false)
            setPairingExpanded(true)
        }

        suppressSwitchCallback = true
        switchAutoSync.isChecked = prefs.autoSyncEnabled
        suppressSwitchCallback = false
    }

    private fun wireActions() {
        findViewById<Button>(R.id.btnDiscover).setOnClickListener { runDiscovery() }
        findViewById<Button>(R.id.btnPing).setOnClickListener { checkConnectionAndUpdates(silent = false) }
        findViewById<Button>(R.id.btnPair).setOnClickListener { runPairing() }
        btnTogglePair.setOnClickListener {
            setPairingExpanded(cardPairing.visibility != View.VISIBLE)
        }
        findViewById<Button>(R.id.btnPickImages).setOnClickListener {
            pickImagesLauncher.launch("image/*")
        }
        findViewById<Button>(R.id.btnSendClipboardText).setOnClickListener {
            sendClipboardTextToLaptop()
        }
        btnTextHistory.setOnClickListener {
            showTextHistoryPicker()
        }
        findViewById<Button>(R.id.btnCheckUpdate).setOnClickListener { checkUpdates(silent = false) }
        btnInstallUpdate.setOnClickListener {
            val file = pendingApkFile ?: UpdateManager.getPendingApkFile(prefs)
            if (file != null) {
                val started = UpdateManager.promptInstall(this, file)
                if (!started) {
                    Toast.makeText(
                        this,
                        "Bật quyền 'Cài đặt ứng dụng không xác định' rồi bấm lại",
                        Toast.LENGTH_LONG
                    ).show()
                }
            }
        }
        findViewById<Button>(R.id.btnBattery).setOnClickListener { openBatterySettings() }
        findViewById<Button>(R.id.btnInstallPerm).setOnClickListener {
            UpdateManager.openInstallPermissionSettings(this)
        }
        findViewById<Button>(R.id.btnExitPhone).setOnClickListener {
            prefs.autoSyncEnabled = false
            ScreenshotSyncService.stop(this)
            Toast.makeText(this, "Đã tắt hẳn SnapLink trên điện thoại", Toast.LENGTH_SHORT).show()
            finishAndRemoveTask()
        }
        findViewById<Button>(R.id.btnShutdownLaptop).setOnClickListener {
            if (!prefs.isPaired) {
                Toast.makeText(this, "Chưa ghép đôi với laptop", Toast.LENGTH_SHORT).show()
                return@setOnClickListener
            }
            androidx.appcompat.app.AlertDialog.Builder(this)
                .setTitle("Tắt SnapLink trên laptop?")
                .setMessage("App trên laptop sẽ thoát hẳn khỏi khay hệ thống. Muốn mở lại anh bấm nút SnapLink ngoài Desktop nhé.")
                .setNegativeButton("Hủy", null)
                .setPositiveButton("Tắt laptop") { _, _ ->
                    executor.execute {
                        val ok = LanClient.shutdownLaptop(prefs)
                        runOnUiThread {
                            if (ok) {
                                setConnectedPill(false)
                                txtStatusTitle.text = "Đã tắt laptop"
                                txtStatusDetail.text = "SnapLink trên laptop đã thoát hẳn."
                                Toast.makeText(this, "Đã gửi lệnh tắt app trên laptop!", Toast.LENGTH_SHORT).show()
                            } else {
                                Toast.makeText(this, "Không gửi được lệnh tắt (kiểm tra kết nối Wi-Fi)", Toast.LENGTH_LONG).show()
                            }
                        }
                    }
                }
                .show()
        }

        switchAutoSync.setOnCheckedChangeListener { _, isChecked ->
            if (suppressSwitchCallback) return@setOnCheckedChangeListener
            if (isChecked) {
                if (!prefs.isPaired) {
                    suppressSwitchCallback = true
                    switchAutoSync.isChecked = false
                    suppressSwitchCallback = false
                    Toast.makeText(this, "Hãy ghép đôi với laptop trước", Toast.LENGTH_SHORT).show()
                    return@setOnCheckedChangeListener
                }
                prefs.autoSyncEnabled = true
                prefs.lastSentTimestampSec = System.currentTimeMillis() / 1000L
                if (hasMediaPermission() && hasNotificationPermission()) {
                    ScreenshotSyncService.start(this)
                    ensureSyncServiceIfEnabled()
                    Toast.makeText(this, "Đã bật tự đồng bộ 2 chiều", Toast.LENGTH_SHORT).show()
                } else {
                    requestRuntimePermissions()
                }
            } else {
                prefs.autoSyncEnabled = false
                ScreenshotSyncService.stop(this)
                ensureSyncServiceIfEnabled()
                Toast.makeText(this, "Đã tắt tự động gửi", Toast.LENGTH_SHORT).show()
            }
        }
    }

    private fun runDiscovery() {
        txtStatusDetail.text = "Đang tìm laptop cùng mạng Wi-Fi..."
        executor.execute {
            // If previously paired, silently reconnect without asking for the 6-digit code!
            if (prefs.token.isNotBlank()) {
                val auto = LanClient.tryReconnectSavedLaptop(applicationContext, prefs)
                if (auto.ok) {
                    runOnUiThread {
                        edtServerAddress.setText(prefs.serverAddressLabel())
                        setConnectedPill(true)
                        setPairingExpanded(false)
                        txtStatusTitle.text = "Đã kết nối: ${auto.serverName}"
                        txtStatusDetail.text = "Tự kết nối lại: http://${prefs.serverAddressLabel()}"
                        avatarHalo.pulse()
                        Toast.makeText(this, "Đã tự kết nối lại ${auto.serverName}!", Toast.LENGTH_SHORT).show()
                    }
                    checkUpdatesInternal(silent = true)
                    return@execute
                }
            }

            val found = DiscoveryClient.discover(applicationContext, timeoutMs = 2500)
            runOnUiThread {
                if (found != null) {
                    edtServerAddress.setText("${found.host}:${found.port}")
                    setPairingExpanded(true)
                    txtStatusDetail.text =
                        "Tìm thấy ${found.name} (${found.host}:${found.port}) — nhập mã 6 số lần đầu rồi bấm Ghép đôi."
                    Toast.makeText(this, "Đã tìm thấy ${found.name}!", Toast.LENGTH_SHORT).show()
                } else {
                    txtStatusDetail.text =
                        "Không tự dò thấy laptop. Hãy kiểm tra Wi-Fi/Firewall hoặc nhập IP:Port thủ công."
                }
            }
        }
    }

    private fun runPairing() {
        val parsed = LanClient.parseAddress(edtServerAddress.text.toString())
        if (parsed == null) {
            Toast.makeText(this, "Nhập đúng IP:Port của laptop", Toast.LENGTH_SHORT).show()
            return
        }
        val code = edtPairCode.text.toString().trim()
        if (code.length != 6) {
            Toast.makeText(this, "Nhập đủ mã ghép đôi 6 số trên laptop", Toast.LENGTH_SHORT).show()
            return
        }
        val (host, port) = parsed
        txtStatusDetail.text = "Đang ghép đôi với $host:$port..."
        executor.execute {
            val res = LanClient.pair(host, port, code)
            runOnUiThread {
                if (res.ok) {
                    prefs.serverHost = host
                    prefs.serverPort = port
                    prefs.serverName = res.serverName
                    if (res.serverId.isNotBlank()) prefs.serverId = res.serverId
                    prefs.token = res.token
                    edtPairCode.setText("")
                    setConnectedPill(true)
                    txtStatusTitle.text = "Đã kết nối: ${res.serverName}"
                    txtStatusDetail.text = "http://$host:$port — sẵn sàng Ctrl+V!"
                    setPairingExpanded(false)
                    avatarHalo.pulse()
                    Toast.makeText(this, "Ghép đôi thành công!", Toast.LENGTH_SHORT).show()
                    checkUpdates(silent = true)
                } else {
                    Toast.makeText(this, res.error, Toast.LENGTH_LONG).show()
                    txtStatusDetail.text = res.error
                }
            }
        }
    }

    private fun checkConnectionAndUpdates(silent: Boolean) {
        executor.execute {
            val ping = LanClient.tryReconnectSavedLaptop(applicationContext, prefs)
            runOnUiThread {
                if (ping.ok) {
                    prefs.serverName = ping.serverName
                    edtServerAddress.setText(prefs.serverAddressLabel())
                    setConnectedPill(true)
                    setPairingExpanded(false)
                    txtStatusTitle.text = "Đã kết nối: ${ping.serverName}"
                    txtStatusDetail.text = if (ping.reconnectedHost.isNotBlank()) {
                        "Tự cập nhật IP mới: http://${prefs.serverAddressLabel()}"
                    } else {
                        "http://${prefs.serverAddressLabel()} — sẵn sàng Ctrl+V"
                    }
                    if (!silent) {
                        avatarHalo.pulse()
                        Toast.makeText(this, "Kết nối tốt!", Toast.LENGTH_SHORT).show()
                    }
                } else {
                    setConnectedPill(false)
                    txtStatusDetail.text = ping.error
                    if (!silent) Toast.makeText(this, ping.error, Toast.LENGTH_SHORT).show()
                }
            }
            if (ping.ok) {
                checkUpdatesInternal(silent = true)
            }
        }
    }

    private fun checkUpdates(silent: Boolean) {
        if (!silent) txtUpdateStatus.text = "Đang kiểm tra bản mới (GitHub / laptop)..."
        executor.execute { checkUpdatesInternal(silent) }
    }

    private fun checkUpdatesInternal(silent: Boolean) {
        val result = UpdateManager.checkAndDownloadIfNeeded(applicationContext, prefs)
        runOnUiThread {
            when (result) {
                is UpdateCheckResult.UpToDate -> {
                    pendingApkFile = null
                    btnInstallUpdate.visibility = View.GONE
                    txtUpdateStatus.text = "Đang dùng bản mới nhất (v${result.currentName})"
                    if (!silent) Toast.makeText(this, "Đã là bản mới nhất!", Toast.LENGTH_SHORT).show()
                }
                is UpdateCheckResult.ReadyToInstall -> {
                    pendingApkFile = result.apkFile
                    btnInstallUpdate.visibility = View.VISIBLE
                    val extra = if (result.changelog.isNotBlank()) "\n• ${result.changelog}" else ""
                    txtUpdateStatus.text =
                        "Đã tải xong v${result.versionName} từ ${result.source} (v${BuildConfig.VERSION_NAME} → v${result.versionName})$extra"
                    if (!silent) Toast.makeText(this, "Đã tải v${result.versionName} — bấm Cài bản mới!", Toast.LENGTH_LONG).show()
                }
                is UpdateCheckResult.Error -> {
                    txtUpdateStatus.text = "Phiên bản hiện tại: v${BuildConfig.VERSION_NAME} (${result.message})"
                    if (!silent) Toast.makeText(this, result.message, Toast.LENGTH_SHORT).show()
                }
            }
        }
    }

    private fun readCurrentClipboardText(): String? {
        val cm = getSystemService(CLIPBOARD_SERVICE) as? android.content.ClipboardManager
        val clip = cm?.primaryClip
        if (clip == null || clip.itemCount == 0) return null
        return clip.getItemAt(0).coerceToText(this)?.toString()?.trim()?.ifBlank { null }
    }

    private fun captureClipboardToHistory() {
        try {
            val current = readCurrentClipboardText()
            if (!current.isNullOrBlank()) {
                prefs.addTextHistory(current)
            }
        } catch (_: Exception) {
        }
    }

    private fun updateTextHistoryButtonLabel() {
        val count = prefs.getTextHistory().size
        btnTextHistory.text = "Chọn từ lịch sử chữ đã copy ($count)"
    }

    private fun showTextHistoryPicker() {
        captureClipboardToHistory()
        val items = prefs.getTextHistory()
        updateTextHistoryButtonLabel()
        if (items.isEmpty()) {
            Toast.makeText(this, "Chưa có tin nhắn / chữ nào trong lịch sử", Toast.LENGTH_SHORT).show()
            return
        }

        val fmt = SimpleDateFormat("HH:mm dd/MM", Locale.getDefault())
        val labels = items.mapIndexed { idx, entry ->
            val preview = entry.text.replace("\r", " ").replace("\n", " ").let {
                if (it.length > 90) it.take(90) + "…" else it
            }
            val timeLabel = if (entry.timestampMs > 0L) fmt.format(Date(entry.timestampMs)) else ""
            val tag = if (idx == 0) "Mới nhất • " else ""
            "$preview\n$tag$timeLabel"
        }.toTypedArray()

        androidx.appcompat.app.AlertDialog.Builder(this)
            .setTitle("Chọn chữ gửi sang laptop (Ctrl+V)")
            .setItems(labels) { _, which ->
                val chosen = items[which].text
                sendTextToLaptop(chosen)
            }
            .setNeutralButton("Xóa lịch sử") { _, _ ->
                prefs.clearTextHistory()
                updateTextHistoryButtonLabel()
                Toast.makeText(this, "Đã xóa lịch sử chữ", Toast.LENGTH_SHORT).show()
            }
            .setNegativeButton("Đóng", null)
            .show()
    }

    private fun sendClipboardTextToLaptop() {
        if (!prefs.isPaired) {
            Toast.makeText(this, "Hãy ghép đôi với laptop trước", Toast.LENGTH_SHORT).show()
            return
        }
        val text = readCurrentClipboardText()
        if (text.isNullOrBlank()) {
            showTextHistoryPicker()
            return
        }
        prefs.addTextHistory(text)
        updateTextHistoryButtonLabel()
        sendTextToLaptop(text)
    }

    private fun sendTextToLaptop(text: String) {
        if (!prefs.isPaired) {
            Toast.makeText(this, "Hãy ghép đôi với laptop trước", Toast.LENGTH_SHORT).show()
            return
        }
        prefs.addTextHistory(text)
        updateTextHistoryButtonLabel()
        executor.execute {
            var res = LanClient.uploadText(prefs, text)
            if (!res.ok) {
                val rec = LanClient.tryReconnectSavedLaptop(applicationContext, prefs)
                if (rec.ok) res = LanClient.uploadText(prefs, text)
            }
            val timeStr = SimpleDateFormat("HH:mm:ss", Locale.getDefault()).format(Date())
            if (res.ok) {
                val status = if (res.copied) "Ctrl+V sẵn sàng" else "đã gửi"
                prefs.lastSentSummary = "$timeStr — tin nhắn (${text.length} ký tự, $status)"
            }
            runOnUiThread {
                txtLastSent.text = "Lần gửi gần nhất: ${prefs.lastSentSummary}"
                if (res.ok) {
                    avatarHalo.pulse()
                    Toast.makeText(this, "Đã gửi chữ — Ctrl+V trên laptop luôn!", Toast.LENGTH_SHORT).show()
                } else {
                    Toast.makeText(this, "Gửi lỗi: ${res.error}", Toast.LENGTH_LONG).show()
                }
            }
        }
    }

    private fun sendManualImages(uris: List<Uri>) {
        Toast.makeText(this, "Đang gửi ${uris.size} ảnh...", Toast.LENGTH_SHORT).show()
        executor.execute {
            var ok = 0
            var err = ""
            uris.forEachIndexed { idx, uri ->
                val res = LanClient.uploadImage(
                    applicationContext,
                    prefs,
                    uri,
                    "manual_${System.currentTimeMillis()}_$idx.png",
                    "manual-${UUID.randomUUID()}"
                )
                if (res.ok) ok++ else err = res.error
            }
            val timeStr = SimpleDateFormat("HH:mm:ss", Locale.getDefault()).format(Date())
            if (ok > 0) {
                prefs.lastSentSummary = "$timeStr — $ok ảnh gửi tay (Ctrl+V sẵn sàng)"
            }
            runOnUiThread {
                txtLastSent.text = "Lần gửi gần nhất: ${prefs.lastSentSummary}"
                if (ok == uris.size) {
                    avatarHalo.pulse()
                    Toast.makeText(this, "Đã gửi $ok ảnh — Ctrl+V trên laptop luôn!", Toast.LENGTH_LONG).show()
                } else {
                    Toast.makeText(this, "Gửi $ok/${uris.size}: $err", Toast.LENGTH_LONG).show()
                }
            }
        }
    }

    private fun hasMediaPermission(): Boolean {
        val perm = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            Manifest.permission.READ_MEDIA_IMAGES
        } else {
            Manifest.permission.READ_EXTERNAL_STORAGE
        }
        return ContextCompat.checkSelfPermission(this, perm) == PackageManager.PERMISSION_GRANTED
    }

    private fun hasNotificationPermission(): Boolean {
        return if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS) ==
                PackageManager.PERMISSION_GRANTED
        } else true
    }

    private fun requestRuntimePermissions() {
        val perms = mutableListOf<String>()
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            if (!hasMediaPermission()) perms.add(Manifest.permission.READ_MEDIA_IMAGES)
            if (!hasNotificationPermission()) perms.add(Manifest.permission.POST_NOTIFICATIONS)
        } else {
            if (!hasMediaPermission()) perms.add(Manifest.permission.READ_EXTERNAL_STORAGE)
        }
        if (perms.isNotEmpty()) {
            permissionLauncher.launch(perms.toTypedArray())
        }
    }

    private fun openBatterySettings() {
        val pm = getSystemService(POWER_SERVICE) as PowerManager
        try {
            if (!pm.isIgnoringBatteryOptimizations(packageName)) {
                val intent = Intent(
                    Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS,
                    Uri.parse("package:$packageName")
                )
                startActivity(intent)
            } else {
                startActivity(Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS))
            }
        } catch (_: Exception) {
            startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:$packageName")))
        }
    }

    override fun onDestroy() {
        executor.shutdownNow()
        super.onDestroy()
    }
}
