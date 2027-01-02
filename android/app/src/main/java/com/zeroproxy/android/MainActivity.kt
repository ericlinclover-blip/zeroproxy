package com.zeroproxy.android

import android.app.Activity
import android.content.Intent
import android.net.VpnService
import android.os.Bundle
import android.view.View
import android.widget.ArrayAdapter
import android.widget.Button
import android.widget.CheckBox
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.Spinner
import android.widget.TextView
import androidx.core.content.FileProvider
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch
import org.json.JSONObject
import java.io.File

/** 原生 Android MVP 的主界面；网络与 VPN 都由后台协程/服务完成。 */
class MainActivity : Activity() {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
    private val credentialStore by lazy { DeviceCredentialStore(this) }
    private val http by lazy { PanelHttpClient(this) }

    private lateinit var panelInput: EditText
    private lateinit var codeInput: EditText
    private lateinit var insecureInput: CheckBox
    private lateinit var modeInput: Spinner
    private lateinit var statusView: TextView
    private lateinit var nodesContainer: LinearLayout
    private lateinit var updateInfo: TextView
    private lateinit var downloadButton: Button
    private lateinit var installButton: Button

    private var credentials: DeviceCredentials? = null
    private var currentProfile: ParsedProfile? = null
    private var pendingConfig = ""
    private var updateManifest: JSONObject? = null
    private var updateAsset = ""
    private var updateVersion = ""
    private var updateManifestVersion = ""
    private var downloadedApk: File? = null
    private var busy = false

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        buildUi()
        credentials = credentialStore.load()
        panelInput.setText(credentials?.panel.orEmpty())
        scope.launch { VpnStateHolder.state.collect { renderVpnState(it) } }
        handleIntent(intent)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        handleIntent(intent)
    }

    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        if (requestCode != REQUEST_VPN_PERMISSION) return
        if (resultCode == RESULT_OK && pendingConfig.isNotBlank()) {
            setStatus("VPN 授权已通过，正在启动…")
            ZeroProxyVpnService.connect(this, pendingConfig)
        } else {
            setStatus("未允许 VPN，连接未启动")
        }
    }

    override fun onDestroy() {
        scope.cancel()
        super.onDestroy()
    }

    private fun buildUi() {
        val content = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(24, 24, 24, 24)
        }
        content.addView(text("ZeroProxy for Android", 24f))
        content.addView(text("原生 Kotlin · VpnService · libbox", 14f))
        statusView = text("尚未连接", 16f)
        content.addView(statusView)

        content.addView(text("面板地址", 14f))
        panelInput = EditText(this).apply {
            hint = "https://panel.example.com"
            setSingleLine(true)
        }
        content.addView(panelInput)
        content.addView(text("一次性配对码或扫码深链", 14f))
        codeInput = EditText(this).apply {
            hint = "配对码 / zeroproxy://pair / ZPM1"
            setSingleLine(true)
        }
        content.addView(codeInput)
        insecureInput = CheckBox(this).apply { text = "本机面板使用自签名 TLS（仅限受信任面板）" }
        content.addView(insecureInput)
        content.addView(button("配对 / 扫码绑定") { pairFromInput() })

        content.addView(text("分流模式", 14f))
        modeInput = Spinner(this).apply {
            adapter = ArrayAdapter(
                this@MainActivity,
                android.R.layout.simple_spinner_item,
                listOf("smart", "global"),
            ).apply { setDropDownViewResource(android.R.layout.simple_spinner_dropdown_item) }
        }
        content.addView(modeInput)
        content.addView(button("一键连接 / 应用配置") { connectVpn() })
        content.addView(button("断开并恢复系统") { disconnectVpn() })

        content.addView(text("节点与延迟", 18f))
        nodesContainer = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        content.addView(nodesContainer)

        content.addView(text("自更新", 18f))
        updateInfo = text("配对后可检查更新", 14f)
        content.addView(updateInfo)
        content.addView(button("检查更新") { checkUpdate() })
        downloadButton = button("下载并校验 APK") { downloadUpdate() }
        downloadButton.isEnabled = false
        content.addView(downloadButton)
        installButton = button("安装已校验 APK") { installApk() }
        installButton.isEnabled = false
        content.addView(installButton)

        val scroll = ScrollView(this)
        scroll.addView(content)
        setContentView(scroll)
    }

    private fun handleIntent(intent: Intent?) {
        val raw = intent?.data?.toString().orEmpty()
        if (raw.isBlank()) return
        try {
            val input = PairingLink.parse(raw, panelInput.text.toString())
            panelInput.setText(input.panel)
            codeInput.setText(input.code)
            insecureInput.isChecked = input.insecure
            runTask("正在通过扫码深链配对…") {
                saveCredentials(http.pair(input))
            }
        } catch (error: Exception) {
            setStatus("配对深链无效：${error.message}")
        }
    }

    private fun pairFromInput() {
        val input = try {
            PairingLink.parse(
                codeInput.text.toString(),
                panelInput.text.toString(),
                fallbackInsecure = insecureInput.isChecked,
            )
        } catch (error: Exception) {
            setStatus("配对信息无效：${error.message}")
            return
        }
        insecureInput.isChecked = input.insecure
        runTask("正在配对…") { saveCredentials(http.pair(input)) }
    }

    private fun saveCredentials(saved: DeviceCredentials) {
        credentials = saved
        credentialStore.save(saved)
        panelInput.setText(saved.panel)
        currentProfile = null
        updateManifest = null
        updateManifestVersion = ""
        downloadedApk = null
        downloadButton.isEnabled = false
        installButton.isEnabled = false
        updateInfo.text = "配对成功，设备 ID 已保存"
        setStatus("配对成功，可一键连接")
    }

    private fun connectVpn() {
        val current = credentials ?: credentialStore.load()
        if (current == null) {
            setStatus("请先完成配对")
            return
        }
        credentials = current
        runTask("正在获取 Android 配置…") {
            val mode = modeInput.selectedItem?.toString() ?: "smart"
            val raw = http.subscription(current, mode)
            val parsed = ProfileParser.parse(raw)
            currentProfile = parsed
            pendingConfig = raw
            VpnStateHolder.showProfile(parsed, mode)
            val permission = VpnService.prepare(this@MainActivity)
            if (permission != null) {
                setStatus("请在系统对话框中允许 ZeroProxy VPN")
                startActivityForResult(permission, REQUEST_VPN_PERMISSION)
            } else {
                setStatus("VPN 授权已通过，正在启动…")
                ZeroProxyVpnService.connect(this@MainActivity, raw)
            }
        }
    }

    private fun disconnectVpn() {
        ZeroProxyVpnService.disconnect(this)
        setStatus("正在断开并恢复系统网络…")
    }

    private fun checkUpdate() {
        val current = credentials ?: credentialStore.load()
        if (current == null) {
            setStatus("请先完成配对")
            return
        }
        credentials = current
        runTask("正在检查更新…") {
            val latest = http.latestUpdate(current)
            if (!latest.optBoolean("ready")) {
                updateInfo.text = latest.optString("reason").ifBlank { "当前没有可下载的更新" }
                downloadButton.isEnabled = false
                return@runTask
            }
            val manifest = http.releaseManifest(current)
            val version = latest.optString("target_version")
            val manifestVersion = latest.optString("panel_version").ifBlank { version }
            val result = ReleaseManifestVerifier().verifyManifest(manifest, expectedVersion = manifestVersion)
            if (!result.ok) {
                updateInfo.text = "更新验签失败：${result.message}"
                downloadButton.isEnabled = false
                return@runTask
            }
            updateManifest = manifest
            updateAsset = latest.optString("asset_name")
            updateVersion = version
            updateManifestVersion = manifestVersion
            downloadedApk = null
            installButton.isEnabled = false
            updateInfo.text = "发现 v$version，Manifest Ed25519 验签通过"
            downloadButton.isEnabled = updateAsset.isNotBlank()
        }
    }

    private fun downloadUpdate() {
        val current = credentials ?: credentialStore.load()
        val manifest = updateManifest
        if (current == null || manifest == null || updateAsset.isBlank()) {
            setStatus("请先完成配对并检查更新")
            return
        }
        runTask("正在下载并校验 APK…") {
            val destination = File(File(filesDir, "updates"), updateAsset)
            http.downloadApk(current, destination)
            val result = ReleaseManifestVerifier().verifyAssetFile(
                manifest,
                updateAsset,
                destination,
                expectedVersion = updateManifestVersion,
            )
            if (!result.ok) {
                destination.delete()
                updateInfo.text = "APK 校验失败：${result.message}"
                installButton.isEnabled = false
                return@runTask
            }
            downloadedApk = destination
            installButton.isEnabled = true
            updateInfo.text = "APK SHA-256 与大小校验通过，可安装"
        }
    }

    private fun installApk() {
        val apk = downloadedApk ?: return
        try {
            val uri = FileProvider.getUriForFile(this, "$packageName.fileprovider", apk)
            val intent = Intent(Intent.ACTION_VIEW)
                .setDataAndType(uri, "application/vnd.android.package-archive")
                .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK)
            startActivity(intent)
        } catch (error: Exception) {
            setStatus("无法打开安装界面：${error.message}")
        }
    }

    private fun renderVpnState(state: VpnUiState) {
        statusView.text = "${state.message}（${state.connection}）"
        nodesContainer.removeAllViews()
        state.nodes.forEach { node ->
            val row = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
            val delay = node.delayMs?.let { " · ${it} ms" }.orEmpty()
            row.addView(text("${node.tag}${delay}", 14f))
            row.addView(button("选择") {
                ZeroProxyVpnService.select(this, state.selectorTag, node.tag)
            })
            row.addView(button("测速") { ZeroProxyVpnService.testNode(this, node.tag) })
            nodesContainer.addView(row)
        }
    }

    private fun runTask(label: String, block: suspend () -> Unit) {
        if (busy) return
        busy = true
        setStatus(label)
        scope.launch {
            try {
                block()
            } catch (error: Throwable) {
                setStatus(error.message ?: error::class.java.simpleName)
            } finally {
                busy = false
            }
        }
    }

    private fun setStatus(value: String) {
        if (::statusView.isInitialized) statusView.text = value
    }

    private fun text(value: String, size: Float = 16f): TextView = TextView(this).apply {
        text = value
        textSize = size
        setPadding(0, 8, 0, 8)
    }

    private fun button(label: String, action: () -> Unit): Button = Button(this).apply {
        text = label
        setOnClickListener { action() }
    }

    private companion object {
        const val REQUEST_VPN_PERMISSION = 4101
    }
}
