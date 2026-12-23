// SPDX-License-Identifier: GPL-3.0-or-later
import DropNetCore
import DropNetLinks
import Foundation
import Security

/// Private keys in the Keychain: readable after the first unlock of the device, never synchronized, never in a backup
/// that can be restored on another device. iOS keeps them when the app is removed: "Erase everything" deletes them.
final class Keychain: KeyVault {
    struct Failure: Error { let status: OSStatus }
    private struct TooMany: Error {}

    private let service: String
    /// macOS gives the Keychain with data protection only to apps signed by a registered developer; others get the
    /// login keychain, which macOS protects with the password of the user.
    private let dataProtection: Bool

    init(service: String) {
        self.service = service
        #if os(macOS)
        var query = Self.query(service, nil, true)
        query[kSecReturnAttributes as String] = true
        dataProtection = SecItemCopyMatching(query as CFDictionary, nil) != errSecMissingEntitlement
        #else
        dataProtection = true
        #endif
    }

    private static func query(_ service: String, _ name: String?, _ dataProtection: Bool) -> [String: Any] {
        var query: [String: Any] = [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: service]
        if let name { query[kSecAttrAccount as String] = name }
        if dataProtection {
            query[kSecUseDataProtectionKeychain as String] = true
            query[kSecAttrSynchronizable as String] = false
        }
        return query
    }

    func save(name: String, secret: Data) throws {
        var item = Self.query(service, name, dataProtection)
        item[kSecValueData as String] = secret
        if dataProtection { item[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly }
        var status = SecItemAdd(item as CFDictionary, nil)
        if status == errSecDuplicateItem {
            status = SecItemUpdate(Self.query(service, name, dataProtection) as CFDictionary,
                                   [kSecValueData as String: secret] as CFDictionary)
        }
        guard status == errSecSuccess else { throw Failure(status: status) }
    }

    func load(name: String) throws -> Data? {
        let (answer, secret, status) = read(name)
        if answer == .refused { throw Failure(status: status) }
        return secret
    }

    /// Tells "there is none" from "no answer now".
    func read(_ name: String) -> (KeychainAnswer, Data?, OSStatus) {
        var query = Self.query(service, name, dataProtection)
        query[kSecReturnData as String] = true
        query[kSecMatchLimit as String] = kSecMatchLimitOne
        var found: CFTypeRef?
        let status = SecItemCopyMatching(query as CFDictionary, &found)
        switch status {
        case errSecSuccess:
            guard let secret = found as? Data else { return (.refused, nil, status) }
            return (.found, secret, status)
        case errSecItemNotFound: return (.missing, nil, status)
        default: return (.refused, nil, status)
        }
    }

    func delete(name: String) throws { try remove(Self.query(service, name, dataProtection)) }

    func deleteAll() throws {
        // The login keychain of macOS may delete one item at a time.
        for _ in 0..<1_000 {
            if try !remove(Self.query(service, nil, dataProtection)) { return }
        }
        throw TooMany()
    }

    /// False when there was nothing.
    @discardableResult
    private func remove(_ query: [String: Any]) throws -> Bool {
        let status = SecItemDelete(query as CFDictionary)
        guard status == errSecSuccess || status == errSecItemNotFound else { throw Failure(status: status) }
        return status == errSecSuccess
    }
}
