package com.snaplink.app

import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.provider.Settings
import androidx.core.app.NotificationCompat
import androidx.core.content.FileProvider
import org.json.JSONObject
import java.io.BufferedInputStream
import java.io.File
import java.io.FileOutputStream
import java.net.HttpURLConnection
import java.net.URL
import java.security.MessageDigest

sealed class UpdateCheckResult {
    data class UpToDate(val currentName: String) : UpdateCheckResult()
    data class ReadyToInstall(
        val versionName: String,
        val versionCode: Int,
        val apkFile: File,
        val changelog: String,
        val source: String
    ) : UpdateCheckResult()
    data class Error(val message: String) : UpdateCheckResult()
}

private data class UpdateCandidate(
    val versionCode: Int,
    val versionName: String,
    val sha256: String,
    val changelog: String,
    val source: String,
    val downloadUrl: String?,
    val useLanAuth: Boolean
)

object UpdateManager {
    private const val CHANNEL_ID = "snaplink_updates"
    private const val NOTIF_ID = 2002
    private const val GITHUB_LATEST_API =
        "https://api.github.com/repos/NynMinWan/SnapLink/releases/latest"

    fun checkAndDownloadIfNeeded(context: Context, prefs: PrefsStore): UpdateCheckResult {
        val candidates = mutableListOf<UpdateCandidate>()
        var lastError = ""

        // 1. Check LAN laptop first if paired (great for local test builds)
        if (prefs.isPaired) {
            val lan = LanClient.checkVersion(prefs)
            if (lan.ok && lan.versionCode > 0) {
                candidates.add(
                    UpdateCandidate(
                        versionCode = lan.versionCode,
                        versionName = lan.versionName,
                        sha256 = lan.sha256,
                        changelog = lan.changelog,
                        source = "Wi-Fi laptop",
                        downloadUrl = null,
                        useLanAuth = true
                    )
                )
            } else if (lan.error.isNotBlank()) {
                lastError = lan.error
            }
        }

        // 2. Check GitHub Releases (works anywhere, for you and friends)
        val gh = checkGitHubRelease()
        if (gh != null) {
            candidates.add(gh)
        } else if (lastError.isBlank()) {
            lastError = "Chưa kiểm tra được GitHub Releases"
        }

        if (candidates.isEmpty()) {
            return UpdateCheckResult.Error(lastError.ifBlank { "Không có thông tin bản cập nhật" })
        }

        // Pick newest candidate across both sources
        val best = candidates.maxWithOrNull { a, b ->
            val byCode = a.versionCode.compareTo(b.versionCode)
            if (byCode != 0) byCode else compareSemver(a.versionName, b.versionName)
        } ?: return UpdateCheckResult.UpToDate(BuildConfig.VERSION_NAME)

        val isNewer = best.versionCode > BuildConfig.VERSION_CODE ||
            compareSemver(best.versionName, BuildConfig.VERSION_NAME) > 0

        if (!isNewer) {
            prefs.clearDownloadedUpdate()
            return UpdateCheckResult.UpToDate(BuildConfig.VERSION_NAME)
        }

        val apkFile = File(File(context.cacheDir, "updates"), "snaplink-latest.apk")
        val alreadyDownloaded =
            prefs.downloadedUpdateName == best.versionName &&
                prefs.downloadedUpdateCode == best.versionCode &&
                apkFile.exists() && apkFile.length() > 0L

        if (!alreadyDownloaded) {
            val ok = if (best.useLanAuth) {
                LanClient.downloadApk(prefs, apkFile, best.sha256)
            } else {
                best.downloadUrl != null && downloadUrlWithSha256(best.downloadUrl, apkFile, best.sha256)
            }
            if (!ok) return UpdateCheckResult.Error("Tải bản cập nhật thất bại hoặc sai checksum")
            prefs.downloadedUpdateCode = best.versionCode
            prefs.downloadedUpdateName = best.versionName
            prefs.downloadedUpdatePath = apkFile.absolutePath
            showUpdateNotification(context, best.versionName, best.source, apkFile)
        }

        return UpdateCheckResult.ReadyToInstall(
            versionName = best.versionName,
            versionCode = best.versionCode,
            apkFile = apkFile,
            changelog = best.changelog,
            source = best.source
        )
    }

    private fun checkGitHubRelease(): UpdateCandidate? {
        return try {
            val conn = (URL(GITHUB_LATEST_API).openConnection() as HttpURLConnection).apply {
                requestMethod = "GET"
                connectTimeout = 6000
                readTimeout = 10000
                setRequestProperty("Accept", "application/vnd.github+json")
                setRequestProperty("User-Agent", "SnapLink-Android/${BuildConfig.VERSION_NAME}")
            }
            if (conn.responseCode !in 200..299) return null
            val body = conn.inputStream.bufferedReader(Charsets.UTF_8).use { it.readText() }
            val json = JSONObject(body)
            val tagName = json.optString("tag_name", "").removePrefix("v").trim()
            val releaseNotes = json.optString("body", "").trim()
            val assets = json.optJSONArray("assets") ?: return null

            var apkUrl: String? = null
            var manifestUrl: String? = null
            for (i in 0 until assets.length()) {
                val asset = assets.getJSONObject(i)
                val name = asset.optString("name", "")
                val url = asset.optString("browser_download_url", "")
                if (name.endsWith(".apk", ignoreCase = true) && apkUrl == null) {
                    apkUrl = url
                } else if (name.equals("latest.json", ignoreCase = true)) {
                    manifestUrl = url
                }
            }
            if (apkUrl.isNullOrBlank()) return null

            var versionCode = 0
            var versionName = tagName.ifBlank { BuildConfig.VERSION_NAME }
            var sha256 = ""
            var changelog = releaseNotes

            if (!manifestUrl.isNullOrBlank()) {
                try {
                    val mConn = (URL(manifestUrl).openConnection() as HttpURLConnection).apply {
                        requestMethod = "GET"
                        connectTimeout = 6000
                        readTimeout = 8000
                        setRequestProperty("User-Agent", "SnapLink-Android/${BuildConfig.VERSION_NAME}")
                    }
                    if (mConn.responseCode in 200..299) {
                        val mJson = JSONObject(mConn.inputStream.bufferedReader(Charsets.UTF_8).use { it.readText() })
                        versionCode = mJson.optInt("versionCode", 0)
                        versionName = mJson.optString("versionName", versionName).ifBlank { versionName }
                        sha256 = mJson.optString("sha256", "").lowercase()
                        val mLog = mJson.optString("changelog", "")
                        if (mLog.isNotBlank()) changelog = mLog
                    }
                } catch (_: Exception) {
                }
            }

            UpdateCandidate(
                versionCode = versionCode,
                versionName = versionName,
                sha256 = sha256,
                changelog = changelog,
                source = "GitHub",
                downloadUrl = apkUrl,
                useLanAuth = false
            )
        } catch (_: Exception) {
            null
        }
    }

    private fun downloadUrlWithSha256(url: String, destFile: File, expectedSha256: String): Boolean {
        return try {
            destFile.parentFile?.mkdirs()
            val tmpFile = File(destFile.parentFile, "${destFile.name}.part")
            val conn = (URL(url).openConnection() as HttpURLConnection).apply {
                instanceFollowRedirects = true
                connectTimeout = 8000
                readTimeout = 60000
                setRequestProperty("User-Agent", "SnapLink-Android/${BuildConfig.VERSION_NAME}")
            }
            if (conn.responseCode !in 200..299) return false

            val digest = MessageDigest.getInstance("SHA-256")
            BufferedInputStream(conn.inputStream).use { input ->
                FileOutputStream(tmpFile).use { out ->
                    val buf = ByteArray(32 * 1024)
                    var read: Int
                    while (input.read(buf).also { read = it } != -1) {
                        out.write(buf, 0, read)
                        digest.update(buf, 0, read)
                    }
                    out.flush()
                }
            }
            val actualHex = digest.digest().joinToString("") { "%02x".format(it) }
            if (expectedSha256.isNotBlank() && !actualHex.equals(expectedSha256, ignoreCase = true)) {
                tmpFile.delete()
                return false
            }
            if (destFile.exists()) destFile.delete()
            tmpFile.renameTo(destFile)
        } catch (_: Exception) {
            false
        }
    }

    private fun compareSemver(a: String, b: String): Int {
        val pa = a.removePrefix("v").split(".").map { it.toIntOrNull() ?: 0 }
        val pb = b.removePrefix("v").split(".").map { it.toIntOrNull() ?: 0 }
        val len = maxOf(pa.size, pb.size)
        for (i in 0 until len) {
            val va = pa.getOrElse(i) { 0 }
            val vb = pb.getOrElse(i) { 0 }
            if (va != vb) return va.compareTo(vb)
        }
        return 0
    }

    fun getPendingApkFile(prefs: PrefsStore): File? {
        val newerByCode = prefs.downloadedUpdateCode > BuildConfig.VERSION_CODE
        val newerByName = prefs.downloadedUpdateName.isNotBlank() &&
            compareSemver(prefs.downloadedUpdateName, BuildConfig.VERSION_NAME) > 0
        if (!newerByCode && !newerByName) return null
        val path = prefs.downloadedUpdatePath
        if (path.isBlank()) return null
        val file = File(path)
        return if (file.exists() && file.length() > 0L) file else null
    }

    fun buildInstallIntent(context: Context, apkFile: File): Intent {
        val uri = FileProvider.getUriForFile(
            context,
            "${context.packageName}.fileprovider",
            apkFile
        )
        return Intent(Intent.ACTION_VIEW).apply {
            setDataAndType(uri, "application/vnd.android.package-archive")
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        }
    }

    fun promptInstall(context: Context, apkFile: File): Boolean {
        return if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O &&
            !context.packageManager.canRequestPackageInstalls()
        ) {
            openInstallPermissionSettings(context)
            false
        } else {
            context.startActivity(buildInstallIntent(context, apkFile))
            true
        }
    }

    fun openInstallPermissionSettings(context: Context) {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val intent = Intent(
                Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                Uri.parse("package:${context.packageName}")
            ).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            context.startActivity(intent)
        }
    }

    private fun showUpdateNotification(context: Context, versionName: String, source: String, apkFile: File) {
        val nm = context.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val channel = NotificationChannel(
                CHANNEL_ID,
                context.getString(R.string.notif_channel_update),
                NotificationManager.IMPORTANCE_DEFAULT
            )
            nm.createNotificationChannel(channel)
        }

        val pi = PendingIntent.getActivity(
            context,
            0,
            buildInstallIntent(context, apkFile),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )

        val notif = NotificationCompat.Builder(context, CHANNEL_ID)
            .setSmallIcon(R.drawable.ic_stat_snaplink)
            .setContentTitle("Đã tải SnapLink v$versionName ($source)")
            .setContentText("Chạm để cài đặt bản cập nhật mới")
            .setAutoCancel(true)
            .setContentIntent(pi)
            .build()
        nm.notify(NOTIF_ID, notif)
    }
}
