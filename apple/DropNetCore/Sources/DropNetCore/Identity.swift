// SPDX-License-Identifier: GPL-3.0-or-later
import Foundation
#if canImport(CryptoKit)
import CryptoKit
#else
import Crypto
#endif

public struct InvalidCode: Error {}

func validX(_ key: Data) -> Bool {
    guard key.count == 32, canonical(Array(key)),
          let fixed = try? Curve25519.KeyAgreement.PrivateKey(rawRepresentation: Data(repeating: 85, count: 32)),
          let other = try? Curve25519.KeyAgreement.PublicKey(rawRepresentation: key),
          let secret = try? fixed.sharedSecretFromKeyAgreement(with: other) else { return false }
    return secret.withUnsafeBytes { $0.contains { $0 != 0 } }
}

public struct PublicIdentity: Hashable {
    public let ed: Data
    public let x: Data
    var fingerprint: Data { sha256(Data("DropNet/contact/1".utf8) + ed + x) }
    var id: Data { fingerprint.prefix(16) }

    public init(ed: Data, x: Data) throws {
        guard validX(x), validEd(ed) else { throw InvalidCode() }
        self.ed = Data(ed)
        self.x = Data(x)
    }

    public init(code: String) throws {
        guard code.utf8.count == 96, code.hasPrefix("dropnet:1:") else { throw InvalidCode() }
        let base = code.dropFirst(10).replacingOccurrences(of: "-", with: "+")
            .replacingOccurrences(of: "_", with: "/")
        guard let raw = Data(base64Encoded: base + "=="), raw.count == 64 else { throw InvalidCode() }
        try self.init(ed: raw.prefix(32), x: raw.suffix(32))
        guard self.code == code else { throw InvalidCode() }
    }

    public var code: String {
        "dropnet:1:" + (ed+x).base64EncodedString().dropLast(2)
            .replacingOccurrences(of: "+", with: "-").replacingOccurrences(of: "/", with: "_")
    }

    public var safetyNumber: String {
        let alphabet = Array("ABCDEFGHIJKLMNOPQRSTUVWXYZ234567")
        var output = "", buffer = 0, bits = 0, count = 0
        for byte in fingerprint + Data([0]) {
            buffer = (buffer << 8) | Int(byte)
            bits += 8
            while bits >= 5 {
                bits -= 5
                if count > 0 && count % 4 == 0 { output.append(" ") }
                output.append(alphabet[(buffer >> bits) & 31])
                count += 1
            }
        }
        return output
    }
}

public struct LocalIdentity {
    public let publicIdentity: PublicIdentity
    let signing: Curve25519.Signing.PrivateKey
    let agreement: Curve25519.KeyAgreement.PrivateKey

    public init() throws {
        try self.init(imported: randomBytes(64))
    }

    public init(imported: Data) throws {
        guard imported.count == 64 else { throw InvalidCode() }
        signing = try .init(rawRepresentation: Data(imported.prefix(32)))
        agreement = try .init(rawRepresentation: Data(imported.suffix(32)))
        publicIdentity = try PublicIdentity(ed: signing.publicKey.rawRepresentation, x: agreement.publicKey.rawRepresentation)
    }

    public func export() -> Data { signing.rawRepresentation + agreement.rawRepresentation }
}
