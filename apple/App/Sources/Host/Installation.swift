// SPDX-License-Identifier: GPL-3.0-or-later
import DropNetCore
import DropNetLinks
import Foundation

enum IdentityProblem {
    /// The keys are gone for good; the user may confirm a new identity, which contacts have to verify again.
    case lost
    /// They may be readable again: nothing must be replaced.
    case unreadable
}

/// Files and keys of this installation. Called on the engine's queue.
final class Installation {
    /// The files or the keys cannot be read yet, usually because the device has not been unlocked since it was started.
    struct Locked: Error {}
    private struct Unexpected: Error {}

    private static let identity = "identity"
    private let folder: URL
    private let keychain: Keychain
    private let settings: UserDefaults

    init(folder: URL, keychain: Keychain, settings: UserDefaults) {
        self.folder = folder; self.keychain = keychain; self.settings = settings
    }

    static func standard(_ settings: UserDefaults) throws -> Installation {
        let support = try FileManager.default.url(for: .applicationSupportDirectory, in: .userDomainMask,
                                                  appropriateFor: nil, create: true)
        return Installation(folder: support.appendingPathComponent("DropNet", isDirectory: true),
                            keychain: Keychain(service: "org.dropnet.app"), settings: settings)
    }

    private var database: URL { folder.appendingPathComponent("dropnet4.sqlite") }
    /// Safety number of the identity made here. Readable even before the first unlock.
    private var note: URL { folder.appendingPathComponent("identity.txt") }
    /// Readable only after the first unlock, like the database.
    private var probe: URL { folder.appendingPathComponent("unlocked") }
    private var eraseNote: URL { folder.appendingPathComponent("erasing") }

    func open(replaceLost: Bool, wall: @escaping () -> Int64,
              elapsed: @escaping () -> Int64) throws -> (NodeAPI, IdentityProblem?) {
        // Until the Keychain has answered, a new installation leaves nothing on the disk.
        if !installed, !FileManager.default.fileExists(atPath: eraseNote.path), keychain.read(Self.identity).0 == .refused {
            throw Locked()
        }
        try prepare()
        guard unlocked() else { throw Locked() }
        if FileManager.default.fileExists(atPath: eraseNote.path) { try erase(); try prepare(); guard unlocked() else { throw Locked() } }
        let (identity, problem) = try loadIdentity(replaceLost: replaceLost)
        let node = try Node.open(database: database.path, identity: identity, vault: keychain, wall: wall, elapsed: elapsed)
        return (node, problem)
    }

    /// The note comes first: an erase that is interrupted goes on at the next start.
    func erase() throws {
        try prepare()
        try write(Data(), eraseNote, .none)
        try keychain.deleteAll()
        let files = try FileManager.default.contentsOfDirectory(at: folder, includingPropertiesForKeys: nil)
        for file in files where file.lastPathComponent != eraseNote.lastPathComponent {
            try FileManager.default.removeItem(at: file)
        }
        forgetSettings()
        try FileManager.default.removeItem(at: eraseNote)
    }

    /// The consent belongs to this installation. Settings can also come back from a backup, without the rest.
    private func forgetSettings() {
        for key in ["welcomed", "participating", "keepActive"] { settings.removeObject(forKey: key) }
    }

    private var noted: Bool { FileManager.default.fileExists(atPath: note.path) }
    private var installed: Bool { noted || FileManager.default.fileExists(atPath: database.path) }

    private func prepare() throws {
        var attributes: [FileAttributeKey: Any] = [.posixPermissions: 0o700]
        #if os(iOS)
        // New files in the folder, also those that SQLite makes beside the database, get the same protection.
        attributes[.protectionKey] = FileProtectionType.completeUntilFirstUserAuthentication
        #endif
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true, attributes: attributes)
        var values = URLResourceValues()
        values.isExcludedFromBackup = true
        var folder = folder
        try folder.setResourceValues(values)
    }

    private func unlocked() -> Bool {
        #if os(iOS)
        if FileManager.default.fileExists(atPath: probe.path) { return (try? Data(contentsOf: probe)) != nil }
        return (try? write(Data([1]), probe, .completeUntilFirstUserAuthentication)) != nil
        #else
        return true
        #endif
    }

    private enum Protection { case none, completeUntilFirstUserAuthentication }

    private func write(_ data: Data, _ file: URL, _ protection: Protection) throws {
        var options: Data.WritingOptions = [.atomic]
        #if os(iOS)
        switch protection {
        case .none: options.insert(.noFileProtection)
        case .completeUntilFirstUserAuthentication: options.insert(.completeFileProtectionUntilFirstUserAuthentication)
        }
        #endif
        try data.write(to: file, options: options)
    }

    private func loadIdentity(replaceLost: Bool) throws -> (LocalIdentity?, IdentityProblem?) {
        let noted = noted
        let (answer, secret, _) = keychain.read(Self.identity)
        switch identityStep(answer, installed: installed, unlocked: true) {
        case .use:
            guard let secret, let identity = try? LocalIdentity(imported: secret) else { return (nil, .unreadable) }
            let number = Data(identity.publicIdentity.safetyNumber.utf8)
            if noted {
                guard let old = try? Data(contentsOf: note), old == number else { return (nil, .unreadable) }
            } else { try write(number, note, .none) }
            return (identity, nil)
        case .unreadable: return (nil, .unreadable)
        case .wait: throw Locked()
        case .lost:
            guard replaceLost else { return (nil, .lost) }
            // Removed first: if this stops halfway, the old number must not refuse the new identity.
            if noted { try FileManager.default.removeItem(at: note) }
            return (try createIdentity(), nil)
        case .create:
            // The Keychain outlives the app: what an earlier installation left there belongs to nobody.
            try keychain.deleteAll()
            forgetSettings()
            return (try createIdentity(), nil)
        }
    }

    private func createIdentity() throws -> LocalIdentity {
        let identity = try LocalIdentity()
        try keychain.save(name: Self.identity, secret: identity.export())
        // Read back once, so that a Keychain that does not work is noticed now.
        guard let secret = try keychain.load(name: Self.identity),
              try LocalIdentity(imported: secret).publicIdentity == identity.publicIdentity else { throw Unexpected() }
        try write(Data(identity.publicIdentity.safetyNumber.utf8), note, .none)
        return identity
    }
}
