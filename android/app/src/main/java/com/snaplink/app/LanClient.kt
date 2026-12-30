package com.snaplink.app

import android.content.Context
import android.net.Uri
import android.os.Build
import org.json.JSONObject
import java.io.BufferedInputStream
import java.io.BufferedOutputStream
import java.io.File
import java.io.FileOutputStream
import java.net.HttpURLConnection
import java.net.URL
import java.security.MessageDigest
import java.util.UUID

data class PairResult(val ok: Boolean, val token: String = "", val serverName: String = "", val serverId: String = "", val error: String = "")
data class PingResult(val ok: Boolean, val serverName: String = "", val serverId: String = "", val reconnectedHost: String = "", val reconnectedPort: Int = 0, val unauthorized: Boolean = false, val error: String = "")
data class OutboxItem(val id: String, val filename: String, val sizeBytes: Long)
data class UploadResult(val ok: Boolean, val copied: Boolean = false, val duplicate: Boolean = false, val error: String = "")
data class VersionInfo(
    val ok: Boolean,
    val versionCode: Int = 0,
    val versionName: String = "",
    val fileName: String = "",
    val sha256: String = "",
    val sizeBytes: Long = 0L,
    val changelog: String = "",
    val error: String = ""
)

object LanClient {
    private const val CONNECT_TIMEOUT_MS = 5000
    private const val READ_TIMEOUT_MS = 15000

    private fun baseUrl(host: String, port: Int): String = "http://$host:$port"

    fun parseAddress(input: String, defaultPort: Int = PrefsStore.DEFAULT_PORT): Pair<String, Int>? {
        val cleaned = input.trim()
            .removePrefix("http://")
            .removePrefix("https://")
            .trimEnd('/')
        if (cleaned.isBlank()) return null
        val parts = cleaned.split(":")
        val host = parts[0].trim()
        if (host.isBlank()) return null
        val port = if (parts.size >= 2) parts[1].toIntOrNull() ?: defaultPort else defaultPort
        if (port !in 1..65535) return null
        return host to port
    }

    fun pair(host: String, port: Int, pairCode: String): PairResult {
        return try {
            val conn = (URL("${baseUrl(host, port)}/api/pair").openConnection() as HttpURLConnection).apply {
                requestMethod = "POST"
                connectTimeout = CONNECT_TIMEOUT_MS
                readTimeout = READ_TIMEOUT_MS
                doOutput = true
                setRequestProperty("Content-Type", "application/json; charset=utf-8")
            }
            val body = JSONObject()
                .put("pairCode", pairCode.trim())
                .put("deviceName", "${Build.MANUFACTURER} ${Build.MODEL}")
                .toString()
                .toByteArray(Charsets.UTF_8)
            conn.outputStream.use { it.write(body) }

            val code = conn.responseCode
            val stream = if (code in 200..299) conn.inputStream else conn.errorStream
            val text = stream?.bufferedReader(Charsets.UTF_8)?.use { it.readText() } ?: "{}"
            val json = JSONObject(text)
            if (code in 200..299 && json.optBoolean("ok")) {
                PairResult(
                    ok = true,
                    token = json.optString("token"),
                    serverName = json.optString("serverName", host),
                    serverId = json.optString("serverId", "")
                )
            } else {
                val err = if (code == 403) "Sai mã ghép đôi 6 số" else "Lỗi ghép đôi ($code)"
                PairResult(ok = false, error = err)
            }
        } catch (e: Exception) {
            PairResult(ok = false, error = "Không kết nối được laptop: ${e.message}")
        }
    }

    fun ping(prefs: PrefsStore): PingResult {
        if (!prefs.isPaired) return PingResult(false, error = "Chưa ghép đôi")
        return pingHost(prefs.serverHost, prefs.serverPort, prefs.token, prefs.serverName)
    }

    fun pingHost(host: String, port: Int, token: String, fallbackName: String = host): PingResult {
        return try {
            val conn = (URL("${baseUrl(host, port)}/api/ping")
                .openConnection() as HttpURLConnection).apply {
                requestMethod = "GET"
                connectTimeout = 3500
                readTimeout = 4000
                setRequestProperty("X-SnapLink-Token", token)
            }
            val code = conn.responseCode
            val stream = if (code in 200..299) conn.inputStream else conn.errorStream
            val text = stream?.bufferedReader(Charsets.UTF_8)?.use { it.readText() } ?: "{}"
            if (code == 401) {
                PingResult(false, unauthorized = true, error = "Token hết hạn — hãy ghép đôi lại")
            } else if (code in 200..299) {
                val json = JSONObject(text)
                PingResult(
                    ok = true,
                    serverName = json.optString("name", fallbackName),
                    serverId = json.optString("serverId", "")
                )
            } else {
                PingResult(false, error = "HTTP $code")
            }
        } catch (_: Exception) {
            PingResult(false, error = "Không thấy laptop")
        }
    }

    /**
     * Silently reconnects to a previously paired laptop on the same Wi-Fi without asking for
     * the 6-digit pair code again — even if DHCP assigned the laptop a brand-new IP address.
     */
    fun tryReconnectSavedLaptop(context: Context, prefs: PrefsStore): PingResult {
        if (prefs.token.isBlank()) return PingResult(false, error = "Chưa ghép đôi")

        // 1. Fast path: saved host:port still answers our saved token
        if (prefs.serverHost.isNotBlank()) {
            val direct = ping(prefs)
            if (direct.ok) {
                if (direct.serverId.isNotBlank()) prefs.serverId = direct.serverId
                if (direct.serverName.isNotBlank()) prefs.serverName = direct.serverName
                return direct
            }
            if (direct.unauthorized) return direct
        }

        // 2. Fallback: laptop IP changed on Wi-Fi — broadcast UDP and test saved token silently
        val servers = DiscoveryClient.discoverAll(context, timeoutMs = 2200, stopOnFirst = false)
        val ordered = servers.sortedByDescending { candidate ->
            when {
                prefs.serverId.isNotBlank() && candidate.serverId == prefs.serverId -> 2
                prefs.serverName.isNotBlank() && candidate.name.equals(prefs.serverName, ignoreCase = true) -> 1
                else -> 0
            }
        }
        for (candidate in ordered) {
            val p = pingHost(candidate.host, candidate.port, prefs.token, candidate.name)
            if (p.ok) {
                prefs.serverHost = candidate.host
                prefs.serverPort = candidate.port
                prefs.serverName = p.serverName
                if (p.serverId.isNotBlank()) prefs.serverId = p.serverId
                return p.copy(reconnectedHost = candidate.host, reconnectedPort = candidate.port)
            }
        }
        return PingResult(false, error = "Chưa thấy laptop đã ghép cùng Wi-Fi")
    }

    fun uploadText(prefs: PrefsStore, text: String): UploadResult {
        if (!prefs.isPaired) return UploadResult(false, error = "Chưa ghép đôi laptop")
        if (text.isBlank()) return UploadResult(false, error = "Không có chữ để gửi")
        return try {
            val conn = (URL("${baseUrl(prefs.serverHost, prefs.serverPort)}/api/upload-text")
                .openConnection() as HttpURLConnection).apply {
                requestMethod = "POST"
                connectTimeout = CONNECT_TIMEOUT_MS
                readTimeout = READ_TIMEOUT_MS
                doOutput = true
                setRequestProperty("X-SnapLink-Token", prefs.token)
                setRequestProperty("Content-Type", "application/json; charset=utf-8")
            }
            val body = JSONObject().put("text", text).toString().toByteArray(Charsets.UTF_8)
            conn.outputStream.use { it.write(body) }

            val code = conn.responseCode
            val stream = if (code in 200..299) conn.inputStream else conn.errorStream
            val respText = stream?.bufferedReader(Charsets.UTF_8)?.use { it.readText() } ?: "{}"
            if (code in 200..299) {
                val json = JSONObject(respText)
                UploadResult(ok = json.optBoolean("ok"), copied = json.optBoolean("copied"))
            } else if (code == 401) {
                UploadResult(false, error = "Token hết hạn — hãy ghép đôi lại")
            } else {
                UploadResult(false, error = "Gửi lỗi ($code)")
            }
        } catch (e: Exception) {
            UploadResult(false, error = e.message ?: "Lỗi mạng")
        }
    }

    fun uploadImage(
        context: Context,
        prefs: PrefsStore,
        uri: Uri,
        fileName: String,
        fileId: String
    ): UploadResult {
        if (!prefs.isPaired) return UploadResult(false, error = "Chưa ghép đôi laptop")
        val boundary = "----SnapLink${UUID.randomUUID().toString().replace("-", "")}"
        val mime = context.contentResolver.getType(uri) ?: "image/png"
        val safeName = fileName.ifBlank { "screenshot.png" }.replace("\"", "")

        return try {
            val conn = (URL("${baseUrl(prefs.serverHost, prefs.serverPort)}/api/upload")
                .openConnection() as HttpURLConnection).apply {
                requestMethod = "POST"
                connectTimeout = CONNECT_TIMEOUT_MS
                readTimeout = 30000
                doOutput = true
                setChunkedStreamingMode(64 * 1024)
                setRequestProperty("X-SnapLink-Token", prefs.token)
                setRequestProperty("X-File-Id", fileId)
                setRequestProperty("Content-Type", "multipart/form-data; boundary=$boundary")
            }

            BufferedOutputStream(conn.outputStream).use { out ->
                val header = buildString {
                    append("--$boundary\r\n")
                    append("Content-Disposition: form-data; name=\"file\"; filename=\"$safeName\"\r\n")
                    append("Content-Type: $mime\r\n\r\n")
                }.toByteArray(Charsets.UTF_8)
                out.write(header)

                val input = context.contentResolver.openInputStream(uri)
                    ?: return UploadResult(false, error = "Không đọc được file ảnh")
                input.use { stream ->
                    val buf = ByteArray(32 * 1024)
                    var read: Int
                    while (stream.read(buf).also { read = it } != -1) {
                        out.write(buf, 0, read)
                    }
                }
                out.write("\r\n--$boundary--\r\n".toByteArray(Charsets.UTF_8))
                out.flush()
            }

            val code = conn.responseCode
            val stream = if (code in 200..299) conn.inputStream else conn.errorStream
            val text = stream?.bufferedReader(Charsets.UTF_8)?.use { it.readText() } ?: "{}"
            if (code in 200..299) {
                val json = JSONObject(text)
                UploadResult(
                    ok = json.optBoolean("ok"),
                    copied = json.optBoolean("copied"),
                    duplicate = json.optBoolean("duplicate")
                )
            } else if (code == 401) {
                UploadResult(false, error = "Token không hợp lệ — hãy ghép đôi lại")
            } else {
                UploadResult(false, error = "Gửi lỗi ($code)")
            }
        } catch (e: Exception) {
            UploadResult(false, error = e.message ?: "Lỗi mạng")
        }
    }

    fun pollOutbox(prefs: PrefsStore, waitSec: Int = 15): List<OutboxItem>? {
        if (!prefs.isPaired) return null
        return try {
            val conn = (URL("${baseUrl(prefs.serverHost, prefs.serverPort)}/api/outbox?wait=$waitSec")
                .openConnection() as HttpURLConnection).apply {
                requestMethod = "GET"
                connectTimeout = CONNECT_TIMEOUT_MS
                readTimeout = (waitSec + 8) * 1000
                setRequestProperty("X-SnapLink-Token", prefs.token)
            }
            if (conn.responseCode !in 200..299) return null
            val text = conn.inputStream.bufferedReader(Charsets.UTF_8).use { it.readText() }
            val arr = JSONObject(text).optJSONArray("items") ?: return emptyList()
            buildList {
                for (i in 0 until arr.length()) {
                    val o = arr.getJSONObject(i)
                    add(
                        OutboxItem(
                            id = o.optString("id"),
                            filename = o.optString("filename", "laptop.png"),
                            sizeBytes = o.optLong("sizeBytes", 0L)
                        )
                    )
                }
            }
        } catch (_: Exception) {
            null
        }
    }

    fun downloadOutboxBytes(prefs: PrefsStore, itemId: String): ByteArray? {
        if (!prefs.isPaired) return null
        return try {
            val conn = (URL("${baseUrl(prefs.serverHost, prefs.serverPort)}/api/outbox/$itemId")
                .openConnection() as HttpURLConnection).apply {
                requestMethod = "GET"
                connectTimeout = CONNECT_TIMEOUT_MS
                readTimeout = 30000
                setRequestProperty("X-SnapLink-Token", prefs.token)
            }
            if (conn.responseCode !in 200..299) return null
            conn.inputStream.use { it.readBytes() }
        } catch (_: Exception) {
            null
        }
    }

    fun ackOutboxItem(prefs: PrefsStore, itemId: String): Boolean {
        if (!prefs.isPaired) return false
        return try {
            val conn = (URL("${baseUrl(prefs.serverHost, prefs.serverPort)}/api/outbox/$itemId/ack")
                .openConnection() as HttpURLConnection).apply {
                requestMethod = "POST"
                connectTimeout = CONNECT_TIMEOUT_MS
                readTimeout = 5000
                setRequestProperty("X-SnapLink-Token", prefs.token)
            }
            conn.responseCode in 200..299
        } catch (_: Exception) {
            false
        }
    }

    fun shutdownLaptop(prefs: PrefsStore): Boolean {
        if (!prefs.isPaired) return false
        return try {
            val conn = (URL("${baseUrl(prefs.serverHost, prefs.serverPort)}/api/shutdown")
                .openConnection() as HttpURLConnection).apply {
                requestMethod = "POST"
                connectTimeout = CONNECT_TIMEOUT_MS
                readTimeout = 5000
                setRequestProperty("X-SnapLink-Token", prefs.token)
            }
            conn.responseCode in 200..299
        } catch (_: Exception) {
            false
        }
    }

    fun checkVersion(prefs: PrefsStore): VersionInfo {
        if (!prefs.isPaired) return VersionInfo(false, error = "Chưa ghép đôi")
        return try {
            val conn = (URL("${baseUrl(prefs.serverHost, prefs.serverPort)}/api/version")
                .openConnection() as HttpURLConnection).apply {
                requestMethod = "GET"
                connectTimeout = CONNECT_TIMEOUT_MS
                readTimeout = READ_TIMEOUT_MS
                setRequestProperty("X-SnapLink-Token", prefs.token)
            }
            val code = conn.responseCode
            val stream = if (code in 200..299) conn.inputStream else conn.errorStream
            val text = stream?.bufferedReader(Charsets.UTF_8)?.use { it.readText() } ?: "{}"
            if (code == 404) {
                VersionInfo(false, error = "Laptop chưa có bản APK phát hành")
            } else if (code in 200..299) {
                val json = JSONObject(text)
                VersionInfo(
                    ok = true,
                    versionCode = json.optInt("versionCode", 0),
                    versionName = json.optString("versionName", ""),
                    fileName = json.optString("fileName", ""),
                    sha256 = json.optString("sha256", "").lowercase(),
                    sizeBytes = json.optLong("sizeBytes", 0L),
                    changelog = json.optString("changelog", "")
                )
            } else {
                VersionInfo(false, error = "HTTP $code")
            }
        } catch (e: Exception) {
            VersionInfo(false, error = "Không kiểm tra được bản cập nhật")
        }
    }

    fun downloadApk(prefs: PrefsStore, destFile: File, expectedSha256: String): Boolean {
        return try {
            destFile.parentFile?.mkdirs()
            val tmpFile = File(destFile.parentFile, "${destFile.name}.part")
            val conn = (URL("${baseUrl(prefs.serverHost, prefs.serverPort)}/api/apk/latest")
                .openConnection() as HttpURLConnection).apply {
                requestMethod = "GET"
                connectTimeout = CONNECT_TIMEOUT_MS
                readTimeout = 60000
                setRequestProperty("X-SnapLink-Token", prefs.token)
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
}
