import Foundation
import Security

/// Stores secrets (public API key, prompt-rewriter provider key) in the macOS Keychain.
/// `config.json` only ever stores a `keychain:<service>` reference (design doc §19.3) —
/// the actual secret value never touches disk.
enum KeychainService {
    private static let account = "MovieBar"

    /// `apiKeyRef` values look like "keychain:com.yukiorita.MovieBar.rewriter".
    static func service(fromRef ref: String) -> String {
        ref.hasPrefix("keychain:") ? String(ref.dropFirst("keychain:".count)) : ref
    }

    static func makeRef(service: String) -> String {
        "keychain:\(service)"
    }

    static func set(service: String, value: String) {
        let data = Data(value.utf8)
        var query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
        ]
        SecItemDelete(query as CFDictionary)
        query[kSecValueData as String] = data
        SecItemAdd(query as CFDictionary, nil)
    }

    static func get(service: String) -> String? {
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
            kSecReturnData as String: true,
            kSecMatchLimit as String: kSecMatchLimitOne,
        ]
        var item: CFTypeRef?
        let status = SecItemCopyMatching(query as CFDictionary, &item)
        guard status == errSecSuccess, let data = item as? Data else { return nil }
        return String(data: data, encoding: .utf8)
    }

    static func delete(service: String) {
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
        ]
        SecItemDelete(query as CFDictionary)
    }
}
