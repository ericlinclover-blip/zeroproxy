import AppKit
import Combine
import Foundation
import SwiftUI

@MainActor
final class ConnectionController: ObservableObject {
    static let appVersion = "1.3.23"

    @Published var phase: ConnectionPhase = .unpaired
    @Published var credential: DeviceCredential?
    @Published var telemetry = TelemetrySnapshot()
    @Published var routingMode: RoutingMode = .smart
    @Published var exitMode: ExitMode = .follow
    @Published var takeoverMode: TakeoverMode = .smartProxy
    @Published var noticeBanner: String?
    /// 切模式或重连时，旧核心已停但本地端口还在释放。
    @Published var waitingForPortDrain = false
    @Published var rippleGeneration: Int = 0
    @Published var isSyncingConfig = false
    @Published var isProbing = false
    @Published var theme: ZPTheme = ZPTheme.initial()
    @Published var lang: ZPLang = ZPLang.initial()
    @Published var themeSweepGeneration: Int = 0
    @Published var isLangDipping = false
    @Published var showMenuBarSpeed: Bool = UserDefaults.standard.bool(forKey: "zp.menuBarSpeed")
    @Published var updateState: AppUpdateState = .idle

    private let panelClient = PanelClient()
    private let engine = SingBoxEngine()
    private let updater = AppUpdater()
    private let networkWatcher = NetworkWatcher()
    private let cachedConfigURL: URL

    private var heartbeatTimer: Timer?
    private var proxyPollTimer: Timer?
    private var lastStructuralRev: String = ""
    private var lastAppliedHintEpoch: Int = 0
    private var lastEffectiveExit: String = ""
    private var lastDefaultChain: String = ""
    private var lastHasChain: Bool = false
    private var pendingExitPush: String? = nil
    private var noticeTask: Task<Void, Never>?
    private var isRecovering = false
    /// P1-23: 异步串行操作锁 (对齐 Windows op_lock), 防止 connect/disconnect/hotReload/unpair/revoked 竞态。
    private var opLocked = false
    private var opWaiters: [CheckedContinuation<Void, Never>] = []
    /// P1-23: 冷启动残余清理句柄, connectInternal 启动前先等待其完成避免误关刚开的代理。
    private var staleCleanupTask: Task<Void, Never>?
    /// P1-29: 服务端 /c/mac/app/latest 返回的期望 SHA-256。
    private var availableUpdateSha256: String?
    private var availableUpdateManifestPath: String?
    private var availableUpdateAssetName: String?

    private func withOpLock<T>(_ body: () async -> T) async -> T {
        if opLocked {
            await withCheckedContinuation { (cont: CheckedContinuation<Void, Never>) in
                opWaiters.append(cont)
            }
        }
        opLocked = true
        defer {
            if !opWaiters.isEmpty {
                let next = opWaiters.removeFirst()
                next.resume()
            } else {
                opLocked = false
            }
        }
        return await body()
    }

    /// 写缓存配置 (含节点地址/密码/UUID) —— 0600: 旧代码只用默认 umask (通常 0644),
    /// 同机其他用户可读。
    private func writeCachedConfig(_ data: Data) throws {
        try data.write(to: cachedConfigURL, options: .atomic)
        try? FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: cachedConfigURL.path)
    }

    init() {
        let support = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first!
            .appendingPathComponent("ZeroProxyMac", isDirectory: true)
        try? FileManager.default.createDirectory(at: support, withIntermediateDirectories: true)
        cachedConfigURL = support.appendingPathComponent("cached-singbox.json")

        if let rawRoute = UserDefaults.standard.string(forKey: "zp.routingMode"),
           let savedRoute = RoutingMode(rawValue: rawRoute) {
            routingMode = savedRoute
        }
        if let rawExit = UserDefaults.standard.string(forKey: "zp.exitMode"),
           let savedExit = ExitMode(rawValue: rawExit) {
            exitMode = savedExit
        }
        if let rawTakeover = UserDefaults.standard.string(forKey: "zp.takeoverMode"),
           let savedTakeover = TakeoverMode(rawValue: rawTakeover) {
            takeoverMode = savedTakeover
        }

        // Crash safety: never leave macOS stuck on a dead proxy or orphan root TUN from an abnormal exit.
        // P1-22 & P1-23: 保存清理任务句柄, 首次 connect() 前 await 完成避免冷启深链竞态。
        let engineRef = engine
        staleCleanupTask = Task.detached(priority: .userInitiated) {
            SystemProxyManager.shared.cleanupStaleProxyIfNeeded()
            engineRef.cleanupOrphanTunIfNeeded()
        }

        if let saved = KeychainStore.shared.load() {
            credential = saved
            phase = .disconnected
        } else {
            phase = .unpaired
        }

        wireCallbacks()
        networkWatcher.start()
        startBackgroundTimers()

        // Seamless post-update auto-reconnect & initial silent version check.
        if credential != nil {
            let shouldReconnect = UserDefaults.standard.bool(forKey: "zp.autoReconnectOnce")
            if shouldReconnect {
                UserDefaults.standard.removeObject(forKey: "zp.autoReconnectOnce")
                Task { @MainActor in
                    try? await Task.sleep(nanoseconds: 450_000_000)
                    await self.connect()
                    if self.phase == .connected {
                        self.showNotice(self.lang == .en ? "Updated to v\(Self.appVersion) · Reconnected" : "已更新至 v\(Self.appVersion)，连接已自动恢复")
                    }
                }
            } else {
                Task { @MainActor in
                    try? await Task.sleep(nanoseconds: 2_500_000_000)
                    await self.sendHeartbeatTick()
                }
            }
        }
    }

    private func wireCallbacks() {
        engine.onTraffic = { [weak self] up, down in
            guard let self else { return }
            self.telemetry.upBytesPerSec = up
            self.telemetry.downBytesPerSec = down
            self.telemetry.totalUpBytes += max(0, up)
            self.telemetry.totalDownBytes += max(0, down)
            var hist = self.telemetry.rateHistory
            hist.append(Double(max(0, up + down)))
            if hist.count > 28 { hist.removeFirst(hist.count - 28) }
            self.telemetry.rateHistory = hist
        }

        engine.onWaitingForPortDrain = { [weak self] in
            Task { @MainActor in
                self?.waitingForPortDrain = true
            }
        }

        engine.onUnexpectedExit = { [weak self] code in
            guard let self else { return }
            guard self.phase == .connected || self.phase == .reconnecting else { return }
            Task { @MainActor in
                await self.recoverAfterDrop(reason: ZPStrings(lang: self.lang).coreCrashed(code))
            }
        }

        networkWatcher.onNetworkShift = { [weak self] in
            guard let self else { return }
            guard self.phase == .connected else { return }
            Task { @MainActor in
                await self.handleNetworkShift()
            }
        }
    }

    // MARK: - Zero-Parameter Pairing

    func handleIncomingURL(_ url: URL) {
        do {
            let ticket = try PairingTicket.parse(url: url)
            Task { await pair(with: ticket, autoConnect: true) }
        } catch {
            showNotice(noticeFor(error))
        }
    }

    func pairFromText(_ input: String) {
        do {
            let ticket = try PairingTicket.parse(text: input)
            Task { await pair(with: ticket, autoConnect: true) }
        } catch {
            showNotice(noticeFor(error))
        }
    }

    private func pair(with ticket: PairingTicket, autoConnect: Bool) async {
        await withOpLock {
            guard !phase.isBusy else { return }
            let wasConnected = phase.isActive
            if wasConnected {
                let stopped = await disconnectInternal(silent: true)
                guard stopped else { return }
            }
            phase = .pairing
            haptic(.generic)

            do {
                var cred = try await panelClient.pair(ticket: ticket, appVersion: Self.appVersion)
                // Normalize BEFORE the keychain save: the persisted copy must carry the same
                // rev the heartbeat reports, otherwise a restart replays an empty applied_rev.
                cred.configRev = cred.configRev.isEmpty ? "initial" : cred.configRev
                let configData = try await panelClient.fetchSingBoxConfig(credential: cred, mode: routingMode, exit: exitMode)
                try writeCachedConfig(configData)
                try KeychainStore.shared.save(cred)
                credential = cred
                phase = .disconnected
                showNotice(ZPStrings(lang: lang).paired(cred.domain))
                if autoConnect {
                    await connectInternal()
                }
            } catch {
                phase = credential == nil ? .unpaired : .error(noticeFor(error))
                showNotice(noticeFor(error))
            }
        }
    }

    func unpair() {
        Task {
            await withOpLock {
                guard !phase.isBusy else { return }
                await disconnectInternal(silent: true)
                KeychainStore.shared.clear()
                try? FileManager.default.removeItem(at: cachedConfigURL)
                credential = nil
                telemetry = TelemetrySnapshot()
                phase = .unpaired
                showNotice(ZPStrings(lang: lang).unbound())
            }
        }
    }

    // MARK: - Primary One-Tap Switch

    func toggleConnection() {
        switch phase {
        case .disconnected, .error:
            Task { await connect() }
        case .connected, .reconnecting:
            Task { await disconnect() }
        case .unpaired, .pairing, .connecting, .disconnecting:
            break
        }
    }

    func connect() async {
        await withOpLock {
            guard !phase.isBusy else { return }
            await connectInternal()
        }
    }

    /// 真正执行连接（调用方必须已持有 opLock）。
    private func connectInternal() async {
        // P1-23: 等待冷启动残余代理/孤儿 TUN 清理完成再启动新连接
        await staleCleanupTask?.value
        guard let cred = credential else {
            phase = .unpaired
            return
        }
        phase = .connecting
        waitingForPortDrain = false
        haptic(.alignment)

        do {
            let configData: Data
            do {
                let fetched = try await panelClient.fetchSingBoxConfig(credential: cred, mode: routingMode, exit: exitMode)
                try? writeCachedConfig(fetched)
                configData = fetched
            } catch PanelClient.ClientError.revoked {
                throw PanelClient.ClientError.revoked
            } catch {
                // Offline / panel momentarily restarting: seamlessly fall back to last verified config.
                if let cached = try? Data(contentsOf: cachedConfigURL), !cached.isEmpty {
                    configData = cached
                } else {
                    throw error
                }
            }

            let panelHost = URL(string: cred.panelURL)?.host ?? cred.domain
            // 启停 TUN 期间可能引起系统路由/接口抖动，短暂抑制 NetworkWatcher 避免自激重连
            if takeoverMode == .enhancedTun {
                networkWatcher.suppressNotifications(for: 6.0)
            }
            try await engine.start(rawServerConfig: configData, panelHost: panelHost, takeover: takeoverMode)

            // networksetup CLI (3 calls/service, each waitUntilExit ~50-300ms)
            // runs OFF the main actor so the .connecting progress ring keeps
            // sweeping instead of freezing right before the green snap.
            let mode = takeoverMode
            let engineRef = engine
            let extra = panelHost.isEmpty ? [] : [panelHost]
            let takeoverOk = await Task.detached(priority: .userInitiated) { () -> Bool in
                if mode == .smartProxy {
                    return SystemProxyManager.shared.enableSystemProxy(port: engineRef.mixedPort, extraBypass: extra)
                }
                return SystemProxyManager.shared.disableSystemProxy()
            }.value
            if !takeoverOk {
                throw SingBoxEngine.EngineError.proxyTakeoverFailed
            }

            waitingForPortDrain = false
            telemetry = TelemetrySnapshot(connectedSince: Date())
            phase = .connected
            rippleGeneration &+= 1
            haptic(.levelChange)
            networkWatcher.suppressNotifications(for: 2.5)

            // 稍等路由表与本地回环栈稳定后再首探测速，避免刚切出 TUN 时采到瞬态高延迟毛刺。
            Task {
                try? await Task.sleep(nanoseconds: 350_000_000)
                guard self.phase == .connected else { return }
                await self.engine.triggerDelayProbe()
                await self.refreshProxyTelemetry()
                await self.sendHeartbeatTick()
            }
        } catch {
            waitingForPortDrain = false
            let engineRef = engine
            await Task.detached(priority: .userInitiated) {
                SystemProxyManager.shared.disableSystemProxy()
                engineRef.stop()
            }.value
            if case PanelClient.ClientError.revoked = error {
                KeychainStore.shared.clear()
                credential = nil
                phase = .unpaired
            } else {
                phase = .error(noticeFor(error))
            }
            showNotice(noticeFor(error))
        }
    }

    func disconnect() async {
        await withOpLock {
            guard phase == .connected || phase == .reconnecting || phase == .connecting else { return }
            haptic(.generic)
            _ = await disconnectInternal(silent: false)
        }
    }

    @discardableResult
    private func disconnectInternal(silent: Bool, markDisconnecting: Bool = false) async -> Bool {
        if !silent || markDisconnecting { phase = .disconnecting }
        networkWatcher.suppressNotifications(for: 4.0)
        // Teardown is synchronous and heavy: 3 networksetup CLI calls per
        // network service (each waitUntilExit, ~50-300ms) plus sing-box's
        // SIGTERM wait loop (up to 2.0s) — and in TUN mode an osascript
        // admin round-trip + port release wait. Run it OFF the main actor so
        // the .disconnecting animation keeps ticking and timers cannot race.
        let engineRef = engine
        let (restored, stopped) = await Task.detached(priority: .userInitiated) { () -> (Bool, Bool) in
            let restored = SystemProxyManager.shared.disableSystemProxy()
            return (restored, engineRef.stop())
        }.value
        if !restored {
            let msg = ZPStrings(lang: lang).errProxyRestore
            phase = .error(msg)
            if !silent {
                showNotice(msg)
            }
            telemetry.upBytesPerSec = 0
            telemetry.downBytesPerSec = 0
            telemetry.latencyMs = nil
            telemetry.connectedSince = nil
            telemetry.rateHistory = Array(repeating: 0, count: 28)
            return false
        }
        telemetry.upBytesPerSec = 0
        telemetry.downBytesPerSec = 0
        telemetry.latencyMs = nil
        telemetry.connectedSince = nil
        telemetry.rateHistory = Array(repeating: 0, count: 28)
        if !stopped {
            // TUN 停止需要管理员授权，取消授权 / osascript 失败时内核仍在接管流量 ——
            // 界面必须如实报错，不能显示"已断开"。
            let msg = ZPStrings(lang: lang).engineStuck()
            phase = .error(msg)
            if !silent {
                showNotice(msg)
            }
            return false
        }
        phase = credential == nil ? .unpaired : .disconnected
        if !silent {
            // 关闭动画与启动动画对称: 落位到「已断开」的那一刻同样放出双环光子
            // 冲击波 (启动是在落位 .connected 那一刻放出)。静默断开 (热同步重连)
            // 不放, 保持无感。
            if phase == .disconnected {
                rippleGeneration &+= 1
            }
            Task { await sendHeartbeatTick() }
        }
        return true
    }

    func cleanupBeforeTermination() {
        networkWatcher.stop()
        heartbeatTimer?.invalidate()
        proxyPollTimer?.invalidate()
        SystemProxyManager.shared.disableSystemProxy()
        engine.stop()
    }

    // MARK: - Mode Switching & Hot Sync

    func setRoutingMode(_ mode: RoutingMode) {
        guard mode != routingMode else { return }
        routingMode = mode
        UserDefaults.standard.set(mode.rawValue, forKey: "zp.routingMode")
        haptic(.alignment)
        // 连接进行中先等操作锁：connect 已按旧分流拉配置时，落位后再按新档热重载。
        // 未连接只持久化，下次连接会按新档拉取，避免离线时误报同步失败。
        let reason = ZPStrings(lang: lang).routingSwitched(mode)
        Task {
            await withOpLock { }
            if self.phase == .connected {
                await self.hotReloadConfig(reason: reason)
            }
        }
    }

    func setExitMode(_ mode: ExitMode) {
        guard mode != exitMode else { return }
        let previous = exitMode
        exitMode = mode
        UserDefaults.standard.set(mode.rawValue, forKey: "zp.exitMode")
        pendingExitPush = mode.queryValue ?? ""
        haptic(.alignment)
        let reason = ZPStrings(lang: lang).exitSwitched(mode)
        Task {
            await withOpLock { }
            if self.phase == .connected {
                let targetEffective: String = {
                    switch mode {
                    case .entry: return "entry"
                    case .smart: return "smart"
                    case .landing: return "landing"
                    case .follow: return self.lastEffectiveExit
                    }
                }()
                if !targetEffective.isEmpty,
                   await self.engine.applyExitMode(targetEffective, defaultChain: self.lastDefaultChain) {
                    self.lastEffectiveExit = targetEffective
                    await self.refreshProxyTelemetry()
                    self.showNotice(reason)
                    await self.sendHeartbeatTick()
                    return
                }
                let ok = await self.hotReloadConfig(reason: reason)
                if !ok && self.phase == .connected {
                    // 失败且已回滚到旧配置: UI 选项同步回退, 绝不展示未生效的出口模式
                    self.exitMode = previous
                    UserDefaults.standard.set(previous.rawValue, forKey: "zp.exitMode")
                    self.pendingExitPush = nil
                } else {
                    await self.sendHeartbeatTick()
                }
            } else {
                await self.sendHeartbeatTick()
            }
        }
    }

    func setTakeoverMode(_ mode: TakeoverMode) {
        guard mode != takeoverMode else { return }
        guard !phase.isBusy else { return }   // 切模式要 disconnect→connect, busy 时别叠第二份
        let previousMode = takeoverMode
        takeoverMode = mode
        UserDefaults.standard.set(mode.rawValue, forKey: "zp.takeoverMode")
        haptic(.alignment)
        if phase == .connected {
            networkWatcher.suppressNotifications(for: 6.0)
            Task {
                await withOpLock {
                    guard phase == .connected else { return }
                    // 切模式全程进入 .disconnecting，阻塞 8s proxyPollTimer / NetworkWatcher 竞态，
                    // 并强校验旧核心停干净、2080 端口已释放后再拉起新模式。
                    let stopped = await disconnectInternal(silent: true, markDisconnecting: true)
                    guard stopped else {
                        // 例如退出 TUN 时取消管理员密码：回滚选中模式，绝不强行再起新核心撞 2080 端口
                        takeoverMode = previousMode
                        UserDefaults.standard.set(previousMode.rawValue, forKey: "zp.takeoverMode")
                        if engine.isRunning {
                            phase = .connected
                            showNotice(ZPStrings(lang: lang).modeSwitchCancelled(previousMode))
                        }
                        return
                    }
                    telemetry.activeNode = "自动优选"
                    telemetry.latencyMs = nil
                    await connectInternal()
                }
            }
        }
    }

    func syncNow() {
        Task { await hotReloadConfig(reason: lang == .en ? "Config synced with server" : "配置已与服务器同步") }
    }

    func reprobeNow() {
        guard phase == .connected, !isProbing else { return }
        isProbing = true
        haptic(.alignment)
        Task {
            await engine.triggerDelayProbe()
            await refreshProxyTelemetry()
            isProbing = false
            showNotice(lang == .en ? "Optimal node refreshed" : "已重新优选最快节点")
        }
    }

    func toggleTheme() {
        let next = theme.toggled
        theme = next
        UserDefaults.standard.set(next.rawValue, forKey: "zp.theme")
        themeSweepGeneration &+= 1
        haptic(.generic)
    }

    func toggleLang() {
        let next = lang.toggled
        haptic(.generic)
        isLangDipping = true
        Task {
            try? await Task.sleep(nanoseconds: 145_000_000)
            lang = next
            UserDefaults.standard.set(next.rawValue, forKey: "zp.lang")
            try? await Task.sleep(nanoseconds: 185_000_000)
            isLangDipping = false
        }
    }

    func toggleMenuBarSpeed() {
        showMenuBarSpeed.toggle()
        UserDefaults.standard.set(showMenuBarSpeed, forKey: "zp.menuBarSpeed")
        haptic(.alignment)
    }

    // MARK: - In-App Self Update

    func checkForUpdates(userInitiated: Bool) {
        guard let cred = credential, !updateState.isBusy else { return }
        if userInitiated {
            updateState = .checking
            haptic(.alignment)
        }
        Task {
            do {
                let info = try await panelClient.fetchLatestMacApp(credential: cred)
                AppUpdater.log("checkForUpdates ready=\(info.ready.map(String.init) ?? "nil") remote=\(info.version) local=\(Self.appVersion) reason=\(info.reason ?? "")")
                if info.isReadyForUpdate, AppUpdater.isNewer(remote: info.version, local: Self.appVersion) {
                    availableUpdateSha256 = info.sha256
                    availableUpdateManifestPath = info.manifest_path
                    availableUpdateAssetName = info.asset_name
                    updateState = .available(version: info.version, downloadPath: info.download_path ?? "/c/mac/app/download")
                    if userInitiated {
                        showNotice(lang == .en ? "New version v\(info.version) available" : "发现新版本 v\(info.version)，可一键更新")
                    }
                } else {
                    updateState = .idle
                    if userInitiated {
                        if info.ready == false {
                            let detail = (info.reason?.isEmpty == false) ? info.reason! : "新版本更新包尚未就绪，请稍后再试"
                            showNotice(lang == .en ? "Update package is not ready yet" : detail)
                        } else {
                            showNotice(lang == .en ? "ZeroProxy v\(Self.appVersion) is up to date" : "当前 v\(Self.appVersion) 已是最新版本")
                        }
                    }
                }
            } catch {
                AppUpdater.log("checkForUpdates failed: \(error.localizedDescription)")
                if userInitiated {
                    updateState = .idle
                    showNotice(lang == .en ? "Update check failed: \(error.localizedDescription)" : "检查更新失败：\(error.localizedDescription)")
                }
            }
        }
    }

    func performSelfUpdate() {
        guard let cred = credential,
              case .available(let version, let path) = updateState else { return }
        haptic(.alignment)
        updateState = .downloading(version: version, progress: 0)
        AppUpdater.log("performSelfUpdate triggered: current=v\(Self.appVersion) target=v\(version) path=\(path)")

        Task { [weak self] in
            guard let self else { return }
            do {
                var manifestData: Data?
                do {
                    manifestData = try await self.panelClient.fetchReleaseManifest(
                        credential: cred,
                        manifestPath: self.availableUpdateManifestPath
                    )
                    AppUpdater.log("fetched release manifest bytes=\(manifestData?.count ?? 0)")
                } catch {
                    AppUpdater.log("fetchReleaseManifest failed: \(error.localizedDescription)")
                }
                let targetAsset = self.availableUpdateAssetName ?? "ZeroProxy-macOS-\(PanelClient.cpuArch()).zip"
                let staged = try await self.updater.downloadAndVerify(
                    credential: cred,
                    downloadPath: path,
                    expectedSha256: self.availableUpdateSha256,
                    manifestData: manifestData,
                    assetName: targetAsset,
                    expectedVersion: version,
                    currentVersion: Self.appVersion
                ) { [weak self] frac in
                    Task { @MainActor in
                        guard let self else { return }
                        if case .downloading(let v, _) = self.updateState {
                            self.updateState = .downloading(version: v, progress: frac)
                        }
                    }
                }
                updateState = .verifying(version: version)
                try? await Task.sleep(nanoseconds: 200_000_000)

                updateState = .installing(version: version)
                let wasConnected = phase == .connected || phase == .reconnecting
                if wasConnected {
                    UserDefaults.standard.set(true, forKey: "zp.autoReconnectOnce")
                }

                // Launch the detached swap script FIRST: it waits for this PID to exit
                // before touching the bundle, so teardown order relative to the swap is
                // preserved — and if the script launch itself fails, the catch path below
                // leaves timers/watchers alive instead of running zombie.
                try updater.launchAtomicSwapAndRelaunch(
                    stagingRoot: staged.stagingRoot,
                    stagedApp: staged.stagedApp,
                    expectedVersion: version
                )
                // Tear down system proxy & sing-box cleanly before termination
                cleanupBeforeTermination()
                NSApp.terminate(nil)
            } catch {
                AppUpdater.log("performSelfUpdate failed: \(error.localizedDescription)")
                updateState = .available(version: version, downloadPath: path)
                showNotice(lang == .en ? "Update failed: \(noticeFor(error))" : "更新未完成：\(noticeFor(error))")
            }
        }
    }

    func openPanelInBrowser() {
        guard let raw = credential?.panelURL,
              PairingTicket.isSafePanelURL(raw),
              let url = URL(string: raw) else { return }
        NSWorkspace.shared.open(url)
    }

    @discardableResult
    private func hotReloadConfig(reason: String) async -> Bool {
        return await withOpLock {
            guard let cred = credential, !isSyncingConfig else { return false }
            isSyncingConfig = true
            defer { isSyncingConfig = false }
            let wasConnected = (phase == .connected)
            let previousConfig = try? Data(contentsOf: cachedConfigURL)
            let panelHost = URL(string: cred.panelURL)?.host ?? cred.domain
            do {
                let fresh = try await panelClient.fetchSingBoxConfig(credential: cred, mode: routingMode, exit: exitMode)
                if phase == .connected {
                    try await engine.start(rawServerConfig: fresh, panelHost: panelHost, takeover: takeoverMode)
                    try? writeCachedConfig(fresh)
                    let mode = takeoverMode
                    let engineRef = engine
                    let extra = panelHost.isEmpty ? [] : [panelHost]
                    let proxyOk = await Task.detached(priority: .userInitiated) { () -> Bool in
                        if mode == .smartProxy {
                            return SystemProxyManager.shared.enableSystemProxy(port: engineRef.mixedPort, extraBypass: extra)
                        }
                        return true
                    }.value
                    if !proxyOk {
                        throw SingBoxEngine.EngineError.proxyTakeoverFailed
                    }
                    await engine.triggerDelayProbe()
                    await refreshProxyTelemetry()
                } else {
                    try? writeCachedConfig(fresh)
                }
                showNotice(reason)
                return true
            } catch PanelClient.ClientError.revoked {
                await disconnectInternal(silent: true)
                KeychainStore.shared.clear()
                try? FileManager.default.removeItem(at: cachedConfigURL)
                credential = nil
                phase = .unpaired
                showNotice(ZPStrings(lang: lang).unboundRemotely())
                return false
            } catch {
                // P1-23: 离线态 syncNow 失败不把 .disconnected 覆盖成 .error
                guard wasConnected && phase == .connected else {
                    showNotice(ZPStrings(lang: lang).syncFailed(noticeFor(error)))
                    return false
                }
                var recovered = false
                if let previousConfig, !previousConfig.isEmpty {
                    do {
                        try await engine.start(rawServerConfig: previousConfig, panelHost: panelHost, takeover: takeoverMode)
                        await engine.triggerDelayProbe()
                        await refreshProxyTelemetry()
                        recovered = true
                    } catch {
                        recovered = false
                    }
                }
                if !recovered {
                    let engineRef = engine
                    await Task.detached(priority: .userInitiated) {
                        SystemProxyManager.shared.disableSystemProxy()
                        engineRef.stop()
                    }.value
                    phase = .error(ZPStrings(lang: lang).syncFailed(noticeFor(error)))
                }
                showNotice(ZPStrings(lang: lang).syncFailed(noticeFor(error)))
                return false
            }
        }
    }

    // MARK: - Self-Healing & Heartbeat

    private func handleNetworkShift() async {
        var shouldTriggerHeartbeat = false
        await withOpLock {
            guard phase == .connected, let cred = credential else { return }
            phase = .reconnecting
            let mode = takeoverMode
            let engineRef = engine
            let panelHost = URL(string: cred.panelURL)?.host ?? cred.domain
            let extra = panelHost.isEmpty ? [] : [panelHost]
            let proxyOk = await Task.detached(priority: .userInitiated) { () -> Bool in
                if mode == .smartProxy {
                    return SystemProxyManager.shared.enableSystemProxy(port: engineRef.mixedPort, extraBypass: extra)
                }
                return true
            }.value
            if !engine.isRunning || !proxyOk {
                await recoverAfterDropLocked(reason: ZPStrings(lang: lang).networkRecovered())
                return
            }
            await engine.triggerDelayProbe()
            // P1-23: 复查仍在 .reconnecting 才落位 .connected, 防止用户已断开时被复活
            guard phase == .reconnecting else { return }
            // P1-24: 先落位 .connected 再刷遥测, 否则 refreshProxyTelemetry 首行 guard 会短路
            phase = .connected
            await refreshProxyTelemetry()
            shouldTriggerHeartbeat = true
        }
        if shouldTriggerHeartbeat {
            await sendHeartbeatTick()
        }
    }

    private func recoverAfterDrop(reason: String) async {
        await withOpLock {
            await recoverAfterDropLocked(reason: reason)
        }
    }

    private func recoverAfterDropLocked(reason: String) async {
        guard credential != nil, !isRecovering else { return }
        isRecovering = true
        defer { isRecovering = false }
        phase = .reconnecting
        let engineRef = engine
        await Task.detached(priority: .userInitiated) {
            SystemProxyManager.shared.disableSystemProxy()
            engineRef.stop()
        }.value
        try? await Task.sleep(nanoseconds: 500_000_000)
        await connectInternal()
        if phase == .connected {
            showNotice(reason)
        }
    }

    private func startBackgroundTimers() {
        heartbeatTimer = Timer.scheduledTimer(withTimeInterval: 25, repeats: true) { [weak self] _ in
            Task { @MainActor in
                await self?.sendHeartbeatTick()
            }
        }
        proxyPollTimer = Timer.scheduledTimer(withTimeInterval: 8, repeats: true) { [weak self] _ in
            Task { @MainActor in
                await self?.refreshProxyTelemetry()
            }
        }
    }

    private func refreshProxyTelemetry() async {
        guard phase == .connected else { return }
        // 8s 一次的内核存活检查: TUN 进程崩溃没有 terminationHandler (root/nohup 启动),
        // 以前此时 phase 仍是 .connected、心跳继续报 healthy —— 实际全网已断。
        if !engine.isRunning {
            // recoverAfterDrop 会再取 opLock。热重载 / 网络切换已持锁时必须走
            // 持锁变体，否则 withOpLock 不可重入，界面会永久卡在同步或自愈中。
            let reason = ZPStrings(lang: lang).coreCrashed(-1)
            if opLocked {
                await recoverAfterDropLocked(reason: reason)
            } else {
                await recoverAfterDrop(reason: reason)
            }
            return
        }
        let info = await engine.queryActiveProxy()
        telemetry.activeNode = info.node
        if let ms = info.latencyMs {
            telemetry.latencyMs = ms
        }
    }

    private func sendHeartbeatTick() async {
        guard var cred = credential else { return }
        let isRunning = phase == .connected && engine.isRunning
        var nodeMetricsPayload: [[String: Any]] = []
        if isRunning {
            let snap = await engine.queryNodeMetrics()
            telemetry.activeNode = snap.activeNode
            if let ms = snap.activeLatencyMs {
                telemetry.latencyMs = ms
            }
            nodeMetricsPayload = snap.metrics.map { $0.toJSON() }
        }
        let exitPush = pendingExitPush
        do {
            let reply = try await panelClient.sendHeartbeat(
                credential: cred,
                actual: isRunning,
                appliedRev: cred.configRev,
                activeNode: telemetry.activeNode,
                takeoverMode: takeoverMode,
                appVersion: Self.appVersion,
                nodeMetrics: nodeMetricsPayload,
                netType: networkWatcher.currentNetType,
                setExitMode: exitPush
            )
            if exitPush != nil && pendingExitPush == exitPush {
                pendingExitPush = nil
            }
            if let hasChain = reply.has_chain {
                lastHasChain = hasChain
            }
            if let dc = reply.default_chain {
                lastDefaultChain = dc
            }
            // 面板侧修改本机出口模式时双向同步, 并走 Clash API 零断流热切
            if exitPush == nil, let remoteExit = reply.exit_mode {
                let mapped: ExitMode = ExitMode(rawValue: remoteExit.isEmpty ? "follow" : remoteExit) ?? .follow
                if mapped != exitMode {
                    exitMode = mapped
                    UserDefaults.standard.set(mapped.rawValue, forKey: "zp.exitMode")
                }
            }
            let remoteEffective = reply.exit_effective ?? ""
            let exitChangedRemotely = !remoteEffective.isEmpty && remoteEffective != lastEffectiveExit
            if !remoteEffective.isEmpty {
                lastEffectiveExit = remoteEffective
            }
            // Phase A 零断流热切: 仅当 structural_rev 真正变化 (端口/节点/分流/订阅代际)
            // 才拉配置并重启内核; 仅 preferred_node / ai_hint / exit_mode 变化时走 Clash API PUT 零断流切换。
            let remoteRev = reply.rev ?? ""
            let remoteStructural = reply.structural_rev ?? ""
            var needReload = false
            if !remoteStructural.isEmpty {
                if lastStructuralRev.isEmpty {
                    lastStructuralRev = remoteStructural
                    if !remoteRev.isEmpty && remoteRev != cred.configRev && reply.ai_hint?.enabled != true && !exitChangedRemotely {
                        needReload = true
                    }
                } else if remoteStructural != lastStructuralRev {
                    lastStructuralRev = remoteStructural
                    needReload = true
                }
            } else if !remoteRev.isEmpty && remoteRev != cred.configRev {
                needReload = true
            }
            if !remoteRev.isEmpty && remoteRev != cred.configRev {
                cred.configRev = remoteRev
                credential = cred
                try? KeychainStore.shared.save(cred)
            }
            if needReload && phase == .connected {
                await hotReloadConfig(reason: ZPStrings(lang: lang).configHotSynced())
            } else if phase == .connected {
                if exitChangedRemotely && lastHasChain {
                    let applied = await engine.applyExitMode(remoteEffective, defaultChain: lastDefaultChain)
                    if applied {
                        await refreshProxyTelemetry()
                    } else {
                        await hotReloadConfig(reason: ZPStrings(lang: lang).exitSwitched(exitMode))
                    }
                }
                if let hint = reply.ai_hint,
                   hint.enabled == true,
                   let epoch = hint.epoch,
                   epoch > lastAppliedHintEpoch,
                   let targets = hint.targets,
                   !targets.isEmpty {
                    await applyAiHint(hint, epoch: epoch, targets: targets)
                }
            }
            if let macApp = reply.mac_app,
               macApp.isReadyForUpdate,
               !updateState.isBusy,
               AppUpdater.isNewer(remote: macApp.version, local: Self.appVersion) {
                availableUpdateSha256 = macApp.sha256
                availableUpdateManifestPath = macApp.manifest_path
                availableUpdateAssetName = macApp.asset_name
                updateState = .available(
                    version: macApp.version,
                    downloadPath: macApp.download_path ?? "/c/mac/app/download"
                )
            }
        } catch PanelClient.ClientError.revoked {
            await withOpLock {
                await disconnectInternal(silent: true)
                KeychainStore.shared.clear()
                try? FileManager.default.removeItem(at: cachedConfigURL)
                credential = nil
                phase = .unpaired
                showNotice(ZPStrings(lang: lang).unboundRemotely())
            }
        } catch {
            // Silent on transient network errors; next heartbeat retries automatically.
        }
    }

    private func applyAiHint(_ hint: AiHintReply, epoch: Int, targets: [String: String]) async {
        let fallback = hint.fallback_order ?? []
        var switchedTo: String?
        for (group, target) in targets {
            if let chosen = await engine.selectProxy(group: group, target: target, fallbackOrder: fallback) {
                switchedTo = chosen
            }
        }
        if let chosen = switchedTo {
            lastAppliedHintEpoch = epoch
            await refreshProxyTelemetry()
            let msg = lang == .en
                ? "AI hot-switched new connections to \(chosen) (existing streams kept)"
                : "AI 已零断流切换新连接至 \(chosen)（存量长连接不中断）"
            showNotice(msg)
        }
    }

    private func showNotice(_ text: String) {
        noticeTask?.cancel()
        noticeBanner = text
        noticeTask = Task {
            try? await Task.sleep(nanoseconds: 3_600_000_000)
            if !Task.isCancelled {
                noticeBanner = nil
            }
        }
    }

    /// Bilingual rendering of client-side errors (the app's strings contract: every
    /// user-facing message follows the current ZPLang). Server-provided messages pass
    /// through untouched — the panel owns their localization.
    private func noticeFor(_ error: Error) -> String {
        let s = ZPStrings(lang: lang)
        if let e = error as? PairingTicket.ParseError {
            switch e {
            case .unrecognized: return s.errPairUnrecognized
            case .invalidChecksum: return s.errPairChecksum
            case .expired: return s.errPairExpired
            }
        }
        if let e = error as? PanelClient.ClientError {
            switch e {
            case .badURL: return s.errBadPanelURL
            case .revoked: return s.errRevoked
            case .serverError(_, let msg): return msg
            }
        }
        if let e = error as? SingBoxEngine.EngineError {
            switch e {
            case .binaryMissing: return s.errEngineMissing
            case .invalidConfig(let detail): return SingBoxEngine.humanizeCoreError(detail, lang: lang)
            case .startFailed(let detail): return SingBoxEngine.humanizeCoreError(detail, lang: lang)
            case .privilegedCancelled: return s.errPrivCancelled
            case .portOccupied(let port, let owner): return s.errPortOccupied(port: port, owner: owner)
            case .proxyTakeoverFailed: return s.errProxyTakeover
            }
        }
        if let e = error as? AppUpdater.UpdateError {
            switch e {
            case .badURL: return s.errUpdateURL
            case .serverError(_, let msg): return msg
            case .corruptArchive: return s.errCorruptArchive
            case .verificationFailed(let detail): return s.errVerifyFailed(detail)
            }
        }
        return error.localizedDescription
    }

    private func haptic(_ pattern: NSHapticFeedbackManager.FeedbackPattern) {
        NSHapticFeedbackManager.defaultPerformer.perform(pattern, performanceTime: .now)
    }
}
