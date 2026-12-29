// SPDX-License-Identifier: GPL-3.0-or-later
import Foundation

public final class Node {
    public static let counterNames = ["encounters_done","encounters_broken","envelopes_stored","envelopes_known","envelopes_refused",
                                     "envelopes_taken","envelopes_evicted","envelopes_expired","messages_opened","receipts_learned",
                                     "receipts_released"]

    /// Opens the store only. Attach the engine or call maintain() to do the first maintenance.
    public static func open(database: String, identity: LocalIdentity?, vault: KeyVault,
                            wall: @escaping () -> Int64, elapsed: @escaping () -> Int64) throws -> NodeAPI {
        try Core(database, identity, vault, wall, elapsed)
    }
}

final class Core: NodeAPI {
    let db: Database
    let identity: LocalIdentity?
    let vault: KeyVault
    let wall, elapsed: () -> Int64
    var me: PublicIdentity? { identity?.publicIdentity }
    var onChange: ((Change) -> Void)?
    var budget = Budget()
    var refused: [Data] = []
    var deferred: [Arrival] = []
    var requestMaintenance: (() -> Void)?
    var maintenance = Maintenance.expire
    // Verification may have committed just before the app stopped. Recheck held messages once on start.
    var retryHeld = true
    var delay: (ClosedRange<Int64>) -> Int64 = { Int64.random(in:$0) }
    var expiryOffset: (ClosedRange<Int64>) -> Int64 = { Int64.random(in:$0) }
    var random: (Int) -> Data = randomBytes
    var shuffle: ([Data]) -> [Data] = { $0.shuffled() }
    var capacity = 2048
    var receiptCapacity = 4096
    var deliveredCapacity = 100000
    var senderCapacity = 10000
    private var keys: [String: PublicIdentity] = [:]
    var statistics = Statistics()
    private var highest: Int64
    private var enabled: Bool
    private(set) var disablingReceipts = false

    init(_ path: String, _ identity: LocalIdentity?, _ vault: KeyVault,
         _ wall: @escaping () -> Int64, _ elapsed: @escaping () -> Int64) throws {
        db = try Database(path)
        self.identity = identity
        self.vault = vault
        self.wall = wall
        self.elapsed = elapsed
        highest = try db.count("SELECT value n FROM meta WHERE name='clock'")
        enabled = try db.count("SELECT value n FROM meta WHERE name='receipts'") == 1
        guard (0..<(1 << 48)).contains(highest) else { throw StoreError.invalidDatabase }
    }

    deinit { try? flushStatistics() }

    var receipts: Bool {
        get { enabled }
        set { try? saveReceipts(newValue) }
    }

    func saveReceipts(_ value: Bool) throws {
        if !value {
            enabled = false
            disablingReceipts = true
        }
        try change {
            try write("UPDATE meta SET value=? WHERE name='receipts'", [value ? 1 : 0])
            // A retry or immediate re-enable must also discard rows left by a failed disable.
            if !enabled { try write("DELETE FROM due") }
        }
        disablingReceipts = false
        enabled = value
        onChange?(.other)
    }

    var clock: Int64 {
        let value = min(max(0,wall()), (1 << 48)-1)
        return value > highest || highest - value > 24*hourMS ? value : highest
    }

    func now() -> Int64 {
        let value = clock
        if value != highest {
            statistics.clock = value
            highest = value
        }
        return highest
    }

    func counters() throws -> [String: Int64] {
        var result = Dictionary(uniqueKeysWithValues: Node.counterNames.map { ($0, Int64(0)) })
        for row in try db.rows("SELECT * FROM counter") {
            let name = try row.string("name")
            if result[name] != nil { result[name] = try row.int("value") }
        }
        for (name,amount) in statistics.counters { result[name,default:0] += amount }
        return result
    }

    func overview() throws -> Overview {
        let time = now()
        let recent = try db.rows("""
            SELECT via,time,skew FROM meeting WHERE done=1 AND time>? ORDER BY rowid
            """, [time-24*hourMS]).map { row in
                try Meeting(via:row.string("via"),time:row.int("time"),skew:row.int("skew") != 0)
            } + statistics.meetings.filter { $0.time > time-24*hourMS }
        var clocks: [String:Bool] = [:]
        for meeting in recent { clocks[meeting.via] = meeting.skew }
        let suspect = clocks.values.filter { $0 }.count
        let last = try db.rows("SELECT max(time) t FROM meeting WHERE done=1").first
        let previous = try last?.isNull("t") == true ? nil : last?.int("t")
        return try Overview(
            carried: Int(db.count("SELECT count(*) n FROM inventory WHERE tag=212 AND own=0 AND raw IS NOT NULL")),
            waiting: Int(db.count("SELECT count(*) n FROM message WHERE state='waiting'")),
            travelling: Int(db.count("SELECT count(*) n FROM message WHERE state='travelling'")), capacity: capacity,
            bytes: db.count("SELECT coalesce(sum(length(raw)),0) n FROM inventory"),
            encounters: recent.filter { $0.time > time-hourMS }.count,
            lastEncounter: [previous,statistics.meetings.map { $0.time }.max()].compactMap { $0 }.max(),
            unread: Int(db.count("SELECT count(*) n FROM message WHERE unread=1")),
            heldBack: Int(db.count("SELECT count(*) n FROM inventory WHERE opening=2 AND raw IS NOT NULL")),
            clockSuspect: suspect >= 2 && 2*suspect > clocks.count)
    }

    private func onWay() throws -> Int64 {
        try db.count("SELECT count(*) n FROM message WHERE state IN ('waiting','travelling')")
    }

    private func key(_ code: String) throws -> PublicIdentity {
        if let key = keys[code] { return key }
        let key = try PublicIdentity(code: code)
        if keys.count >= 4096 { keys.removeAll() }
        keys[code] = key
        return key
    }

    func contacts() throws -> [Contact] {
        try db.rows("SELECT * FROM contact ORDER BY name", tolerateInvalidFields:true).compactMap { row in
            try? contact(row)
        }
    }

    private func contact(_ row: Row) throws -> Contact {
        let pending = row.isNull("pending") ? nil : try key(row.string("pending"))
        let verified = try row.int("verified") == 1
        return try Contact(id: row.int("id"), name: row.string("name"), key: key(row.string("code")),
                           state: pending != nil ? .keyChanged : verified ? .verified : .pending, pendingKey: pending)
    }

    private func clean(_ name: String) -> String? {
        let value = name.withoutUnseen.trimmingCharacters(in: .whitespacesAndNewlines).precomposedStringWithCanonicalMapping
        guard value.utf8.count <= 512, (1...40).contains(value.count), !sameName(value, ""),
              !value.unicodeScalars.contains(where: { $0.properties.generalCategory == .control }) else { return nil }
        return value
    }

    func addContact(name: String, code: String, inPerson: Bool) throws -> (AddResult, Contact?) {
        guard let name = clean(name) else { return (.invalidName,nil) }
        let code = code.trimmingCharacters(in: CharacterSet(charactersIn: " \t\r\n"))
        guard let identity = try? key(code) else { return (.invalidCode,nil) }
        guard identity != me else { return (.isSelf,nil) }
        let all = try contacts()
        guard !all.contains(where: { !sameName($0.name,name) && ($0.key == identity || $0.pendingKey == identity) })
        else { return (.duplicateKey,nil) }
        var result = AddResult.added
        if let old = all.first(where: { sameName($0.name,name) }) {
            if old.state == .pending {
                result = old.key == identity && !inPerson ? .unchanged : .replaced
                try write("UPDATE contact SET code=?, verified=? WHERE id=?", [code,inPerson ? 1 : 0,old.id])
            } else if old.key == identity && old.state == .verified { return (.unchanged,old) }
            else {
                // Even the original code is only a candidate once a verified contact has changed.
                if old.pendingKey == identity { return (.keyChanged,old) }
                result = .keyChanged
                try write("UPDATE contact SET pending=? WHERE id=?", [code,old.id])
            }
        } else {
            guard all.count < 4096 else { throw StoreError.tooManyRows }
            try write("INSERT INTO contact(name,code,verified) VALUES(?,?,?)", [name,code,inPerson ? 1 : 0])
        }
        let contact = try contacts().first { sameName($0.name,name) }
        if contact?.state == .verified { try retryAfterVerification() }
        onChange?(.other)
        return (result,contact)
    }

    func verify(contact: Int64, shown: PublicIdentity) throws -> Bool {
        guard let old = try contacts().first(where: { $0.id == contact }), old.shownKey == shown else { return false }
        try change {
            if old.key != shown {
                try discardReceipts(contact, sender: old.key.id)
                try write("UPDATE message SET earlier=1 WHERE contact=? AND earlier=0", [contact])
            }
            try write("""
                UPDATE contact SET code=?,verified=1,weekly=CASE WHEN code=? THEN weekly END,pending=NULL WHERE id=?
                """, [shown.code,shown.code,contact])
        }
        try retryAfterVerification()
        onChange?(.other)
        return true
    }

    func rename(contact: Int64, name: String) throws -> AddResult {
        guard let name = clean(name) else { return .invalidName }
        let all = try contacts()
        if all.contains(where: { sameName($0.name,name) && $0.id != contact }) { return .nameTaken }
        guard all.contains(where: { $0.id == contact && $0.name != name }) else { return .unchanged }
        try write("UPDATE contact SET name=? WHERE id=?", [name,contact])
        onChange?(.other)
        return .replaced
    }

    private func discardReceipts(_ contact: Int64, sender: Data) throws {
        // The text may already be gone. The private replay record outlives the pending receipt.
        try write("""
            DELETE FROM due WHERE id IN (SELECT eid FROM message WHERE contact=?)
            OR id IN (SELECT id FROM delivered WHERE sender=?)
            OR (id IN (SELECT id FROM delivered WHERE sender IS NULL)
                AND NOT EXISTS (SELECT 1 FROM message WHERE eid=due.id))
            """, [contact,sender])
    }

    func removeContact(_ contact: Int64) throws {
        let time = now()
        let cancelled = try change {
            let rows = try db.rows("SELECT * FROM message WHERE contact=? AND state IN ('waiting','travelling')", [contact])
            for row in rows { _ = try stop(row, time) }
            if let row = try db.rows("SELECT code FROM contact WHERE id=?", [contact]).first {
                let sender = try? key(row.string("code")).id
                try discardReceipts(contact, sender: sender ?? Data())
            }
            try write("DELETE FROM message WHERE contact=?", [contact])
            try write("DELETE FROM contact WHERE id=?", [contact])
            return !rows.isEmpty
        }
        try db.run("PRAGMA wal_checkpoint(TRUNCATE)")
        onChange?(cancelled ? .offer : .other)
    }

    func messages(contact: Int64, limit: Int) throws -> [ChatMessage] {
        let states: [String:MessageState] = ["received":.received,"waiting":.waiting,"travelling":.travelling,
                                             "delivered":.delivered,"expired":.expired,"cancelled":.cancelled]
        let rows = try db.rows("SELECT * FROM message WHERE contact=? ORDER BY received DESC, id DESC LIMIT ?",
                               [contact,min(16384,max(0,limit))])
        return try rows.reversed().map { r in
            guard let state = states[try r.string("state")] else { throw StoreError.invalidDatabase }
            let code: MessageCode
            if state == .received { code = .current }
            else if r.isNull("earlier") { code = .unknown }
            else { code = try r.int("earlier") == 0 ? .current : .earlier }
            return try ChatMessage(id: r.int("id"), contact: contact, text: r.string("text"), created: r.int("created"),
                                   received: r.int("received"), expires: r.int("expires"), state: state,
                                   takenBy: Int(r.int("taken")), unsupported: r.int("unsupported") == 1, code: code)
        }
    }

    func chats() throws -> [Chat] {
        var result: [Chat] = []
        for c in try contacts() {
            if let last = try messages(contact: c.id, limit: 1).first {
                let unread = try db.count("SELECT count(*) n FROM message WHERE contact=? AND unread=1", [c.id])
                result.append(Chat(contact: c, last: last, unread: Int(unread)))
            }
        }
        return result.sorted { ($0.last.received,$0.last.id) > ($1.last.received,$1.last.id) }
    }

    func markRead(contact: Int64) throws {
        guard try db.count("SELECT EXISTS(SELECT 1 FROM message WHERE contact=? AND unread=1) n", [contact]) == 1
        else { return }
        let modified = try write("UPDATE message SET unread=0 WHERE contact=? AND unread=1", [contact])
        if modified > 0 { onChange?(.other) }
    }

    func send(contact: Int64, text: String, days: Int) throws -> SendResult {
        guard let identity else { return .noIdentity }
        guard let c = try contacts().first(where: { $0.id == contact && $0.state == .verified }) else { return .notVerified }
        return try queue([c], from: identity, text: text, days: days)
    }

    func send(to recipients: [Contact], text: String, days: Int) throws -> SendResult {
        guard let identity else { return .noIdentity }
        guard (1...10).contains(recipients.count), Set(recipients.map(\.id)).count == recipients.count else {
            return .notVerified
        }
        let current = try contacts()
        guard recipients.allSatisfy({ $0.state == .verified && current.contains($0) }) else { return .notVerified }
        return try queue(recipients, from: identity, text: text, days: days)
    }

    private enum QueueError: Error { case full }

    private func queue(_ recipients: [Contact], from identity: LocalIdentity, text: String, days: Int) throws -> SendResult {
        guard [1,3,7].contains(days) else { throw StoreError.invalidLifetime }
        let whitespace = CharacterSet.whitespacesAndNewlines
            .subtracting(CharacterSet(charactersIn: "\u{feff}\u{200b}"))
            .union(CharacterSet(charactersIn: "\u{1c}\u{1d}\u{1e}\u{1f}"))
        let trimmed = text.trimmingCharacters(in: whitespace)
        guard !trimmed.isEmpty else { return .empty }
        guard trimmed.utf8.count <= 800 else { return .tooLong }
        let time = now(), hour = time/hourMS
        try expire(hour)
        guard try onWay() + Int64(recipients.count) <= 200 else { return .full }
        // Prepare the independent envelopes before the transaction. A weekly key can require a vault write.
        var last = try db.rows("SELECT created FROM message WHERE state<>'received' ORDER BY id DESC LIMIT 1")
            .first?.int("created") ?? -1
        var batch: [(contact: Int64, item: Item, created: Int64, secret: Data)] = []
        for c in recipients {
            // Keep a burst in order, without following a large clock correction into the future.
            let created = (time..<time+1000).contains(last) ? min(last+1,(1<<48)-1) : time
            last = created
            let destination = try destination(c, hour: created/hourMS)
            var secret = random(16)
            while !secret.contains(where: { $0 != 0 }) { secret = random(16) }
            let delta = (days == 1 ? 6 : 12) * hourMS
            let expiry = (time + Int64(days*24)*hourMS + expiryOffset(-delta...delta) + hourMS-1)/hourMS
            let item = try Item.seal(trimmed, from: identity, to: c.key, key: destination, created: created,
                                     expires: expiry, secret: secret, weekly: weekly(created/hourMS))
            batch.append((c.id,item,created,secret))
        }
        do {
            try change {
                for (contact,item,created,secret) in batch {
                    guard try store(item, via: nil, time: time) else { throw QueueError.full }
                    try write("""
                        INSERT INTO message(contact,eid,text,created,received,expires,state,secret,earlier)
                        VALUES(?,?,?,?,?,?,'waiting',?,0)
                        """, [contact,item.id,trimmed,created,created,item.expires*hourMS,secret])
                }
            }
        } catch QueueError.full { return .full }
        onChange?(.offer)
        return .saved
    }

    func destination(_ contact: Contact, hour: Int64) throws -> Data {
        if let row = try db.rows("SELECT weekly FROM contact WHERE id=?", [contact.id]).first, !row.isNull("weekly") {
            let key = try row.bytes("weekly")
            if key.count == 36 && hour <= number(key.suffix(4)) && validX(key.prefix(32)) { return key.prefix(32) }
        }
        return contact.key.x
    }

    private func stop(_ row: Row, _ time: Int64) throws -> Bool {
        let id = try row.bytes("eid")
        guard let envelope = try lookup(id), !envelope.isReceipt else { return false }
        let receipt = try envelope.receipt(row.bytes("secret"))
        guard receipt.id == id else { throw StoreError.invalidDatabase }
        try write("UPDATE message SET state='cancelled',secret=NULL WHERE eid=?", [id])
        guard try replace(receipt, time) else { throw StoreError.invalidDatabase }
        return true
    }

    func cancelOutstanding(for shown: Contact) throws -> Int? {
        guard shown.state == .keyChanged, try contacts().contains(shown) else { return nil }
        let time = now()
        try expire(time/hourMS)
        let count = try change {
            let rows = try db.rows("SELECT eid,secret FROM message WHERE contact=? AND state IN ('waiting','travelling')",
                                   [shown.id])
            for row in rows {
                guard try stop(row,time) else { throw StoreError.invalidDatabase }
            }
            return rows.count
        }
        if count > 0 { onChange?(.offer) }
        return count
    }

    func cancel(message: Int64) throws -> Bool {
        let time = now()
        let result = try change {
            guard let row = try db.rows("SELECT * FROM message WHERE id=? AND state IN ('waiting','travelling')",
                                        [message]).first, try row.int("expires") > time else { return false }
            return try stop(row,time)
        }
        if result { onChange?(.offer) }
        return result
    }

    func delete(message: Int64) throws -> Bool {
        let removed = try write("DELETE FROM message WHERE id=? AND state NOT IN ('waiting','travelling')", [message])
        guard removed > 0 else { return false }
        try db.run("PRAGMA wal_checkpoint(TRUNCATE)")
        onChange?(.other)
        return true
    }
}
