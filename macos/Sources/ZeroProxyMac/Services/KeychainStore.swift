import Foundation
import Security

final class KeychainStore {
    static let shared = KeychainStore()

    private let service = "com.zeroproxy.mac.credentials"
    private let account = "device-credential-v1"

    private init() {}

    func save(_ credential: DeviceCredential) throws {
        let data = try JSONEncoder().encode(credential)
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
        ]
        // 先原地更新, 没有条目再新增 —— 旧实现先 Delete 再 Add, Add 失败 (钥匙串锁/
        // 配额/磁盘满) 时旧凭据已经被删掉, 重启后直接变成"未绑定"。
        let update: [String: Any] = [kSecValueData as String: data]
        var status = SecItemUpdate(query as CFDictionary, update as CFDictionary)
        if status == errSecItemNotFound {
            var attrs = query
            attrs[kSecValueData as String] = data
            attrs[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
            status = SecItemAdd(attrs as CFDictionary, nil)
        }
        guard status == errSecSuccess else {
            throw NSError(
                domain: "ZeroProxyKeychain",
                code: Int(status),
                userInfo: [NSLocalizedDescriptionKey: "无法将设备凭据安全保存到钥匙串 (\(status))"]
            )
        }
    }

    func load() -> DeviceCredential? {
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
            kSecReturnData as String: true,
            kSecMatchLimit as String: kSecMatchLimitOne,
        ]
        var result: AnyObject?
        let status = SecItemCopyMatching(query as CFDictionary, &result)
        guard status == errSecSuccess, let data = result as? Data else {
            return nil
        }
        return try? JSONDecoder().decode(DeviceCredential.self, from: data)
    }

    func clear() {
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
        ]
        SecItemDelete(query as CFDictionary)
    }
}
