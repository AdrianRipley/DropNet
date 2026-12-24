// SPDX-License-Identifier: GPL-3.0-or-later
import Foundation
#if canImport(CryptoKit)
import CryptoKit
#else
import Crypto
#endif

let hourMS: Int64 = 3_600_000
func live(_ expiry: Int64, _ hour: Int64) -> Bool { hour < expiry && expiry <= hour + 192 }
func sha256(_ data: Data) -> Data { Data(SHA256.hash(data: data)) }
func randomBytes(_ count: Int) -> Data {
    var rng = SystemRandomNumberGenerator()
    return Data((0..<count).map { _ in rng.next() as UInt8 })
}

func be(_ value: Int64, _ width: Int = 4) -> Data {
    withUnsafeBytes(of: value.bigEndian) { Data($0.suffix(width)) }
}

func number(_ bytes: Data) -> Int64 { bytes.reduce(0) { ($0 << 8) | Int64($1) } }

/// The text, or nil if the bytes are not valid UTF-8. `String(validating:as:)` needs iOS 18 and macOS 15.
func strictUTF8(_ bytes: Data) -> String? {
    let text = String(decoding: bytes, as: UTF8.self) // a wrong byte becomes U+FFFD, so the bytes no longer match
    return text.utf8.elementsEqual(bytes) ? text : nil
}

enum Rejection: String, Error {
    case MALFORMED, PADDING, NOT_MINE, CREATED, TOKEN, UNKNOWN_SENDER, SIGNATURE
}

struct Reader {
    var data: Data
    mutating func take(_ n: Int) throws -> Data {
        guard n >= 0, n <= data.count else { throw Rejection.MALFORMED }
        defer { data = data.dropFirst(n) }
        return Data(data.prefix(n))
    }
    mutating func byte() throws -> UInt8 { try take(1)[0] }
    mutating func int(_ width: Int) throws -> Int64 { try number(take(width)) }
}

private func commit(_ token: Data) -> Data { sha256(Data("DropNet/ack/4".utf8) + token).prefix(16) }

struct Item {
    let raw, id: Data
    let expires: Int64
    var tag: UInt8 { raw[0] }
    var isReceipt: Bool { tag == 0xa4 }
    var bodyHash: Data { isReceipt ? Data(raw[5..<37]) : sha256(raw.dropFirst(21)) }

    init(_ input: Data) throws {
        let header, digest: Data
        switch (input.count, input.first) {
        case (53, 0xa4):
            let bytes = Data(input)
            header = Data([0xd4]) + commit(bytes.suffix(16)) + bytes[1..<5]
            digest = Data(bytes[5..<37])
        case (501, 0xd4), (1013, 0xd4):
            header = Data(input.prefix(21))
            digest = sha256(input.dropFirst(21))
        default: throw Rejection.MALFORMED
        }
        raw = Data(input)
        expires = number(header.suffix(4))
        id = sha256(Data("DropNet/id/4".utf8) + header + digest).prefix(16)
    }

    func receipt(_ secret: Data) throws -> Item {
        try Item(Data([0xa4]) + be(expires) + bodyHash + secret)
    }

    static func seal(_ text: String, from sender: LocalIdentity, to recipient: PublicIdentity,
                     key: Data, created: Int64, expires: Int64, secret: Data, weekly: Data) throws -> Item {
        let body = Data(text.utf8)
        guard (1...800).contains(body.count), weekly.count == 36, secret.count == 16,
              secret.contains(where: { $0 != 0 }), live(expires, created/hourMS) else { throw Rejection.MALFORMED }
        let header = Data([0xd4]) + commit(secret) + be(expires)
        var plain = Data([1]) + sender.publicIdentity.id + be(created, 6) + secret
        plain += Data([38,1,36]) + weekly + be(Int64(body.count), 2) + body
        let signed = Data("DropNet/sig/4".utf8) + header + recipient.fingerprint + plain
        plain += try sender.signing.signature(for: signed)
        plain += Data(repeating: 0, count: (plain.count <= 432 ? 432 : 944) - plain.count)
        let publicKey = try Curve25519.KeyAgreement.PublicKey(rawRepresentation: key)
        var hpke = try HPKE.Sender(recipientKey: publicKey, ciphersuite: .Curve25519_SHA256_ChachaPoly,
                                   info: Data("DropNet/hpke/4".utf8) + header)
        return try Item(header + hpke.encapsulatedKey + hpke.seal(plain))
    }

    func open(_ me: LocalIdentity, extra: [Data],
              contact: (Data) throws -> PublicIdentity?) throws -> Opened {
        let keys = try extra.map { try Curve25519.KeyAgreement.PrivateKey(rawRepresentation: $0) }
        return try open(me, keys: keys, contact: contact)
    }

    func open(_ me: LocalIdentity, keys: [Curve25519.KeyAgreement.PrivateKey],
              contact: (Data) throws -> PublicIdentity?) throws -> Opened {
        guard !isReceipt else { throw Rejection.MALFORMED }
        let header = raw.prefix(21)
        let info = Data("DropNet/hpke/4".utf8) + header
        for key in [me.agreement] + keys {
            guard let plain = try? decrypt(key, info, Data(raw[21..<53]), Data(raw.dropFirst(53))) else { continue }
            var reader = Reader(data: plain)
            let kind = try reader.byte(), sender = try reader.take(16), created = try reader.int(6)
            let token = try reader.take(16)
            let length = try reader.byte()
            var ext = Reader(data: try reader.take(Int(length)))
            var fields: [UInt8: Data] = [:]
            while !ext.data.isEmpty {
                let tag = try ext.byte(), size = try ext.byte()
                guard fields[tag] == nil else { throw Rejection.MALFORMED }
                fields[tag] = try ext.take(Int(size))
            }
            let size = try reader.int(2)
            let body = try reader.take(Int(size))
            let inner = plain.prefix(plain.count - reader.data.count)
            let signature = try reader.take(64)
            guard (inner.count + 64 <= 432) == (plain.count == 432),
                  reader.data.allSatisfy({ $0 == 0 }) else { throw Rejection.PADDING }
            var text = ""
            if kind == 1 {
                guard (1...800).contains(body.count), let decoded = strictUTF8(body)
                else { throw Rejection.MALFORMED }
                text = decoded
            }
            guard live(expires, created/hourMS) else { throw Rejection.CREATED }
            guard !token.contains(where: { $0 != 0 }) || commit(token) == raw[1..<17] else { throw Rejection.TOKEN }
            guard let pinned = try contact(sender), pinned.id == sender else { throw Rejection.UNKNOWN_SENDER }
            let signed = Data("DropNet/sig/4".utf8) + header + me.publicIdentity.fingerprint + inner
            guard canonicalSignature(signature), let ed = try? Curve25519.Signing.PublicKey(rawRepresentation: pinned.ed),
                  ed.isValidSignature(signature, for: signed) else { throw Rejection.SIGNATURE }
            return Opened(kind: kind, sender: sender, created: created, token: token, fields: fields, text: text)
        }
        throw Rejection.NOT_MINE
    }
}

func decrypt(_ privateKey: Data, _ info: Data, _ enc: Data, _ ciphertext: Data, aad: Data = Data()) throws -> Data {
    let key = try Curve25519.KeyAgreement.PrivateKey(rawRepresentation: privateKey)
    return try decrypt(key, info, enc, ciphertext, aad: aad)
}

private func decrypt(_ key: Curve25519.KeyAgreement.PrivateKey, _ info: Data, _ enc: Data,
                     _ ciphertext: Data, aad: Data = Data()) throws -> Data {
    var hpke = try HPKE.Recipient(privateKey: key, ciphersuite: .Curve25519_SHA256_ChachaPoly,
                                  info: info, encapsulatedKey: enc)
    return try hpke.open(ciphertext, authenticating: aad)
}

struct Opened {
    let kind: UInt8
    let sender: Data
    let created: Int64
    let token: Data
    let fields: [UInt8: Data]
    let text: String
    var wantsReceipt: Bool { kind == 1 && token.contains { $0 != 0 } }
    var weekly: Data? {
        guard let value = fields[1], value.count == 36, validX(value.prefix(32)) else { return nil }
        let last = number(value.suffix(4))
        return (last-335...last).contains(created/hourMS) ? value : nil
    }
}
