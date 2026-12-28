import Foundation

struct MacAppReleaseInfo: Decodable, Equatable {
    let ready: Bool?
    let version: String
    let download_path: String?
    let manifest_path: String?
    let asset_name: String?
    let sha256: String?
    let reason: String?

    var isReadyForUpdate: Bool {
        (ready ?? true) && !version.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }
}

struct AiHintReply: Decodable, Equatable {
    let epoch: Int?
    let enabled: Bool?
    let mode: String?
    let node_id: String?
    let targets: [String: String]?
    let fallback_order: [String]?
    let reason: String?
    let updated_ts: Int?
    let zero_drop: Bool?
}

struct HeartbeatReply: Decodable {
    let desired: Bool?
    let rev: String?
    let structural_rev: String?
    let name: String?
    let template: String?
    let exit_mode: String?
    let exit_effective: String?
    let has_chain: Bool?
    let default_chain: String?
    let mac_app: MacAppReleaseInfo?
    let ai_hint: AiHintReply?
}

final class PanelClient {
    enum ClientError: LocalizedError {
        case badURL
        case serverError(Int, String)
        case revoked

        var errorDescription: String? {
            switch self {
            case .badURL: return "面板地址无效"
            case .revoked: return "该设备已在面板中被解绑，请重新绑定。"
            case .serverError(_, let msg): return msg
            }
        }
    }

    private final class SelfSignedDelegate: NSObject, URLSessionDelegate {
        let allowInsecure: Bool
        init(allowInsecure: Bool) { self.allowInsecure = allowInsecure }

        func urlSession(
            _ session: URLSession,
            didReceive challenge: URLAuthenticationChallenge,
            completionHandler: @escaping (URLSession.AuthChallengeDisposition, URLCredential?) -> Void
        ) {
            if allowInsecure,
               challenge.protectionSpace.authenticationMethod == NSURLAuthenticationMethodServerTrust,
               let trust = challenge.protectionSpace.serverTrust {
                completionHandler(.useCredential, URLCredential(trust: trust))
                return
            }
            completionHandler(.performDefaultHandling, nil)
        }
    }

    // PERF-5: 长生命周期池化 session (按 insecure+timeout 分桶), 心跳/遥测复用
    // 连接与 TLS 会话, 不再每请求新建/销毁。调用方不得 invalidate 池中 session。
    private static var sessionPool: [String: URLSession] = [:]
    private static let poolLock = NSLock()

    private func makeSession(insecure: Bool, timeout: TimeInterval = 20) -> URLSession {
        let key = "\(insecure)-\(timeout)"
        Self.poolLock.lock()
        defer { Self.poolLock.unlock() }
        if let pooled = Self.sessionPool[key] { return pooled }
        let config = URLSessionConfiguration.ephemeral
        config.timeoutIntervalForRequest = timeout
        config.timeoutIntervalForResource = timeout + 10
        config.requestCachePolicy = .reloadIgnoringLocalCacheData
        // Always bypass system proxy when speaking directly to the ZeroProxy panel
        // so pairing, subscription refresh, and heartbeats never deadlock on a switching tunnel.
        config.connectionProxyDictionary = [:]
        let session = URLSession(configuration: config, delegate: SelfSignedDelegate(allowInsecure: insecure), delegateQueue: nil)
        Self.sessionPool[key] = session
        return session
    }

    func pair(ticket: PairingTicket, appVersion: String) async throws -> DeviceCredential {
        guard let url = URL(string: "\(ticket.panelURL)/c/pair") else {
            throw ClientError.badURL
        }
        var req = URLRequest(url: url)
        req.httpMethod = "POST"
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        let body: [String: String] = [
            "code": ticket.code,
            "kind": "desktop",
            "hostname": Host.current().localizedName ?? "Mac",
            "model": Self.hardwareModel(),
            "arch": Self.cpuArch(),
            "os": Self.osSummary(),
            "version": appVersion,
        ]
        req.httpBody = try JSONSerialization.data(withJSONObject: body)

        let session = makeSession(insecure: ticket.insecureTLS)
        let (data, resp) = try await session.data(for: req)
        try validateHTTP(resp: resp, data: data)

        struct PairResp: Decodable {
            let id: String
            let secret: String
            let name: String?
            let domain: String?
            let rev: String?
        }
        let decoded = try JSONDecoder().decode(PairResp.self, from: data)
        let domain = (decoded.domain?.isEmpty == false ? decoded.domain! : ticket.domain)
        return DeviceCredential(
            deviceId: decoded.id,
            secret: decoded.secret,
            panelURL: ticket.panelURL,
            domain: domain,
            deviceName: decoded.name ?? (Host.current().localizedName ?? "Mac"),
            insecureTLS: ticket.insecureTLS,
            configRev: decoded.rev ?? ""
        )
    }

    func fetchSingBoxConfig(credential: DeviceCredential, mode: RoutingMode, exit: ExitMode = .follow) async throws -> Data {
        var base = "\(credential.panelURL)/c/sub/\(credential.deviceId)?format=singbox-next&rules=\(mode.rawValue)"
        if let exitQuery = exit.queryValue {
            base += "&exit=\(exitQuery)"
        }
        guard let url = URL(string: base) else { throw ClientError.badURL }
        var req = URLRequest(url: url)
        req.httpMethod = "GET"
        req.setValue("Bearer \(credential.secret)", forHTTPHeaderField: "Authorization")
        req.setValue("application/json", forHTTPHeaderField: "Accept")

        let session = makeSession(insecure: credential.insecureTLS, timeout: 25)
        let (data, resp) = try await session.data(for: req)
        try validateHTTP(resp: resp, data: data)
        return data
    }

    func sendHeartbeat(
        credential: DeviceCredential,
        actual: Bool,
        appliedRev: String,
        activeNode: String,
        takeoverMode: TakeoverMode,
        appVersion: String,
        nodeMetrics: [[String: Any]] = [],
        netType: String = "",
        setExitMode: String? = nil
    ) async throws -> HeartbeatReply {
        guard let url = URL(string: "\(credential.panelURL)/c/report") else {
            throw ClientError.badURL
        }
        var req = URLRequest(url: url)
        req.httpMethod = "POST"
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.setValue("Bearer \(credential.secret)", forHTTPHeaderField: "Authorization")

        var payload: [String: Any] = [
            "device": credential.deviceId,
            "actual": actual,
            "rev": appliedRev,
            "applied_rev": appliedRev,
            "healthy": actual,
            "version": appVersion,
            "arch": Self.cpuArch(),
            "os": Self.osSummary(),
            "model": Self.hardwareModel(),
            "report": [
                "mode": takeoverMode == .enhancedTun ? "tun" : "system-proxy",
                "node": activeNode,
                "covered": takeoverMode == .enhancedTun ? "full" : "apps",
            ],
        ]
        if !netType.isEmpty {
            payload["net_type"] = netType
        }
        if !nodeMetrics.isEmpty {
            payload["node_metrics"] = nodeMetrics
        }
        if let setExitMode {
            payload["set_exit_mode"] = setExitMode
        }
        req.httpBody = try JSONSerialization.data(withJSONObject: payload)

        let session = makeSession(insecure: credential.insecureTLS, timeout: 12)
        let (data, resp) = try await session.data(for: req)
        try validateHTTP(resp: resp, data: data)
        return try JSONDecoder().decode(HeartbeatReply.self, from: data)
    }

    func fetchLatestMacApp(credential: DeviceCredential) async throws -> MacAppReleaseInfo {
        guard let url = URL(string: "\(credential.panelURL)/c/mac/app/latest?device=\(credential.deviceId)&arch=\(Self.cpuArch())") else {
            throw ClientError.badURL
        }
        var req = URLRequest(url: url)
        req.httpMethod = "GET"
        req.setValue("Bearer \(credential.secret)", forHTTPHeaderField: "Authorization")

        let session = makeSession(insecure: credential.insecureTLS, timeout: 12)
        let (data, resp) = try await session.data(for: req)
        try validateHTTP(resp: resp, data: data)
        return try JSONDecoder().decode(MacAppReleaseInfo.self, from: data)
    }

    func fetchReleaseManifest(credential: DeviceCredential, manifestPath: String? = nil) async throws -> Data {
        let rawPath = (manifestPath ?? "/c/mac/app/manifest").trimmingCharacters(in: .whitespacesAndNewlines)
        let safePath = rawPath.hasPrefix("/c/mac/") && !rawPath.contains("..") && !rawPath.contains("://")
            ? rawPath
            : "/c/mac/app/manifest"
        guard let url = URL(string: "\(credential.panelURL)\(safePath)?device=\(credential.deviceId)&arch=\(Self.cpuArch())") else {
            throw ClientError.badURL
        }
        var req = URLRequest(url: url)
        req.httpMethod = "GET"
        req.setValue("Bearer \(credential.secret)", forHTTPHeaderField: "Authorization")

        let session = makeSession(insecure: credential.insecureTLS, timeout: 15)
        let (data, resp) = try await session.data(for: req)
        try validateHTTP(resp: resp, data: data)
        return data
    }

    private func validateHTTP(resp: URLResponse, data: Data) throws {
        guard let http = resp as? HTTPURLResponse else { return }
        if (200 ..< 300).contains(http.statusCode) { return }
        if http.statusCode == 403 {
            let msg = parseErrorMessage(data) ?? ""
            if msg.contains("凭据") { throw ClientError.revoked }
        }
        let message = parseErrorMessage(data) ?? "服务器返回异常状态 (\(http.statusCode))"
        throw ClientError.serverError(http.statusCode, message)
    }

    private func parseErrorMessage(_ data: Data) -> String? {
        if let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
           let err = obj["error"] as? String, !err.isEmpty {
            return err
        }
        return nil
    }

    static func cpuArch() -> String {
        #if arch(arm64)
        return "arm64"
        #else
        return "amd64"
        #endif
    }

    static func osSummary() -> String {
        let v = ProcessInfo.processInfo.operatingSystemVersion
        return "macOS \(v.majorVersion).\(v.minorVersion)"
    }

    static func hardwareModel() -> String {
        var size = 0
        sysctlbyname("hw.model", nil, &size, nil, 0)
        guard size > 0 else { return "Mac" }
        var buf = [CChar](repeating: 0, count: size)
        sysctlbyname("hw.model", &buf, &size, nil, 0)
        return String(cString: buf)
    }
}
