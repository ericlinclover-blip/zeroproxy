package com.zeroproxy.android

import android.content.Context
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.net.NetworkRequest
import android.os.Build
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.io.File
import java.io.FileOutputStream
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder
import java.security.SecureRandom
import java.security.cert.X509Certificate
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import javax.net.ssl.HostnameVerifier
import javax.net.ssl.HttpsURLConnection
import javax.net.ssl.SSLContext
import javax.net.ssl.TrustManager
import javax.net.ssl.X509TrustManager

/** 面板设备 API。所有设备请求都使用 Bearer，secret 不进入 URL。 */
class PanelHttpClient(private val context: Context) {
    data class HeartbeatResult(val desired: Boolean, val revision: String)
    data class DownloadedApk(val size: Long, val sha256: String)

    private val directNetworkLock = Any()

    suspend fun pair(input: PairingInput): DeviceCredentials = withContext(Dispatchers.IO) {
        val requestId = randomRequestId()
        val body = JSONObject()
            .put("code", input.code)
            .put("request_id", requestId)
            .put("kind", "phone")
            .put("hostname", Build.MODEL)
            .put("model", Build.MODEL)
            .put("arch", "arm64")
            .put("os", "Android")
            .put("version", APP_VERSION)
            .toString()
        val response = request(input.panel, "/c/pair", body, null, false, input.insecure)
        val json = response.jsonObject()
        DeviceCredentials(
            panel = input.panel,
            deviceId = json.getString("id"),
            secret = json.getString("secret"),
            insecure = input.insecure,
            revision = json.optString("rev"),
            structuralRevision = json.optString("structural_rev"),
        )
    }

    suspend fun subscription(credentials: DeviceCredentials, mode: String): String = withContext(Dispatchers.IO) {
        val path = "/c/sub/" + encode(credentials.deviceId) +
            "?format=singbox-next&rules=" + encode(mode) + "&datapath=tun&ipv6=1"
        request(credentials.panel, path, null, credentials, true).body
    }

    suspend fun report(
        credentials: DeviceCredentials,
        actual: Boolean,
        healthy: Boolean = false,
        setDesired: Boolean? = null,
    ): HeartbeatResult = withContext(Dispatchers.IO) {
        val body = JSONObject()
            .put("device", credentials.deviceId)
            .put("actual", actual)
            .put("healthy", healthy)
            .put("rev", credentials.revision)
            .put("applied_rev", if (healthy) credentials.revision else "")
            .put("version", APP_VERSION)
            .put("arch", "arm64")
            .put("os", "Android")
            .put("model", Build.MODEL)
            .put("report", JSONObject().put("core", "libbox"))
        if (setDesired != null) body.put("set_desired", setDesired)
        val response = request(credentials.panel, "/c/report", body.toString(), credentials, true).jsonObject()
        HeartbeatResult(response.optBoolean("desired", actual), response.optString("rev"))
    }

    suspend fun latestUpdate(credentials: DeviceCredentials): JSONObject = withContext(Dispatchers.IO) {
        request(
            credentials.panel,
            "/c/android/app/latest?device=" + encode(credentials.deviceId),
            null,
            credentials,
            true,
        ).jsonObject()
    }

    suspend fun releaseManifest(credentials: DeviceCredentials): JSONObject = withContext(Dispatchers.IO) {
        request(
            credentials.panel,
            "/c/android/app/manifest?device=" + encode(credentials.deviceId),
            null,
            credentials,
            true,
        ).jsonObject()
    }

    suspend fun downloadApk(credentials: DeviceCredentials, destination: File): DownloadedApk = withContext(Dispatchers.IO) {
        val path = "/c/android/app/download?device=" + encode(credentials.deviceId)
        val result = withDirectNetwork {
            val connection = openConnection(credentials.panel + path, "GET", null, credentials, true)
            try {
                val status = connection.responseCode
                if (status !in 200..299) throw IOException("HTTP $status: ${errorBody(connection)}")
                destination.parentFile?.mkdirs()
                val temporary = File(destination.parentFile, destination.name + ".tmp")
                var size = 0L
                val digest = java.security.MessageDigest.getInstance("SHA-256")
                connection.inputStream.use { input ->
                    FileOutputStream(temporary).use { output ->
                        val buffer = ByteArray(64 * 1024)
                        while (true) {
                            val count = input.read(buffer)
                            if (count < 0) break
                            output.write(buffer, 0, count)
                            digest.update(buffer, 0, count)
                            size += count
                        }
                    }
                }
                if (size <= 0) throw IOException("下载的 APK 为空")
                if (!temporary.renameTo(destination)) {
                    temporary.copyTo(destination, overwrite = true)
                    temporary.delete()
                }
                DownloadedApk(size, digest.digest().joinToString("") { "%02x".format(it) })
            } catch (error: Throwable) {
                destination.parentFile?.let { File(it, destination.name + ".tmp").delete() }
                destination.delete()
                throw error
            } finally {
                connection.disconnect()
            }
        }
        result
    }

    private fun request(
        panel: String,
        path: String,
        body: String?,
        credentials: DeviceCredentials?,
        authenticated: Boolean,
        insecure: Boolean = false,
    ): HttpResponse = withDirectNetwork {
        val connection = openConnection(panel + path, if (body == null) "GET" else "POST", body, credentials, authenticated, insecure)
        try {
            val status = connection.responseCode
            val responseBody = (if (status in 200..299) connection.inputStream else connection.errorStream)
                ?.bufferedReader(Charsets.UTF_8)?.use { it.readText() }.orEmpty()
            if (status !in 200..299) throw IOException("HTTP $status: ${responseBody.take(300)}")
            HttpResponse(status, responseBody)
        } finally {
            connection.disconnect()
        }
    }

    private fun openConnection(
        url: String,
        method: String,
        body: String?,
        credentials: DeviceCredentials?,
        authenticated: Boolean,
        insecure: Boolean = false,
    ): HttpURLConnection {
        val connection = URL(url).openConnection() as HttpURLConnection
        connection.requestMethod = method
        connection.connectTimeout = 15_000
        connection.readTimeout = 60_000
        connection.useCaches = false
        connection.setRequestProperty("Accept", "application/json, application/octet-stream")
        connection.setRequestProperty("User-Agent", "ZeroProxy-Android/$APP_VERSION")
        if (authenticated && credentials != null) {
            connection.setRequestProperty("Authorization", "Bearer ${credentials.secret}")
        }
        if (body != null) {
            connection.doOutput = true
            connection.setRequestProperty("Content-Type", "application/json; charset=utf-8")
            val bytes = body.toByteArray(Charsets.UTF_8)
            connection.setFixedLengthStreamingMode(bytes.size)
            connection.outputStream.use { it.write(bytes) }
        }
        if ((credentials?.insecure == true || insecure) && connection is HttpsURLConnection) {
            val trustAll = object : X509TrustManager {
                override fun checkClientTrusted(chain: Array<X509Certificate>?, authType: String?) = Unit
                override fun checkServerTrusted(chain: Array<X509Certificate>?, authType: String?) = Unit
                override fun getAcceptedIssuers(): Array<X509Certificate> = emptyArray()
            }
            val ssl = SSLContext.getInstance("TLS")
            ssl.init(null, arrayOf<TrustManager>(trustAll), SecureRandom())
            connection.sslSocketFactory = ssl.socketFactory
            connection.hostnameVerifier = HostnameVerifier { _, _ -> true }
        }
        return connection
    }

    /**绑定一个非 VPN 的 underlying network，避免面板请求经过自己刚启动的 TUN。 */
    private fun <T> withDirectNetwork(block: () -> T): T = synchronized(directNetworkLock) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.M) {
            block()
        } else {
            val manager = context.getSystemService(ConnectivityManager::class.java)
                ?: throw IOException("ConnectivityManager 不可用")
            val request = NetworkRequest.Builder()
                .addCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)
                .addCapability(NetworkCapabilities.NET_CAPABILITY_NOT_VPN)
                .build()
            val latch = CountDownLatch(1)
            var selected: Network? = null
            val callback = object : ConnectivityManager.NetworkCallback() {
                override fun onAvailable(network: Network) {
                    selected = network
                    latch.countDown()
                }
            }
            manager.registerNetworkCallback(request, callback)
            try {
                if (!latch.await(10, TimeUnit.SECONDS) || selected == null) {
                    throw IOException("没有可用的非 VPN 网络，请检查 Wi-Fi/移动网络")
                }
                manager.bindProcessToNetwork(selected)
                block()
            } finally {
                runCatching { manager.bindProcessToNetwork(null) }
                runCatching { manager.unregisterNetworkCallback(callback) }
            }
        }
    }

    private fun encode(value: String): String = URLEncoder.encode(value, "UTF-8")

    private fun errorBody(connection: HttpURLConnection): String = runCatching {
        connection.errorStream?.bufferedReader(Charsets.UTF_8)?.use { it.readText() }.orEmpty().take(300)
    }.getOrDefault("")

    private fun randomRequestId(): String {
        val bytes = ByteArray(32)
        SecureRandom().nextBytes(bytes)
        return bytes.joinToString("") { "%02x".format(it) }
    }

    private data class HttpResponse(val status: Int, val body: String) {
        fun jsonObject(): JSONObject = JSONObject(body)
    }

    private companion object {
        const val APP_VERSION = "0.1.0"
    }
}
