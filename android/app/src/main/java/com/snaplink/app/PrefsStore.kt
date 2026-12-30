package com.snaplink.app

import android.content.Context
import android.content.SharedPreferences
import org.json.JSONArray
import org.json.JSONObject

data class TextHistoryEntry(val text: String, val timestampMs: Long)

class PrefsStore(context: Context) {
    private val prefs: SharedPreferences =
        context.applicationContext.getSharedPreferences("snaplink_prefs", Context.MODE_PRIVATE)

    var serverHost: String
        get() = prefs.getString(KEY_HOST, "") ?: ""
        set(value) = prefs.edit().putString(KEY_HOST, value.trim()).apply()

    var serverPort: Int
        get() = prefs.getInt(KEY_PORT, DEFAULT_PORT)
        set(value) = prefs.edit().putInt(KEY_PORT, value).apply()

    var serverName: String
        get() = prefs.getString(KEY_SERVER_NAME, "") ?: ""
        set(value) = prefs.edit().putString(KEY_SERVER_NAME, value).apply()

    var serverId: String
        get() = prefs.getString(KEY_SERVER_ID, "") ?: ""
        set(value) = prefs.edit().putString(KEY_SERVER_ID, value.trim()).apply()

    var token: String
        get() = prefs.getString(KEY_TOKEN, "") ?: ""
        set(value) = prefs.edit().putString(KEY_TOKEN, value.trim()).apply()

    var autoSyncEnabled: Boolean
        get() = prefs.getBoolean(KEY_AUTO_SYNC, false)
        set(value) = prefs.edit().putBoolean(KEY_AUTO_SYNC, value).apply()

    var lastSentTimestampSec: Long
        get() = prefs.getLong(KEY_LAST_SENT_SEC, 0L)
        set(value) = prefs.edit().putLong(KEY_LAST_SENT_SEC, value).apply()

    var lastSentSummary: String
        get() = prefs.getString(KEY_LAST_SENT_SUMMARY, "chưa có") ?: "chưa có"
        set(value) = prefs.edit().putString(KEY_LAST_SENT_SUMMARY, value).apply()

    var downloadedUpdateCode: Int
        get() = prefs.getInt(KEY_UPDATE_CODE, 0)
        set(value) = prefs.edit().putInt(KEY_UPDATE_CODE, value).apply()

    var downloadedUpdateName: String
        get() = prefs.getString(KEY_UPDATE_NAME, "") ?: ""
        set(value) = prefs.edit().putString(KEY_UPDATE_NAME, value).apply()

    var downloadedUpdatePath: String
        get() = prefs.getString(KEY_UPDATE_PATH, "") ?: ""
        set(value) = prefs.edit().putString(KEY_UPDATE_PATH, value).apply()

    val isPaired: Boolean
        get() = serverHost.isNotBlank() && token.isNotBlank()

    fun serverAddressLabel(): String =
        if (serverHost.isBlank()) "" else "$serverHost:$serverPort"

    fun hasSentId(id: String): Boolean = loadSentIds().contains(id)

    fun markSentId(id: String) {
        val list = loadSentIds().toMutableList()
        if (!list.contains(id)) {
            list.add(id)
            while (list.size > 100) {
                list.removeAt(0)
            }
            prefs.edit().putString(KEY_SENT_IDS, list.joinToString(",")).apply()
        }
    }

    private fun loadSentIds(): List<String> {
        val raw = prefs.getString(KEY_SENT_IDS, "") ?: ""
        if (raw.isBlank()) return emptyList()
        return raw.split(",").filter { it.isNotBlank() }
    }

    fun clearDownloadedUpdate() {
        prefs.edit()
            .remove(KEY_UPDATE_CODE)
            .remove(KEY_UPDATE_NAME)
            .remove(KEY_UPDATE_PATH)
            .apply()
    }

    fun getTextHistory(): List<TextHistoryEntry> {
        val raw = prefs.getString(KEY_TEXT_HISTORY, "[]") ?: "[]"
        return try {
            val arr = JSONArray(raw)
            buildList {
                for (i in 0 until arr.length()) {
                    val obj = arr.getJSONObject(i)
                    val t = obj.optString("text", "")
                    if (t.isNotBlank()) {
                        add(TextHistoryEntry(t, obj.optLong("ts", 0L)))
                    }
                }
            }
        } catch (_: Exception) {
            emptyList()
        }
    }

    fun addTextHistory(text: String) {
        val cleaned = text.trim()
        if (cleaned.isBlank()) return
        val capped = if (cleaned.length > 8000) cleaned.substring(0, 8000) else cleaned
        val list = getTextHistory().toMutableList()
        list.removeAll { it.text == capped }
        list.add(0, TextHistoryEntry(capped, System.currentTimeMillis()))
        while (list.size > 25) list.removeAt(list.lastIndex)
        val arr = JSONArray()
        for (item in list) {
            arr.put(JSONObject().put("text", item.text).put("ts", item.timestampMs))
        }
        prefs.edit().putString(KEY_TEXT_HISTORY, arr.toString()).apply()
    }

    fun removeTextHistory(text: String) {
        val list = getTextHistory().filterNot { it.text == text }
        val arr = JSONArray()
        for (item in list) {
            arr.put(JSONObject().put("text", item.text).put("ts", item.timestampMs))
        }
        prefs.edit().putString(KEY_TEXT_HISTORY, arr.toString()).apply()
    }

    fun clearTextHistory() {
        prefs.edit().remove(KEY_TEXT_HISTORY).apply()
    }

    companion object {
        const val DEFAULT_PORT = 48731
        const val DEFAULT_UDP_PORT = 48732

        private const val KEY_HOST = "server_host"
        private const val KEY_PORT = "server_port"
        private const val KEY_SERVER_NAME = "server_name"
        private const val KEY_SERVER_ID = "server_id"
        private const val KEY_TOKEN = "token"
        private const val KEY_AUTO_SYNC = "auto_sync"
        private const val KEY_LAST_SENT_SEC = "last_sent_sec"
        private const val KEY_LAST_SENT_SUMMARY = "last_sent_summary"
        private const val KEY_SENT_IDS = "sent_ids"
        private const val KEY_UPDATE_CODE = "update_code"
        private const val KEY_UPDATE_NAME = "update_name"
        private const val KEY_UPDATE_PATH = "update_path"
        private const val KEY_TEXT_HISTORY = "text_history"
    }
}
