// SPDX-License-Identifier: GPL-3.0-or-later
import Foundation
#if canImport(CryptoKit)
import CryptoKit
#else
import Crypto
#endif

struct Arrival {
    let item: Item
    let time: Int64
}

extension Core {
    private static let weeklyLimit = 64
    private static let batchSize = 16
    // Unmeasured grace period for overlapping links before private opening.
    private static let openAfter: Int64 = 30_000

    func weekly(_ hour: Int64) throws -> Data {
        // At the limit keep every private key until its deletion is confirmed. An older
        // announcement is usable only while the creation hour is still in its validity range.
        let full = try db.count("SELECT count(*) n FROM weekly") >= Self.weeklyLimit
        if let row = try db.rows("SELECT * FROM weekly WHERE last BETWEEN ? AND ? ORDER BY last DESC LIMIT 1",
                                 [full ? hour : hour+168,hour+335]).first {
            guard let raw = try vault.load(name: row.string("name")) else { throw StoreError.missingKey }
            let key = try Curve25519.KeyAgreement.PrivateKey(rawRepresentation: raw)
            return try key.publicKey.rawRepresentation + be(row.int("last"))
        }
        guard !full else { throw StoreError.tooManyRows }
        let key = Curve25519.KeyAgreement.PrivateKey(), name = UUID().uuidString
        try vault.save(name: name,secret: key.rawRepresentation)
        do { try write("INSERT INTO weekly(last,name) VALUES(?,?)", [hour+335,name]) }
        catch { try? vault.delete(name: name); throw error }
        return key.publicKey.rawRepresentation + be(hour+335)
    }

    private func rotate(_ hour: Int64) throws {
        // Confirm against the actual device clock too, even if the high-water mark is ahead.
        let observed = max(0,wall())
        for row in try db.rows("SELECT * FROM weekly", tolerateInvalidFields:true) {
            let last = try row.int("last")
            guard (0...Int64(UInt32.max)).contains(last),
                  let name = try? row.string("name"), UUID(uuidString: name) != nil,
                  row.isNull("seen") || (try? row.int("seen")) != nil,
                  let secret = try vault.load(name:name), secret.count == 32 else {
                try write("DELETE FROM weekly WHERE last=?", [last])
                continue
            }
            if min(hour,observed/hourMS) <= last+192 {
                if !row.isNull("seen") { try write("UPDATE weekly SET seen=NULL WHERE last=?", [last]) }
            } else if try row.isNull("seen") || row.int("seen") > observed {
                try write("UPDATE weekly SET seen=? WHERE last=?", [observed,last])
            } else if try row.int("seen") <= observed-hourMS {
                try vault.delete(name: name)
                try write("DELETE FROM weekly WHERE last=?", [last])
            }
        }
        if try db.count("SELECT count(*) n FROM weekly") < Self.weeklyLimit { _ = try weekly(hour) }
    }

    func enqueue(_ items: [Arrival]) {
        for arrival in items {
            // During a persistent failure, stored items are recoverable from disk and refusals can be offered again.
            if deferred.count < 512 { deferred.append(arrival) }
            else { refused.removeAll { $0 == arrival.item.id } }
        }
    }

    // Keep an unsuccessful batch in memory, including refusals with no inventory row.
    @discardableResult
    func drain(time: Int64, all: Bool) throws -> Bool {
        var waiting: [Arrival] = [], ready: [Arrival] = []
        for arrival in deferred {
            if ready.count < Self.batchSize && (all || arrival.time < time-Self.openAfter) { ready.append(arrival) }
            else { waiting.append(arrival) }
        }
        guard !ready.isEmpty else { return false }
        try consider(ready,time:time)
        deferred = waiting
        return !waiting.isEmpty && ready.count == Self.batchSize
    }

    func retryAfterVerification() throws {
        refused.removeAll()
        guard identity != nil else { return }
        retryHeld = true
        if let requestMaintenance {
            if case .retry = maintenance { maintenance = .retry(nil) }
            requestMaintenance()
        } else {
            var cursor: Cursor?
            repeat { cursor = try retry(after:cursor,time:now()) } while cursor != nil
        }
    }

    // Some live rows stay at opening=0 while a sender is at capacity. Always advance past them.
    struct Cursor { let arrival, row: Int64 }
    private func retry(after cursor: Cursor?, time: Int64) throws -> Cursor? {
        let before = budget.links == 0 ? Int64.max : time-Self.openAfter
        let rows = try db.rows("""
            SELECT rowid,id,tag,expires,raw,arrival FROM inventory WHERE own=0 AND raw IS NOT NULL AND tag=212
            AND ((opening=0 AND arrival<?) OR (opening=2 AND ?)) AND expires>? AND expires<=?
            AND (arrival,rowid)>(?,?) ORDER BY arrival,rowid LIMIT ?
            """, [before,retryHeld ? 1 : 0,time/hourMS,time/hourMS+192,cursor?.arrival ?? .min,cursor?.row ?? .min,Self.batchSize])
        let items: [Arrival] = try rows.compactMap { row in
            guard let item = try checked(row) else { return nil }
            return try Arrival(item:item,time:row.int("arrival"))
        }
        if !items.isEmpty { try consider(items,time:time) }
        guard rows.count == Self.batchSize, let last = rows.last else { retryHeld = false; return nil }
        return try Cursor(arrival:last.int("arrival"),row:last.int("rowid"))
    }

    func consider(_ items: [Arrival], time: Int64) throws {
        do { try openBatch(items,time:time) }
        catch {
            let ids = Set(items.map { $0.item.id })
            refused.removeAll { ids.contains($0) }
            throw error
        }
    }

    private func openBatch(_ items: [Arrival], time: Int64) throws {
        guard let identity else { return }
        var verified: [Data:Contact] = [:]
        for c in try contacts() where c.state == .verified { verified[c.key.id] = c }
        // A corrected clock must not hide current keys behind keys created during a forward jump.
        let extras = try db.rows("""
            SELECT name FROM weekly ORDER BY last>?,last DESC
            """, [time/hourMS+335]).map { row -> Curve25519.KeyAgreement.PrivateKey in
            let name = try row.string("name")
            guard UUID(uuidString: name) != nil, let secret = try vault.load(name: name), secret.count == 32
            else { throw StoreError.missingKey }
            return try Curve25519.KeyAgreement.PrivateKey(rawRepresentation: secret)
        }
        var rejected: [(Int,Data)] = []
        for arrival in items where live(arrival.item.expires,time/hourMS) {
            let item = arrival.item
            let opened: Opened
            do {
                opened = try item.open(identity, keys: extras) { sender in
                    verified[sender]?.key
                }
            } catch let reason as Rejection {
                rejected.append((reason == .UNKNOWN_SENDER ? 2 : 1,item.id))
                continue
            }
            guard let c = verified[opened.sender] else { continue }
            let delivered = try change {
                let commitment = Data(item.raw[1..<17])
                if try db.count("""
                    SELECT EXISTS(SELECT 1 FROM delivered WHERE sender=? AND commitment=? OR id=?)
                        OR EXISTS(SELECT 1 FROM message WHERE eid=?) n
                    """, [opened.sender,commitment,item.id,item.id]) != 0 {
                    try write("UPDATE inventory SET opening=3 WHERE id=? AND tag=212", [item.id])
                    return false
                }
                guard try db.count("SELECT count(*) n FROM delivered") < deliveredCapacity,
                      try db.count("SELECT count(*) n FROM delivered WHERE sender=?", [opened.sender]) < senderCapacity
                else {
                    try write("UPDATE inventory SET opening=0 WHERE id=? AND tag=212", [item.id])
                    return false
                }
                try write("INSERT INTO delivered(id,until,sender,commitment) VALUES(?,?,?,?)",
                           [item.id,item.expires+24,opened.sender,commitment])
                try write("""
                    INSERT INTO message(contact,eid,text,created,received,expires,state,unread,unsupported)
                    VALUES(?,?,?,?,?,?,'received',1,?)
                    """, [c.id,item.id,opened.text,opened.created,arrival.time,item.expires*hourMS,
                          opened.kind == 1 ? 0 : 1])
                try write("UPDATE inventory SET opening=3 WHERE id=? AND tag=212", [item.id])
                if let new = opened.weekly {
                    let row = try db.rows("SELECT weekly FROM contact WHERE id=?", [c.id]).first
                    let old = try row?.isNull("weekly") == false ? row?.bytes("weekly") : nil
                    if laterKey(old,new) { try write("UPDATE contact SET weekly=? WHERE id=?", [new,c.id]) }
                }
                // A receipt can replace this envelope before the deferred opening runs.
                if receipts, opened.wantsReceipt,
                   try db.count("SELECT count(*) n FROM inventory WHERE id=? AND tag=164", [item.id]) == 0 {
                    let receipt = try item.receipt(opened.token)
                    try write("INSERT INTO due VALUES(?,?,?)",
                               [item.id,receipt.raw,time + delay(600000...3600000)])
                }
                try increment("messages_opened")
                return true
            }
            if delivered { onChange?(.arrived) }
        }
        // Most carried envelopes are for other people. Save those decisions together after opening.
        guard !rejected.isEmpty else { return }
        func mark(_ row: (Int,Data)) throws {
            try write("UPDATE inventory SET opening=? WHERE id=? AND tag=212 AND opening<>3", [row.0,row.1])
        }
        do { try change { try rejected.forEach(mark) } }
        catch {
            var failure: Error?
            for row in rejected {
                do { try mark(row) } catch { failure = error }
            }
            if let failure { throw failure }
        }
        if rejected.contains(where: { $0.0 == 2 }) { onChange?(.other) }
    }

    enum Maintenance {
        case expire, release, rotate, drain, retry(Cursor?)
    }

    func maintenanceStep() throws -> Int64? {
        do { return try step() }
        catch {
            // Restart with due receipts even if the vault was temporarily unavailable.
            maintenance = .expire
            guard let failure = error as? StoreError, failure.retryable else { throw error }
            return min(max(0,wall()), (1 << 48)-1) + 60000
        }
    }

    private func step() throws -> Int64? {
        let time = now(), hour = time/hourMS
        switch maintenance {
        case .expire:
            if disablingReceipts { try saveReceipts(false) }
            try expire(hour)
            if identity != nil { maintenance = .release; return nil }
        case .release:
            if try !releaseBatch(time:time) { maintenance = .rotate }
            return nil
        case .rotate:
            try rotate(hour)
            maintenance = .drain
            return nil
        case .drain:
            if try !drain(time:time, all:budget.links == 0 || deferred.count >= 512) {
                maintenance = .retry(nil)
            }
            return nil
        case .retry(let cursor):
            if let next = try retry(after:cursor,time:time) { maintenance = .retry(next); return nil }
            if budget.links == 0 && !deferred.isEmpty { maintenance = .drain; return nil }
            maintenance = .expire
        }
        if elapsed() - statistics.lastFlush >= 60000 { try flushStatistics() }
        let next = min((hour+1)*hourMS,min(max(0,wall()), (1 << 48)-1)+hourMS)
        guard identity != nil else { return next }
        let due = try db.count("SELECT coalesce(min(release),?) n FROM due", [next])
        let opening = deferred.map { $0.time+Self.openAfter+1 }.min() ?? next
        return min(min(next,due),opening)
    }

    private func releaseBatch(time: Int64) throws -> Bool {
        let rows = try db.rows("SELECT rowid,* FROM due WHERE release<=? ORDER BY release LIMIT ?", [time,Self.batchSize])
        for row in rows {
            guard let item = try? Item(row.bytes("raw")), item.isReceipt, (try? row.bytes("id")) == item.id else {
                try write("DELETE FROM due WHERE rowid=?", [row.int("rowid")])
                continue
            }
            let released = try change {
                try write("DELETE FROM due WHERE id=?", [item.id])
                guard receipts, live(item.expires,time/hourMS), try replace(item,time,local:true) else { return false }
                try increment("receipts_released")
                return true
            }
            if released { onChange?(.offer) }
        }
        return rows.count == Self.batchSize
    }
}
