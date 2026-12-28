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

    func drain(time: Int64, all: Bool) throws {
        var waiting: [Arrival] = []
        var ready: [Arrival] = []
        for arrival in deferred {
            if all || arrival.time < time-30000 { ready.append(arrival) }
            else { waiting.append(arrival) }
        }
        deferred = waiting
        while !ready.isEmpty {
            let batch = Array(ready.prefix(16))
            do { try consider(batch,time:time) }
            catch {
                deferred = ready + deferred
                throw error
            }
            ready.removeFirst(batch.count)
        }
    }

    func retry(unknown: Bool, before: Int64 = Int64.max) throws {
        if unknown { refused.removeAll() }
        guard identity != nil else { return }
        let time = now()
        let rows = try db.rows("""
            SELECT rowid,id,tag,expires,raw,arrival FROM inventory WHERE own=0 AND raw IS NOT NULL AND tag=212
            AND (opening=0 OR opening=?) AND expires>? AND expires<=? AND arrival<? ORDER BY arrival,rowid
            """, [unknown ? 2 : 0,time/hourMS,time/hourMS+192,before])
        guard !rows.isEmpty else { return }
        let items: [Arrival] = try rows.compactMap { row in
            guard let item = try checked(row) else { return nil }
            return try Arrival(item:item,time:row.int("arrival"))
        }
        for start in stride(from:0,to:items.count,by:16) {
            try consider(Array(items[start..<min(start+16,items.count)]),time:time)
        }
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
    }

    func maintain() throws -> Int64 {
        do { return try performMaintenance() }
        catch let error as StoreError where error.retryable { return min(max(0,wall()), (1 << 48)-1) + 60000 }
    }

    private func performMaintenance() throws -> Int64 {
        if disablingReceipts { try saveReceipts(false) }
        let time = now(), hour = time/hourMS
        try expire(hour)
        if identity != nil {
            try rotate(hour)
            try drain(time:time, all:budget.links == 0)
            if budget.links == 0 { try retry(unknown: false) }
            else { try retry(unknown:false, before:time-30000) }
            while true {
                let rows = try db.rows("SELECT rowid,* FROM due WHERE release<=? ORDER BY release LIMIT 16", [time])
                if rows.isEmpty { break }
                for row in rows {
                    guard let item = try? Item(row.bytes("raw")), item.isReceipt, (try? row.bytes("id")) == item.id else {
                        try write("DELETE FROM due WHERE rowid=?", [row.int("rowid")])
                        continue
                    }
                    let released = try change {
                        try write("DELETE FROM due WHERE id=?", [item.id])
                        guard receipts, live(item.expires,hour), try replace(item,time) else { return false }
                        try increment("receipts_released")
                        return true
                    }
                    if released { onChange?(.offer) }
                }
            }
        }
        if elapsed() - statistics.lastFlush >= 60000 { try flushStatistics() }
        let next = min((hour+1)*hourMS,min(max(0,wall()), (1 << 48)-1)+hourMS)
        guard identity != nil else { return next }
        let due = try db.count("SELECT coalesce(min(release),?) n FROM due", [next])
        let opening = deferred.map { $0.time+30001 }.min() ?? next
        return min(min(next,due),opening)
    }
}
