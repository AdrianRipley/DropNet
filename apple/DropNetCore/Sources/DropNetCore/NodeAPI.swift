// SPDX-License-Identifier: GPL-3.0-or-later
import Foundation

/// The node as the screens and the links of the app see it (docs/ARCHITECTURE.md); NodeApi.kt and api.py have the same
/// shape. One queue at a time: the app makes every call on a single serial queue. Times are Unix milliseconds. Arrays
/// are snapshots, never live views.
public protocol NodeAPI: AnyObject {
    /// Nil when the identity could not be loaded: the node then only carries envelopes of others.
    var me: PublicIdentity? { get }
    /// Whether the recipient's side of this node releases delivery receipts.
    var receipts: Bool { get set }
    /// Also reports a failure to persist the setting, so the app can warn the user.
    func saveReceipts(_ value: Bool) throws
    /// Called on the node's queue after something that screens or links may care about has changed.
    var onChange: ((Change) -> Void)? { get set }

    func overview() throws -> Overview
    /// Contacts with at least one message, the most recent first.
    func chats() throws -> [Chat]
    /// The newest `limit` messages of a conversation, oldest first.
    func messages(contact: Int64, limit: Int) throws -> [ChatMessage]
    func markRead(contact: Int64) throws
    /// `days` is 1, 3 or 7. The message is durable and on its way when this returns `.saved`.
    func send(contact: Int64, text: String, days: Int) throws -> SendResult
    /// One separately sealed message per distinct verified contact. Recheck the selection before saving any.
    func send(to recipients: [Contact], text: String, days: Int) throws -> SendResult
    /// Stops all outstanding sends in this chat. Nil if the blocked contact has changed since the user saw it.
    func cancelOutstanding(for shown: Contact) throws -> Int?
    /// Stops an own message and asks carriers to drop it. False if it is no longer on its way.
    func cancel(message: Int64) throws -> Bool
    /// Removes a message from this device only. An own message still on its way must be cancelled first.
    func delete(message: Int64) throws -> Bool

    func contacts() throws -> [Contact]
    /// A contact with the same name (`sameName`) gets the new code: ask first if it is the same person.
    func addContact(name: String, code: String, inPerson: Bool) throws -> (AddResult, Contact?)
    /// `shown` is the key whose safety number the user compared; false if the contact changed meanwhile.
    func verify(contact: Int64, shown: PublicIdentity) throws -> Bool
    func rename(contact: Int64, name: String) throws -> AddResult
    /// Also deletes the conversation.
    func removeContact(_ contact: Int64) throws

    /// Counters for the test report: only names chosen in the code and numbers.
    func counters() throws -> [String: Int64]
    /// Every envelope and receipt carried here, as the content of a `.dropnet` file, and the number of items.
    func export() throws -> (Data, Int)
    /// Takes over a file in short steps, so that links are served between them: each call of the answer handles at
    /// most 16 items and returns the totals so far; nil after the last ones, which are the outcome.
    func importSteps(_ data: Data) throws -> () throws -> Imported?

    /// Nil when this node does not want another encounter now. `neighbour` is a random label, never an address.
    func open(initiator: Bool, neighbour: String, link: LinkKind) throws -> Session?
    /// The engine schedules the next turn. Standalone callers finish the work themselves.
    var requestMaintenance: (() -> Void)? { get set }
    /// One turn of maintenance. Nil means yield to the links, then take another turn.
    func maintenanceStep() throws -> Int64?
}

public extension NodeAPI {
    /// Finish all steps without a queue, for tests and the interoperation driver.
    func maintain() throws -> Int64 {
        while true { if let next = try maintenanceStep() { return next } }
    }

    func saveReceipts(_ value: Bool) throws { receipts = value }

    /// The same as `importSteps` in one go, for tests and short files.
    func importFile(_ data: Data) throws -> Imported {
        var result = Imported(stored: 0, known: 0, refused: 0, damaged: false)
        let next = try importSteps(data)
        while let totals = try next() { result = totals }
        return result
    }
}

public enum LinkKind { case bluetooth, network }

/// `arrived`: a new message for the user. `offer`: something new to give to neighbours. `other`: numbers or states.
public enum Change { case arrived, offer, other }

/// One encounter with one neighbour. Frames are complete frames of protocol 4; the link splits and joins them.
public protocol Session: AnyObject {
    func start()
    func received(_ frame: Data)
    /// Call about once a second while the link is up.
    func tick()
    /// Next frame to send, or nil. Ask only when the previous frame has left: this is how the session sees
    /// that the link is alive. Ask again after `start`, `received` and `tick`.
    func poll() -> Data?
    /// Not nil when the link must be closed, after sending what `poll` still gives.
    var closed: String? { get }
    /// The link is gone. Tells how useful the encounter was, to choose how long to wait before the next one.
    func end() -> Outcome
}

public enum Outcome { case moved, idle, failed }

public struct Overview {
    /// Envelopes of others on board.
    public var carried: Int
    /// Own messages with no storage report, and those with at least one.
    public var waiting: Int
    public var travelling: Int
    public var onWay: Int { waiting + travelling }
    public var capacity: Int
    public var bytes: Int64
    /// Encounters completed in the last hour, and time of the last one.
    public var encounters: Int
    public var lastEncounter: Int64?
    public var unread: Int
    /// Envelopes on board that opened here but whose sender is not a verified contact.
    public var heldBack: Int
    /// Several neighbours have a clock that differs from this one by more than an hour.
    public var clockSuspect: Bool

    public init(carried: Int, waiting: Int = 0, travelling: Int, capacity: Int, bytes: Int64, encounters: Int, lastEncounter: Int64?,
                unread: Int, heldBack: Int, clockSuspect: Bool) {
        self.carried = carried; self.waiting = waiting; self.travelling = travelling; self.capacity = capacity; self.bytes = bytes
        self.encounters = encounters; self.lastEncounter = lastEncounter; self.unread = unread
        self.heldBack = heldBack; self.clockSuspect = clockSuspect
    }
}

public enum ContactState { case pending, verified, keyChanged }

/// `pendingKey` is the new, not yet verified key of a `keyChanged` contact. `id` is a local row number.
public struct Contact: Identifiable, Equatable {
    public var id: Int64
    public var name: String
    public var key: PublicIdentity
    public var state: ContactState
    public var pendingKey: PublicIdentity?

    /// The key whose safety number the user has to compare.
    public var shownKey: PublicIdentity { pendingKey ?? key }

    public init(id: Int64, name: String, key: PublicIdentity, state: ContactState, pendingKey: PublicIdentity? = nil) {
        self.id = id; self.name = name; self.key = key; self.state = state; self.pendingKey = pendingKey
    }
}

/// `nameTaken`: only for a new name given to a contact, when another contact has it.
public enum AddResult {
    case added, unchanged, replaced, keyChanged, duplicateKey, isSelf, invalidCode, invalidName, nameTaken
}

/// Whether people would take two names for the same one: case, compatibility forms and unseen characters do not count.
public func sameName(_ a: String, _ b: String) -> Bool {
    func folded(_ name: String) -> String {
        name.without { $0.properties.generalCategory == .format }
            .trimmingCharacters(in: .whitespacesAndNewlines).precomposedStringWithCompatibilityMapping
            .uppercased().lowercased().precomposedStringWithCompatibilityMapping
    }
    return folded(a) == folded(b)
}

extension String {
    func without(_ unwanted: (Unicode.Scalar) -> Bool) -> String {
        var kept = String.UnicodeScalarView()
        for scalar in unicodeScalars where !unwanted(scalar) { kept.append(scalar) }
        return String(kept)
    }

    /// Without characters that nobody sees or that turn the direction of the text. Joiners stay: some scripts need them.
    var withoutUnseen: String {
        without {
            switch $0.value {
            case 0xAD, 0x61C, 0x200B, 0x200E, 0x200F, 0x202A...0x202E, 0x2060...0x206F, 0xFEFF: return true
            default: return false
            }
        }
    }
}

public enum SendResult { case saved, notVerified, noIdentity, empty, tooLong, full }

public enum MessageState { case received, waiting, travelling, delivered, expired, cancelled }

/// Older databases cannot tell which code a message was sealed for.
public enum MessageCode { case current, earlier, unknown }

public struct ChatMessage: Identifiable, Equatable {
    public var id: Int64
    public var contact: Int64
    public var text: String
    /// When it was written, by the clock of who wrote it.
    public var created: Int64
    /// When it arrived here; for own messages the same as `created`.
    public var received: Int64
    public var expires: Int64
    public var state: MessageState
    public var code: MessageCode
    /// Storage reports for an own message. A neighbour can report more than once.
    public var takenBy: Int
    /// A kind of message this version cannot show; `text` is empty.
    public var unsupported: Bool

    public init(id: Int64, contact: Int64, text: String, created: Int64, received: Int64, expires: Int64,
                state: MessageState, takenBy: Int = 0, unsupported: Bool = false, code: MessageCode = .current) {
        self.id = id; self.contact = contact; self.text = text; self.created = created; self.received = received
        self.expires = expires; self.state = state; self.takenBy = takenBy; self.unsupported = unsupported; self.code = code
    }
}

public struct Chat: Identifiable, Equatable {
    public var contact: Contact
    public var last: ChatMessage
    public var unread: Int
    public var id: Int64 { contact.id }

    public init(contact: Contact, last: ChatMessage, unread: Int) {
        self.contact = contact; self.last = last; self.unread = unread
    }
}

/// Counts cover the inspected prefix. `truncated` means the inspection limit left an unread suffix.
public struct Imported: Equatable {
    public var stored: Int
    public var known: Int
    public var refused: Int
    public var damaged: Bool
    public var truncated: Bool

    public init(stored: Int, known: Int, refused: Int, damaged: Bool, truncated: Bool = false) {
        self.stored = stored; self.known = known; self.refused = refused; self.damaged = damaged
        self.truncated = truncated
    }
}

/// Private keys that must not be in the database: the Keychain, or memory in tests.
public protocol KeyVault: AnyObject {
    func save(name: String, secret: Data) throws
    func load(name: String) throws -> Data?
    /// Must make the secret unrecoverable as far as the platform allows.
    func delete(name: String) throws
}
