import AppKit
import Combine
import Foundation
import SwiftUI

@MainActor
final class ConnectionController: ObservableObject {
    static let appVersion = "1.3.2"

    @Published var phase: ConnectionPhase = .unpaired
    @Published var credential: DeviceCredential?
    @Published var telemetry = TelemetrySnapshot()
    @Published var routingMode: RoutingMode = .smart
    @Published var takeoverMode: TakeoverMode = .smartProxy
    @Published var noticeBanner: String?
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
    private var noticeTask: Task<Void, Never>?

    init() {
        let support = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first!
            .appendingPathComponent("ZeroProxyMac", isDirectory: true)
        try? FileManager.default.createDirectory(at: support, withIntermediateDirectories: true)
        cachedConfigURL = support.appendingPathComponent("cached-singbox.json")

        if let rawRoute = UserDefaults.standard.string(forKey: "zp.routingMode"),
           let savedRoute = RoutingMode(rawValue: rawRoute) {
            routingMode = savedRoute
        }
        if let rawTakeover = UserDefaults.standard.string(forKey: "zp.takeoverMode"),
           let savedTakeover = TakeoverMode(rawValue: rawTakeover) {
            takeoverMode = savedTakeover
        }

        // Crash safety: never leave macOS stuck on a dead proxy from an abnormal exit.
        SystemProxyManager.shared.cleanupStaleProxyIfNeeded()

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

        engine.onUnexpectedExit = { [weak self] code in
            guard let self else { return }
            guard self.phase == .connected || self.phase == .reconnecting else { return }
            Task { @MainActor in
                await self.recoverAfterDrop(reason: "核心异常退出 (\(code))，正在自动恢复…")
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
            showNotice(error.localizedDescription)
        }
    }

    func pairFromText(_ input: String) {
        do {
            let ticket = try PairingTicket.parse(text: input)
            Task { await pair(with: ticket, autoConnect: true) }
        } catch {
            showNotice(error.localizedDescription)
        }
    }

    private func pair(with ticket: PairingTicket, autoConnect: Bool) async {
        guard !phase.isBusy else { return }
        let wasConnected = phase.isActive
        if wasConnected {
            await disconnectInternal(silent: true)
        }
        phase = .pairing
        haptic(.generic)

        do {
            var cred = try await panelClient.pair(ticket: ticket, appVersion: Self.appVersion)
            let configData = try await panelClient.fetchSingBoxConfig(credential: cred, mode: routingMode)
            try configData.write(to: cachedConfigURL, options: .atomic)
            try KeychainStore.shared.save(cred)
            cred.configRev = cred.configRev.isEmpty ? "initial" : cred.configRev
            credential = cred
            phase = .disconnected
            showNotice("已自动完成绑定 · \(cred.domain)")
            if autoConnect {
                await connect()
            }
        } catch {
            phase = credential == nil ? .unpaired : .error(error.localizedDescription)
            showNotice(error.localizedDescription)
        }
    }

    func unpair() {
        Task {
            await disconnectInternal(silent: true)
            KeychainStore.shared.clear()
            try? FileManager.default.removeItem(at: cachedConfigURL)
            credential = nil
            telemetry = TelemetrySnapshot()
            phase = .unpaired
            showNotice("已解除绑定并清除本机密钥")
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
        guard let cred = credential else {
            phase = .unpaired
            return
        }
        guard !phase.isBusy else { return }
        phase = .connecting
        haptic(.alignment)

        do {
            let configData: Data
            do {
                let fetched = try await panelClient.fetchSingBoxConfig(credential: cred, mode: routingMode)
                try? fetched.write(to: cachedConfigURL, options: .atomic)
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
            try await engine.start(rawServerConfig: configData, panelHost: panelHost, takeover: takeoverMode)

            if takeoverMode == .smartProxy {
                let extra = panelHost.isEmpty ? [] : [panelHost]
                SystemProxyManager.shared.enableSystemProxy(port: engine.mixedPort, extraBypass: extra)
            } else {
                SystemProxyManager.shared.disableSystemProxy()
            }

            telemetry = TelemetrySnapshot(connectedSince: Date())
            phase = .connected
            rippleGeneration &+= 1
            haptic(.levelChange)

            // Probe fastest node & report connected state immediately in the background.
            Task {
                await engine.triggerDelayProbe()
                await refreshProxyTelemetry()
                await sendHeartbeatTick()
            }
        } catch {
            SystemProxyManager.shared.disableSystemProxy()
            engine.stop()
            if case PanelClient.ClientError.revoked = error {
                KeychainStore.shared.clear()
                credential = nil
                phase = .unpaired
            } else {
                phase = .error(error.localizedDescription)
            }
            showNotice(error.localizedDescription)
        }
    }

    func disconnect() async {
        guard phase == .connected || phase == .reconnecting || phase == .connecting else { return }
        haptic(.generic)
        await disconnectInternal(silent: false)
    }

    private func disconnectInternal(silent: Bool) async {
        if !silent { phase = .disconnecting }
        SystemProxyManager.shared.disableSystemProxy()
        engine.stop()
        telemetry.upBytesPerSec = 0
        telemetry.downBytesPerSec = 0
        telemetry.connectedSince = nil
        telemetry.rateHistory = Array(repeating: 0, count: 28)
        phase = credential == nil ? .unpaired : .disconnected
        if !silent {
            Task { await sendHeartbeatTick() }
        }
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
        if phase == .connected {
            Task { await hotReloadConfig(reason: "已切换至\(mode.title)") }
        }
    }

    func setTakeoverMode(_ mode: TakeoverMode) {
        guard mode != takeoverMode else { return }
        takeoverMode = mode
        UserDefaults.standard.set(mode.rawValue, forKey: "zp.takeoverMode")
        haptic(.alignment)
        if phase == .connected {
            Task {
                await disconnectInternal(silent: true)
                await connect()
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
                if AppUpdater.isNewer(remote: info.version, local: Self.appVersion) {
                    updateState = .available(version: info.version, downloadPath: info.download_path ?? "/c/mac/app/download")
                    if userInitiated {
                        showNotice(lang == .en ? "New version v\(info.version) available" : "发现新版本 v\(info.version)，可一键更新")
                    }
                } else {
                    updateState = .idle
                    if userInitiated {
                        showNotice(lang == .en ? "ZeroProxy v\(Self.appVersion) is up to date" : "当前 v\(Self.appVersion) 已是最新版本")
                    }
                }
            } catch {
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

        Task { [weak self] in
            guard let self else { return }
            do {
                let staged = try await self.updater.downloadAndVerify(credential: cred, downloadPath: path) { [weak self] frac in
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

                // Tear down system proxy & sing-box cleanly right before atomic swap
                cleanupBeforeTermination()
                try updater.launchAtomicSwapAndRelaunch(stagingRoot: staged.stagingRoot, stagedApp: staged.stagedApp)
                NSApp.terminate(nil)
            } catch {
                updateState = .available(version: version, downloadPath: path)
                showNotice(lang == .en ? "Update failed: \(error.localizedDescription)" : "更新未完成：\(error.localizedDescription)")
            }
        }
    }

    func openPanelInBrowser() {
        guard let raw = credential?.panelURL, let url = URL(string: raw) else { return }
        NSWorkspace.shared.open(url)
    }

    private func hotReloadConfig(reason: String) async {
        guard let cred = credential, !isSyncingConfig else { return }
        isSyncingConfig = true
        defer { isSyncingConfig = false }
        do {
            let fresh = try await panelClient.fetchSingBoxConfig(credential: cred, mode: routingMode)
            try fresh.write(to: cachedConfigURL, options: .atomic)
            if phase == .connected {
                let panelHost = URL(string: cred.panelURL)?.host ?? cred.domain
                try await engine.start(rawServerConfig: fresh, panelHost: panelHost, takeover: takeoverMode)
                if takeoverMode == .smartProxy {
                    let extra = panelHost.isEmpty ? [] : [panelHost]
                    SystemProxyManager.shared.enableSystemProxy(port: engine.mixedPort, extraBypass: extra)
                }
                await engine.triggerDelayProbe()
                await refreshProxyTelemetry()
            }
            showNotice(reason)
        } catch {
            showNotice("同步暂未成功：\(error.localizedDescription)")
        }
    }

    // MARK: - Self-Healing & Heartbeat

    private func handleNetworkShift() async {
        guard phase == .connected, let cred = credential else { return }
        phase = .reconnecting
        if takeoverMode == .smartProxy {
            let panelHost = URL(string: cred.panelURL)?.host ?? cred.domain
            SystemProxyManager.shared.enableSystemProxy(port: engine.mixedPort, extraBypass: panelHost.isEmpty ? [] : [panelHost])
        }
        if !engine.isRunning {
            await recoverAfterDrop(reason: "网络切换后已自动恢复连接")
            return
        }
        await engine.triggerDelayProbe()
        await refreshProxyTelemetry()
        phase = .connected
        await sendHeartbeatTick()
    }

    private func recoverAfterDrop(reason: String) async {
        guard credential != nil else { return }
        phase = .reconnecting
        SystemProxyManager.shared.disableSystemProxy()
        engine.stop()
        try? await Task.sleep(nanoseconds: 500_000_000)
        await connect()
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
        let info = await engine.queryActiveProxy()
        telemetry.activeNode = info.node
        if let ms = info.latencyMs {
            telemetry.latencyMs = ms
        }
    }

    private func sendHeartbeatTick() async {
        guard var cred = credential else { return }
        do {
            let reply = try await panelClient.sendHeartbeat(
                credential: cred,
                actual: phase == .connected,
                appliedRev: cred.configRev,
                activeNode: telemetry.activeNode,
                takeoverMode: takeoverMode,
                appVersion: Self.appVersion
            )
            if let remoteRev = reply.rev, !remoteRev.isEmpty, remoteRev != cred.configRev {
                cred.configRev = remoteRev
                credential = cred
                try? KeychainStore.shared.save(cred)
                if phase == .connected {
                    await hotReloadConfig(reason: "服务器配置已更新，已无感热同步")
                }
            }
            if let macApp = reply.mac_app,
               !updateState.isBusy,
               AppUpdater.isNewer(remote: macApp.version, local: Self.appVersion) {
                updateState = .available(
                    version: macApp.version,
                    downloadPath: macApp.download_path ?? "/c/mac/app/download"
                )
            }
        } catch PanelClient.ClientError.revoked {
            await disconnectInternal(silent: true)
            KeychainStore.shared.clear()
            credential = nil
            phase = .unpaired
            showNotice("此 Mac 已在面板端解除绑定")
        } catch {
            // Silent on transient network errors; next heartbeat retries automatically.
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

    private func haptic(_ pattern: NSHapticFeedbackManager.FeedbackPattern) {
        NSHapticFeedbackManager.defaultPerformer.perform(pattern, performanceTime: .now)
    }
}
