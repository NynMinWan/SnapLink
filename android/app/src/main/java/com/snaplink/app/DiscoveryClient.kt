package com.snaplink.app

import android.content.Context
import android.net.wifi.WifiManager
import org.json.JSONObject
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetAddress
import java.net.NetworkInterface
import java.net.SocketTimeoutException

data class DiscoveredServer(
    val host: String,
    val port: Int,
    val name: String,
    val serverId: String,
    val latestApkVersionCode: Int,
    val latestApkVersionName: String?
)

object DiscoveryClient {
    private const val DISCOVER_PAYLOAD = "SNAPLINK_DISCOVER_V1"

    fun discover(context: Context, timeoutMs: Int = 2000): DiscoveredServer? =
        discoverAll(context, timeoutMs, stopOnFirst = true).firstOrNull()

    fun discoverAll(
        context: Context,
        timeoutMs: Int = 2200,
        stopOnFirst: Boolean = false
    ): List<DiscoveredServer> {
        val wifi = context.applicationContext.getSystemService(Context.WIFI_SERVICE) as? WifiManager
        val lock = wifi?.createMulticastLock("snaplink_discover")?.apply {
            setReferenceCounted(false)
            acquire()
        }

        val found = LinkedHashMap<String, DiscoveredServer>()
        val socket = DatagramSocket()
        return try {
            socket.broadcast = true
            socket.soTimeout = 500
            val payload = DISCOVER_PAYLOAD.toByteArray(Charsets.UTF_8)
            val targets = collectBroadcastAddresses()

            val deadline = System.currentTimeMillis() + timeoutMs
            var sentOnce = false
            while (System.currentTimeMillis() < deadline) {
                if (!sentOnce || found.isEmpty()) {
                    for (addr in targets) {
                        try {
                            socket.send(
                                DatagramPacket(payload, payload.size, addr, PrefsStore.DEFAULT_UDP_PORT)
                            )
                        } catch (_: Exception) {
                        }
                    }
                    sentOnce = true
                }

                try {
                    val buf = ByteArray(2048)
                    val resp = DatagramPacket(buf, buf.size)
                    socket.receive(resp)
                    val text = String(resp.data, 0, resp.length, Charsets.UTF_8)
                    val json = JSONObject(text)
                    if (json.optString("service") == "snaplink") {
                        val host = resp.address.hostAddress ?: continue
                        val port = json.optInt("port", PrefsStore.DEFAULT_PORT)
                        val server = DiscoveredServer(
                            host = host,
                            port = port,
                            name = json.optString("name", "Laptop"),
                            serverId = json.optString("serverId", ""),
                            latestApkVersionCode = json.optInt("versionCode", 0),
                            latestApkVersionName = json.optString("versionName").ifBlank { null }
                        )
                        found["$host:$port"] = server
                        if (stopOnFirst) break
                    }
                } catch (_: SocketTimeoutException) {
                    if (found.isNotEmpty()) break
                }
            }
            found.values.toList()
        } catch (_: Exception) {
            found.values.toList()
        } finally {
            socket.close()
            try {
                if (lock?.isHeld == true) lock.release()
            } catch (_: Exception) {
            }
        }
    }

    private fun collectBroadcastAddresses(): List<InetAddress> {
        val result = LinkedHashSet<InetAddress>()
        try {
            result.add(InetAddress.getByName("255.255.255.255"))
        } catch (_: Exception) {
        }
        try {
            val interfaces = NetworkInterface.getNetworkInterfaces()
            while (interfaces.hasMoreElements()) {
                val iface = interfaces.nextElement()
                if (!iface.isUp || iface.isLoopback) continue
                for (ifaceAddr in iface.interfaceAddresses) {
                    val bcast = ifaceAddr.broadcast
                    if (bcast != null) result.add(bcast)
                }
            }
        } catch (_: Exception) {
        }
        return result.toList()
    }
}
