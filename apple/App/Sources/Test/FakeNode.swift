// SPDX-License-Identifier: GPL-3.0-or-later
#if DEBUG
import DropNetCore
import DropNetLinks
import Foundation

/// Invented contacts and messages for the tests of the screens, only in debug builds:
/// `-invented-node` shows them, `-first-start` also shows the first screen, `-dark` takes the dark colours.
extension Participation {
    static var isInvented: Bool { ProcessInfo.processInfo.arguments.contains("-invented-node") }

    static var isDark: Bool { isInvented && ProcessInfo.processInfo.arguments.contains("-dark") }

    static func invented(_ engine: Engine) -> Participation? {
        guard isInvented else { return nil }
        let args = ProcessInfo.processInfo.arguments
        let first = args.contains("-first-start")
        let radio: LinkState = args.contains("-bluetooth-denied") ? .denied : args.contains("-bluetooth-off") ? .poweredOff : .on
        return Participation(engine: engine, bluetooth: InventedLinks(engine, radio), network: InventedLinks(engine),
                             source: .invented(FakeNode(empty: first), welcomed: !first), settings: .standard)
    }
}

private final class InventedLinks: BluetoothTransport {
    var advertisingState: LinkState { state }
    private let engine: Engine
    private(set) var state = LinkState.off
    private let active: LinkState
    init(_ engine: Engine, _ active: LinkState = .on) { self.engine = engine; self.active = active }
    func start() { state = active; engine.linksChanged?() }
    func stop() { state = .off; engine.linksChanged?() }
    func hurry() {}
    func foreground(_ yes: Bool) {}
}

final class FakeNode: NodeAPI {
    /// Test keys of protocol/vectors/identities.txt.
    static let codes = [
        "dropnet:1:Jc4cmI20YP12bvhcb8MD02xHPTtNK-IOjZA5Dq6yuArn09uI4MmxWCcJS_dbN05K6nV3fpzhXPVfJjJwiOyWVQ",
        "dropnet:1:4UMp2bziLommwALk8fE_2RY4ZXtONQBtkGEupXgwcne4wSK066D-QB3HT0cqZGVqKyQQp2pMzOb5FGEAvafNFQ",
        "dropnet:1:Z20l7BN-mDXkFSY6Wqm7RIZiXgUycsQRvpz5LClcecA8wqM5njInNZtyr62KJZiqkCETVGdslvTVQVGT3U9_Wg",
    ]

    let me: PublicIdentity?
    var receipts = true
    var onChange: ((Change) -> Void)?
    private var people: [Contact] = []
    private var texts: [ChatMessage] = []
    private var unread: Set<Int64> = []
    private var lastID: Int64 = 100
    private var now: Int64 { Int64(Date().timeIntervalSince1970 * 1000) }

    init(empty: Bool) {
        let keys = Self.codes.compactMap { try? PublicIdentity(code: $0) }
        me = keys.first
        guard !empty, keys.count == 3 else { return }
        people = [Contact(id: 1, name: "Bruno", key: keys[1], state: .verified),
                  Contact(id: 2, name: "Carla", key: keys[2], state: .pending)]
        let hour: Int64 = 3_600_000
        func add(_ contact: Int64, _ text: String, _ ago: Int64, _ state: MessageState, _ taken: Int = 0) {
            lastID += 1
            texts.append(ChatMessage(id: lastID, contact: contact, text: text, created: now - ago * hour,
                                     received: now - ago * hour, expires: now + 100 * hour, state: state, takenBy: taken))
        }
        add(1, "Are you coming to the meeting point?", 30, .received)
        add(1, "Yes, on Saturday morning.", 29, .delivered, 4)
        add(1, "Bring the map, please.", 5, .expired, 2)
        add(1, "Never mind, I found it.", 4, .cancelled, 1)
        add(1, "See you at the bridge at ten.", 2, .travelling, 3)
        add(1, "I will wait for you there.", 1, .waiting)
        if ProcessInfo.processInfo.arguments.contains("-both-verified") { people[1].state = .verified }
        if ProcessInfo.processInfo.arguments.contains("-changed-code") { add(2, "Waiting", 4, .waiting) }
        add(2, "Hello! This is my new phone.", 3, .received)
        unread = [lastID]
        if ProcessInfo.processInfo.arguments.contains("-changed-code") {
            removeContact(1)
            people[0].state = .keyChanged
            people[0].pendingKey = keys[1]
        }
    }

    func overview() -> Overview {
        Overview(carried: 128, waiting: texts.filter { $0.state == .waiting }.count,
                 travelling: texts.filter { $0.state == .travelling }.count,
                 capacity: 4_096, bytes: 91_000, encounters: 7, lastEncounter: now - 240_000, unread: unread.count,
                 heldBack: texts.isEmpty ? 0 : 1, clockSuspect: false)
    }

    func chats() -> [Chat] {
        people.compactMap { person in
            guard let last = texts.last(where: { $0.contact == person.id }) else { return nil }
            return Chat(contact: person, last: last, unread: texts.filter { $0.contact == person.id && unread.contains($0.id) }.count)
        }.sorted { $0.last.received > $1.last.received }
    }

    func messages(contact: Int64, limit: Int) -> [ChatMessage] { Array(texts.filter { $0.contact == contact }.suffix(limit)) }

    func markRead(contact: Int64) {
        let read = texts.filter { $0.contact == contact && unread.contains($0.id) }.map(\.id)
        if !read.isEmpty { unread.subtract(read); onChange?(.other) }
    }

    func send(contact: Int64, text: String, days: Int) -> SendResult {
        guard people.contains(where: { $0.id == contact && $0.state == .verified }) else { return .notVerified }
        lastID += 1
        texts.append(ChatMessage(id: lastID, contact: contact, text: text, created: now, received: now,
                                 expires: now + Int64(days) * 86_400_000, state: .waiting))
        onChange?(.offer)
        return .saved
    }

    func send(to recipients: [Contact], text: String, days: Int) -> SendResult {
        guard (1...10).contains(recipients.count), Set(recipients.map(\.id)).count == recipients.count,
              recipients.allSatisfy({ $0.state == .verified && people.contains($0) }) else { return .notVerified }
        for person in recipients { _ = send(contact: person.id, text: text, days: days) }
        return .saved
    }

    func cancelOutstanding(for shown: Contact) -> Int? {
        guard shown.state == .keyChanged, people.contains(shown) else { return nil }
        let pending = texts.filter { $0.contact == shown.id && ($0.state == .waiting || $0.state == .travelling) }
        for message in pending { _ = cancel(message: message.id) }
        return pending.count
    }

    func cancel(message: Int64) -> Bool {
        guard let index = texts.firstIndex(where: { $0.id == message }) else { return false }
        texts[index].state = .cancelled
        onChange?(.offer)
        return true
    }

    func delete(message: Int64) -> Bool {
        texts.removeAll { $0.id == message }
        onChange?(.other)
        return true
    }

    func contacts() -> [Contact] { people }

    func addContact(name: String, code: String, inPerson: Bool) -> (AddResult, Contact?) {
        guard let key = try? PublicIdentity(code: code) else { return (.invalidCode, nil) }
        if key == me { return (.isSelf, nil) }
        if people.contains(where: { ($0.key == key || $0.pendingKey == key) && !sameName($0.name, name) }) {
            return (.duplicateKey, nil)
        }
        if let index = people.firstIndex(where: { sameName($0.name, name) }) {
            if people[index].key == key, people[index].state == .verified { return (.unchanged, people[index]) }
            let wasVerified = people[index].state != .pending
            if wasVerified { people[index].pendingKey = key; people[index].state = .keyChanged }
            else { people[index].key = key; people[index].pendingKey = nil; people[index].state = inPerson ? .verified : .pending }
            onChange?(.other)
            return (wasVerified ? .keyChanged : .replaced, people[index])
        }
        lastID += 1
        let contact = Contact(id: lastID, name: name, key: key, state: inPerson ? .verified : .pending)
        people.append(contact)
        onChange?(.other)
        return (.added, contact)
    }

    func verify(contact: Int64, shown: PublicIdentity) -> Bool {
        guard let index = people.firstIndex(where: { $0.id == contact && $0.shownKey == shown }) else { return false }
        if people[index].key != shown {
            for i in texts.indices where texts[i].contact == contact && texts[i].state != .received { texts[i].code = .earlier }
        }
        people[index].key = shown
        people[index].pendingKey = nil
        people[index].state = .verified
        onChange?(.other)
        return true
    }

    func rename(contact: Int64, name: String) -> AddResult {
        guard let index = people.firstIndex(where: { $0.id == contact }), !name.isEmpty else { return .invalidName }
        if people.contains(where: { $0.id != contact && sameName($0.name, name) }) { return .nameTaken }
        people[index].name = name
        onChange?(.other)
        return .replaced
    }

    func removeContact(_ contact: Int64) {
        people.removeAll { $0.id == contact }
        texts.removeAll { $0.contact == contact }
        onChange?(.other)
    }

    func counters() -> [String: Int64] { ["envelopes_stored": 128, "encounters_done": 7] }
    func export() -> (Data, Int) { (Data("DropNet4".utf8), 1) }
    func importSteps(_ data: Data) -> () throws -> Imported? {
        var steps = [Imported(stored: 3, known: 2, refused: 0, damaged: false)]
        return { steps.popLast() }
    }
    func open(initiator: Bool, neighbour: String, link: LinkKind) -> Session? { nil }
    var requestMaintenance: (() -> Void)?
    func maintenanceStep() -> Int64? { now + 3_600_000 }
}
#endif
