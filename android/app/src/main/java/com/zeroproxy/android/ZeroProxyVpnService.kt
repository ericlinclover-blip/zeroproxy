package com.zeroproxy.android

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.net.VpnService
import android.os.Build
import android.os.ParcelFileDescriptor
import android.util.Log
import androidx.core.app.NotificationCompat
import androidx.core.app.ServiceCompat
import androidx.core.content.ContextCompat
import io.nekohasekai.libbox.CommandClient
import io.nekohasekai.libbox.CommandClientHandler
import io.nekohasekai.libbox.CommandClientOptions
import io.nekohasekai.libbox.CommandServer
import io.nekohasekai.libbox.CommandServerHandler
import io.nekohasekai.libbox.ConnectionEvents
import io.nekohasekai.libbox.Libbox
import io.nekohasekai.libbox.LogIterator
import io.nekohasekai.libbox.OutboundGroupItemIterator
import io.nekohasekai.libbox.OutboundGroupIterator
import io.nekohasekai.libbox.OverrideOptions
import io.nekohasekai.libbox.StatusMessage
import io.nekohasekai.libbox.StringIterator
import io.nekohasekai.libbox.SystemProxyStatus
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import java.io.File

/** Android 系统 VPN 与 libbox 的唯一生命周期入口。 */
class ZeroProxyVpnService : VpnService(), CommandServerHandler {
    private val serviceScope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val lifecycleMutex = Mutex()
    private var commandServer: CommandServer? = null
    private var commandClient: CommandClient? = null
    private var platformBridge: SingBoxPlatformInterface? = null
    private var tunDescriptor: ParcelFileDescriptor? = null
    private var heartbeatJob: Job? = null
    private var libboxInitialized = false
    private var activeConfig = ""
    private var activeSelector = ""

    companion object {
        const val ACTION_CONNECT = "com.zeroproxy.android.action.CONNECT"
        const val ACTION_DISCONNECT = "com.zeroproxy.android.action.DISCONNECT"
        const val ACTION_SELECT = "com.zeroproxy.android.action.SELECT"
        const val ACTION_TEST = "com.zeroproxy.android.action.TEST"
        const val EXTRA_CONFIG = "config_json"
        const val EXTRA_SELECTOR = "selector"
        const val EXTRA_NODE = "node"
        private const val CHANNEL_ID = "zeroproxy_vpn"
        private const val NOTIFICATION_ID = 1001

        fun connect(context: Context, configJson: String) {
            val intent = Intent(context, ZeroProxyVpnService::class.java)
                .setAction(ACTION_CONNECT)
                .putExtra(EXTRA_CONFIG, configJson)
            ContextCompat.startForegroundService(context, intent)
        }

        fun disconnect(context: Context) {
            runCatching {
                context.startService(Intent(context, ZeroProxyVpnService::class.java).setAction(ACTION_DISCONNECT))
            }
        }

        fun select(context: Context, selector: String, node: String) {
            runCatching {
                context.startService(
                    Intent(context, ZeroProxyVpnService::class.java)
                        .setAction(ACTION_SELECT)
                        .putExtra(EXTRA_SELECTOR, selector)
                        .putExtra(EXTRA_NODE, node),
                )
            }
        }

        fun testNode(context: Context, node: String) {
            runCatching {
                context.startService(
                    Intent(context, ZeroProxyVpnService::class.java)
                        .setAction(ACTION_TEST)
                        .putExtra(EXTRA_NODE, node),
                )
            }
        }
    }

    override fun onCreate() {
        super.onCreate()
        createNotificationChannel()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_CONNECT -> {
                promoteToForeground("ZeroProxy", "正在启动 VPN…")
                val config = intent.getStringExtra(EXTRA_CONFIG).orEmpty()
                serviceScope.launch {
                    lifecycleMutex.withLock { connectTunnel(config) }
                }
                return START_STICKY
            }
            ACTION_DISCONNECT -> {
                promoteToForeground("ZeroProxy", "正在断开…")
                serviceScope.launch {
                    lifecycleMutex.withLock { stopTunnel() }
                    stopSelf()
                }
                return START_NOT_STICKY
            }
            ACTION_SELECT -> {
                val selector = intent.getStringExtra(EXTRA_SELECTOR).orEmpty()
                val node = intent.getStringExtra(EXTRA_NODE).orEmpty()
                serviceScope.launch {
                    lifecycleMutex.withLock { selectNode(selector, node) }
                }
                return START_STICKY
            }
            ACTION_TEST -> {
                val node = intent.getStringExtra(EXTRA_NODE).orEmpty()
                serviceScope.launch {
                    lifecycleMutex.withLock { runCatching { commandClient?.urlTest(node) } }
                }
                return START_STICKY
            }
            else -> return START_NOT_STICKY
        }
    }

    private suspend fun connectTunnel(configJson: String) {
        if (configJson.isBlank()) {
            fail("配置为空，请先完成配对")
            return
        }
        cleanupEngine()
        activeConfig = configJson
        if (VpnService.prepare(this) != null) {
            fail("请先在系统对话框中允许 ZeroProxy VPN")
            return
        }
        try {
            VpnStateHolder.connection("connecting", "正在初始化 libbox…")
            ensureLibbox()
            Libbox.checkConfig(configJson)
            VpnStateHolder.connection("connecting", "正在创建 Android TUN…")
            val bridge = SingBoxPlatformInterface(
                context = this,
                vpnService = this,
                onTunOpened = { descriptor -> tunDescriptor = descriptor },
                onLog = { message -> Log.d("ZeroProxy", message) },
            )
            platformBridge = bridge
            val server = Libbox.newCommandServer(this, bridge)
            commandServer = server
            server.start()
            server.startOrReloadService(configJson, OverrideOptions().apply { autoRedirect = false })
            if (tunDescriptor == null) throw IllegalStateException("Android 未返回有效的 TUN 描述符")
            val parsed = ProfileParser.parse(configJson)
            activeSelector = parsed.selectorTag
            VpnStateHolder.selectedNode(parsed.selectedTag)
            VpnStateHolder.connection("connected", "已连接 · ${parsed.selectedTag}")
            startCommandClient()
            startHeartbeat()
            updateNotification("ZeroProxy · 已连接", parsed.selectedTag)
        } catch (error: Throwable) {
            fail(error.message ?: error::class.java.simpleName)
        }
    }

    private fun ensureLibbox() {
        if (libboxInitialized) return
        val base = File(filesDir, "libbox").apply { mkdirs() }
        val work = File(base, "work").apply { mkdirs() }
        val temp = File(cacheDir, "libbox_tmp").apply { mkdirs() }
        Libbox.setup(
            io.nekohasekai.libbox.SetupOptions().apply {
                basePath = base.absolutePath
                workingPath = work.absolutePath
                tempPath = temp.absolutePath
                fixAndroidStack = true
                logMaxLines = 250
                debug = false
                appVersion = "0.1.0"
            },
        )
        libboxInitialized = true
    }

    private fun startCommandClient() {
        runCatching { commandClient?.disconnect() }
        commandClient = null
        try {
            val options = CommandClientOptions().apply {
                statusInterval = 1_000
                addCommand(Libbox.CommandOutbounds)
                addCommand(Libbox.CommandLog)
            }
            val handler = object : CommandClientHandler {
                override fun clearLogs() = Unit
                override fun connected() = Unit
                override fun disconnected(message: String?) = Unit
                override fun initializeClashMode(modeList: StringIterator?, currentMode: String?) = Unit
                override fun setDefaultLogLevel(level: Int) = Unit
                override fun updateClashMode(newMode: String?) = Unit
                override fun writeConnectionEvents(events: ConnectionEvents?) = Unit
                override fun writeGroups(groups: OutboundGroupIterator?) = Unit
                override fun writeStatus(message: StatusMessage?) = Unit
                override fun writeLogs(messages: LogIterator?) {
                    while (messages?.hasNext() == true) {
                        Log.d("ZeroProxy", messages.next().message)
                    }
                }
                override fun writeOutbounds(messages: OutboundGroupItemIterator?) {
                    val result = mutableListOf<NodeStatus>()
                    while (messages?.hasNext() == true) {
                        val item = messages.next()
                        if (item.type in setOf("direct", "block", "selector", "urltest")) continue
                        val delay = item.urlTestDelay
                        result += NodeStatus(
                            tag = item.tag,
                            type = item.type,
                            delayMs = if (delay > 0) delay else null,
                            tested = item.urlTestTime > 0 || delay != 0,
                        )
                    }
                    VpnStateHolder.outbounds(result)
                }
            }
            commandClient = Libbox.newCommandClient(handler, options).also { it.connect() }
        } catch (error: Exception) {
            Log.w("ZeroProxy", "libbox command channel unavailable", error)
        }
    }

    private fun startHeartbeat() {
        heartbeatJob?.cancel()
        val store = DeviceCredentialStore(this)
        var credentials = store.load() ?: return
        var firstReport = true
        heartbeatJob = serviceScope.launch {
            while (isActive) {
                runCatching {
                    val result = PanelHttpClient(this@ZeroProxyVpnService).report(
                        credentials,
                        actual = true,
                        healthy = true,
                        setDesired = if (firstReport) true else null,
                    )
                    firstReport = false
                    if (result.revision.isNotBlank() && result.revision != credentials.revision) {
                        credentials = credentials.copy(revision = result.revision)
                        store.save(credentials)
                    }
                    if (!result.desired) {
                        stopTunnel()
                        stopSelf()
                        return@launch
                    }
                }
                delay(15_000)
            }
        }
    }

    private fun selectNode(selector: String, node: String) {
        if (node.isBlank()) return
        val client = commandClient
        if (client != null && selector.isNotBlank()) {
            runCatching { client.selectOutbound(selector, node) }
            VpnStateHolder.selectedNode(node)
            updateNotification("ZeroProxy · 已连接", node)
        } else if (activeConfig.isNotBlank()) {
            activeConfig = ProfileParser.select(activeConfig, node)
            serviceScope.launch { lifecycleMutex.withLock { connectTunnel(activeConfig) } }
        }
    }

    private suspend fun stopTunnel() {
        heartbeatJob?.cancel()
        heartbeatJob = null
        runCatching {
            val store = DeviceCredentialStore(this)
            val credentials = store.load()
            if (credentials != null) {
                PanelHttpClient(this).report(credentials, actual = false, healthy = false, setDesired = false)
            }
        }
        cleanupEngine()
        activeConfig = ""
        activeSelector = ""
        VpnStateHolder.connection("disconnected", "已断开")
        stopForegroundSafely()
    }

    private fun cleanupEngine() {
        runCatching { commandClient?.disconnect() }
        commandClient = null
        runCatching { commandServer?.closeService() }
        runCatching { commandServer?.close() }
        commandServer = null
        runCatching { platformBridge?.closeTun() }
        platformBridge = null
        runCatching { tunDescriptor?.close() }
        tunDescriptor = null
    }

    private fun fail(message: String) {
        cleanupEngine()
        heartbeatJob?.cancel()
        heartbeatJob = null
        VpnStateHolder.connection("error", message)
        stopForegroundSafely()
        stopSelf()
    }

    private fun createNotificationChannel() {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return
        val manager = getSystemService(NotificationManager::class.java) ?: return
        manager.createNotificationChannel(
            NotificationChannel(CHANNEL_ID, "ZeroProxy VPN", NotificationManager.IMPORTANCE_LOW),
        )
    }

    private fun promoteToForeground(title: String, content: String) {
        val type = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
            ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE
        } else {
            0
        }
        runCatching { ServiceCompat.startForeground(this, NOTIFICATION_ID, notification(title, content), type) }
    }

    private fun updateNotification(title: String, content: String) {
        runCatching { getSystemService(NotificationManager::class.java)?.notify(NOTIFICATION_ID, notification(title, content)) }
    }

    private fun notification(title: String, content: String): Notification {
        val open = PendingIntent.getActivity(
            this,
            0,
            Intent(this, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
        val disconnect = PendingIntent.getService(
            this,
            1,
            Intent(this, ZeroProxyVpnService::class.java).setAction(ACTION_DISCONNECT),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
        return NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(android.R.drawable.ic_lock_lock)
            .setContentTitle(title)
            .setContentText(content)
            .setContentIntent(open)
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setPriority(NotificationCompat.PRIORITY_LOW)
            .setCategory(NotificationCompat.CATEGORY_SERVICE)
            .addAction(android.R.drawable.ic_delete, "断开", disconnect)
            .build()
    }

    private fun stopForegroundSafely() {
        runCatching { ServiceCompat.stopForeground(this, ServiceCompat.STOP_FOREGROUND_REMOVE) }
    }

    override fun onRevoke() {
        serviceScope.launch {
            lifecycleMutex.withLock { stopTunnel() }
        }
        super.onRevoke()
    }

    override fun onDestroy() {
        heartbeatJob?.cancel()
        cleanupEngine()
        serviceScope.cancel()
        stopForegroundSafely()
        super.onDestroy()
    }

    override fun connectSSHAgent(): Int = -1
    override fun getSystemProxyStatus(): SystemProxyStatus = SystemProxyStatus().apply {
        available = false
        enabled = false
    }
    override fun serviceReload() = Unit
    override fun serviceStop() {
        serviceScope.launch { lifecycleMutex.withLock { stopTunnel() } }
    }
    override fun setSystemProxyEnabled(enabled: Boolean) = Unit
    override fun triggerNativeCrash() = Unit
    override fun writeDebugMessage(message: String?) {
        if (!message.isNullOrBlank()) Log.d("ZeroProxy", message)
    }
}
