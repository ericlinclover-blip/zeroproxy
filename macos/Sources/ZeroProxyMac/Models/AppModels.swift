import CryptoKit
import Foundation

enum ConnectionPhase: Equatable {
    case unpaired
    case disconnected
    case pairing
    case connecting
    case connected
    case disconnecting
    case reconnecting
    case error(String)

    var isActive: Bool {
        switch self {
        case .connected, .reconnecting:
            return true
        default:
            return false
        }
    }

    var isBusy: Bool {
        switch self {
        case .pairing, .connecting, .disconnecting, .reconnecting:
            return true
        default:
            return false
        }
    }

    var headline: String {
        switch self {
        case .unpaired: return "轻触连接你的网络"
        case .disconnected: return "已就绪"
        case .pairing: return "正在建立专属加密通道…"
        case .connecting: return "正在接入最优线路…"
        case .connected: return "安全加密已开启"
        case .disconnecting: return "正在平稳断开…"
        case .reconnecting: return "网络变化，无感自愈中…"
        case .error: return "连接需要关注"
        }
    }

    var subtitle: String {
        switch self {
        case .unpaired: return "零参数自动配置 · 独立设备加密凭据"
        case .disconnected: return "轻触中央开关，即刻进入通透高速网络"
        case .pairing: return "正在与服务器交换一次性设备密钥"
        case .connecting: return "自动优选最低延迟协议并接管系统流量"
        case .connected: return "全协议智能护航 · 后台静默同步"
        case .disconnecting: return "正在恢复系统原始网络设置"
        case .reconnecting: return "检测到网络切换，正在无缝重连"
        case .error(let msg): return msg
        }
    }
}

enum RoutingMode: String, CaseIterable, Identifiable, Codable {
    case smart
    case precision
    case global

    var id: String { rawValue }

    var title: String {
        switch self {
        case .smart: return "智能分流"
        case .precision: return "精细专线"
        case .global: return "全局护航"
        }
    }

    var caption: String {
        switch self {
        case .smart: return "国内直连 · 海外高速"
        case .precision: return "AI / 流媒体独立落地"
        case .global: return "全部流量加密转发"
        }
    }
}

enum ExitMode: String, CaseIterable, Identifiable, Codable {
    case follow
    case entry
    case smart
    case landing

    var id: String { rawValue }

    /// 跟随面板时不传 `exit=`, 让面板默认出口继续生效。
    var queryValue: String? {
        self == .follow ? nil : rawValue
    }

    var title: String {
        switch self {
        case .follow: return "跟随面板"
        case .entry: return "入口直出"
        case .smart: return "智能出口"
        case .landing: return "落地出口"
        }
    }
}

enum TakeoverMode: String, CaseIterable, Identifiable, Codable {
    case smartProxy
    case enhancedTun

    var id: String { rawValue }

    var title: String {
        switch self {
        case .smartProxy: return "无感智能代理"
        case .enhancedTun: return "全局透明接管"
        }
    }

    var caption: String {
        switch self {
        case .smartProxy: return "零密码秒连 · 浏览器与日常 App 丝滑加速"
        case .enhancedTun: return "系统级虚拟网卡 · 覆盖终端与全部 TCP/UDP"
        }
    }
}

struct DeviceCredential: Codable, Equatable {
    var deviceId: String
    var secret: String
    var panelURL: String
    var domain: String
    var deviceName: String
    var insecureTLS: Bool
    var configRev: String
}

struct TelemetrySnapshot: Equatable {
    var activeNode: String = "自动优选"
    var latencyMs: Int?
    var upBytesPerSec: Int64 = 0
    var downBytesPerSec: Int64 = 0
    var totalUpBytes: Int64 = 0
    var totalDownBytes: Int64 = 0
    var connectedSince: Date?
    var rateHistory: [Double] = Array(repeating: 0, count: 28)

    var combinedSpeed: Double {
        Double(max(0, upBytesPerSec + downBytesPerSec))
    }

    /// 0.0 ... 1.0 normalized optical breathing intensity for the orb switch.
    var activityLevel: Double {
        let mbps = combinedSpeed / 1_048_576.0
        if mbps <= 0.005 { return 0.0 }
        return min(1.0, log10(1.0 + mbps * 9.0) / 1.8)
    }
}

struct PairingTicket: Equatable {
    let panelURL: String
    let code: String
    let insecureTLS: Bool
    let domain: String

    enum ParseError: LocalizedError {
        case unrecognized
        case invalidChecksum
        case expired

        var errorDescription: String? {
            switch self {
            case .unrecognized:
                return "无法识别的配对信息，请在 ZeroProxy 面板「设备 → 电脑」点击一键连接或复制配对码。"
            case .invalidChecksum:
                return "配对码校验未通过（可能复制不完整），请重新复制完整配对码。"
            case .expired:
                return "这份配对文件已过期，请在面板重新点击「一键连接我的 Mac」。"
            }
        }
    }

    /// P1-31: 仅允许 http:// / https:// 且带合法 host、无控制字符的面板地址,
    /// 拒绝 file:// / ssh:// / smb:// / javascript: 等危险 scheme 注入。
    static func isSafePanelURL(_ raw: String) -> Bool {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return false }
        if trimmed.unicodeScalars.contains(where: { $0.value < 0x20 || $0.value == 0x7F }) {
            return false
        }
        guard let url = URL(string: trimmed),
              let scheme = url.scheme?.lowercased(),
              (scheme == "http" || scheme == "https"),
              let host = url.host,
              !host.isEmpty else {
            return false
        }
        return true
    }

    static func parse(url: URL) throws -> PairingTicket {
        if url.isFileURL {
            let data = try Data(contentsOf: url)
            return try parseProfileJSON(data)
        }
        guard url.scheme?.lowercased() == "zeroproxy",
              let comps = URLComponents(url: url, resolvingAgainstBaseURL: false) else {
            throw ParseError.unrecognized
        }
        let items = comps.queryItems ?? []
        let panel = items.first(where: { $0.name == "panel" })?.value?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        let code = items.first(where: { $0.name == "code" })?.value?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        let insecure = items.first(where: { $0.name == "insecure" })?.value == "1"
        guard !panel.isEmpty, !code.isEmpty, isSafePanelURL(panel), let host = URL(string: panel)?.host else {
            throw ParseError.unrecognized
        }
        return PairingTicket(panelURL: normalizeBaseURL(panel), code: code, insecureTLS: insecure, domain: host)
    }

    static func parse(text: String) throws -> PairingTicket {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        if trimmed.isEmpty { throw ParseError.unrecognized }
        if trimmed.lowercased().hasPrefix("zeroproxy://"), let url = URL(string: trimmed) {
            return try parse(url: url)
        }
        if trimmed.hasPrefix("{") {
            return try parseProfileJSON(Data(trimmed.utf8))
        }
        let parts = trimmed.split(separator: "~", omittingEmptySubsequences: false).map(String.init)
        guard parts.count == 3, parts[0] == "ZPM1" else {
            throw ParseError.unrecognized
        }
        // P1-31: 校验段须至少 6 位且全部为合法十六进制, 杜绝 ZPM1~<b64>~ 空校验绕过。
        let checksum = parts[2].lowercased()
        guard checksum.count >= 6,
              checksum.unicodeScalars.allSatisfy({
                  ($0.value >= 0x30 && $0.value <= 0x39) || ($0.value >= 0x61 && $0.value <= 0x66)
              }) else {
            throw ParseError.invalidChecksum
        }
        var b64 = parts[1]
            .replacingOccurrences(of: "-", with: "+")
            .replacingOccurrences(of: "_", with: "/")
        let pad = (4 - (b64.count % 4)) % 4
        if pad > 0 { b64 += String(repeating: "=", count: pad) }
        guard let raw = Data(base64Encoded: b64) else {
            throw ParseError.invalidChecksum
        }
        let digest = SHA256.hash(data: raw).map { String(format: "%02x", $0) }.joined()
        guard digest.hasPrefix(checksum) else {
            throw ParseError.invalidChecksum
        }
        struct WirePayload: Decodable {
            let p: String
            let c: String
            let i: Int?
            let d: String?
        }
        // 校验和通过但 JSON 坏: 裸 DecodingError 的 errorDescription 为 nil,
        // 用户侧只会看到空白提示 —— 归入校验未通过 (重新复制即恢复)。
        let decoded: WirePayload
        do {
            decoded = try JSONDecoder().decode(WirePayload.self, from: raw)
        } catch {
            throw ParseError.invalidChecksum
        }
        guard !decoded.p.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
              !decoded.c.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
              isSafePanelURL(decoded.p) else {
            throw ParseError.unrecognized
        }
        let host = decoded.d?.isEmpty == false ? decoded.d! : (URL(string: decoded.p)?.host ?? decoded.p)
        return PairingTicket(
            panelURL: normalizeBaseURL(decoded.p),
            code: decoded.c,
            insecureTLS: (decoded.i ?? 0) == 1,
            domain: host
        )
    }

    private static func parseProfileJSON(_ data: Data) throws -> PairingTicket {
        struct ProfileFile: Decodable {
            let format: String?
            let panel: String
            let domain: String?
            let code: String
            let insecure: Bool?
            let expires_at: Int?
        }
        guard let file = try? JSONDecoder().decode(ProfileFile.self, from: data),
              !file.panel.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
              !file.code.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
              isSafePanelURL(file.panel) else {
            throw ParseError.unrecognized
        }
        if let exp = file.expires_at, exp > 0, Int(Date().timeIntervalSince1970) > exp {
            throw ParseError.expired
        }
        let host = file.domain?.isEmpty == false ? file.domain! : (URL(string: file.panel)?.host ?? file.panel)
        return PairingTicket(
            panelURL: normalizeBaseURL(file.panel),
            code: file.code,
            insecureTLS: file.insecure ?? false,
            domain: host
        )
    }

    private static func normalizeBaseURL(_ raw: String) -> String {
        var s = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        while s.hasSuffix("/") { s.removeLast() }
        return s
    }
}

enum ByteFormatter {
    static func speed(_ bytesPerSec: Int64) -> String {
        let v = Double(max(0, bytesPerSec))
        if v < 1024 { return "\(Int(v)) B/s" }
        if v < 1_048_576 { return String(format: "%.1f KB/s", v / 1024.0) }
        if v < 1_073_741_824 { return String(format: "%.1f MB/s", v / 1_048_576.0) }
        return String(format: "%.2f GB/s", v / 1_073_741_824.0)
    }

    static func compactSpeed(_ bytesPerSec: Int64) -> String {
        let v = Double(max(0, bytesPerSec))
        if v < 1024 { return "0K" }
        if v < 1_048_576 { return String(format: "%.0fK", v / 1024.0) }
        if v < 10_485_760 { return String(format: "%.1fM", v / 1_048_576.0) }
        if v < 1_073_741_824 { return String(format: "%.0fM", v / 1_048_576.0) }
        return String(format: "%.1fG", v / 1_073_741_824.0)
    }

    static func duration(_ since: Date?, now: Date = Date()) -> String {
        guard let since else { return "00:00" }
        let sec = max(0, Int(now.timeIntervalSince(since)))
        let h = sec / 3600
        let m = (sec % 3600) / 60
        let s = sec % 60
        if h > 0 { return String(format: "%d:%02d:%02d", h, m, s) }
        return String(format: "%02d:%02d", m, s)
    }
}
