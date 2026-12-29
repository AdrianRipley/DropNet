// SPDX-License-Identifier: GPL-3.0-or-later
import Foundation

extension Core {
    func lookup(_ id: Data) throws -> Item? {
        guard let row = try db.rows("""
            SELECT rowid,id,tag,expires,raw FROM inventory WHERE id=? AND raw IS NOT NULL
            """, [id]).first else { return nil }
        return try checked(row)
    }

    private func discardDamaged(_ row: Row) throws {
        let id = try row.int("rowid")
        func discard() throws {
            try db.run("""
                UPDATE message SET state='cancelled',secret=NULL WHERE state IN ('waiting','travelling')
                AND eid IN (SELECT id FROM inventory WHERE rowid=? AND own=1)
                """, [id])
            try db.run("DELETE FROM inventory WHERE rowid=?", [id])
        }
        if db.inTransaction { try discard() } else { try change(discard) }
    }

    func checked(_ row: Row) throws -> Item? {
        guard let item = try? Item(row.bytes("raw")), item.id == (try? row.bytes("id")),
              Int64(item.tag) == (try? row.int("tag")), item.expires == (try? row.int("expires")) else {
            try discardDamaged(row)
            return nil
        }
        return item
    }

    private func remember(_ id: Data) throws {
        if try db.count("SELECT count(*) n FROM inventory WHERE raw IS NULL") < 4096 {
            try db.run("UPDATE inventory SET raw=NULL,tag=212,opening=1,via=NULL WHERE id=?", [id])
        } else { try db.run("DELETE FROM inventory WHERE id=?", [id]) }
    }

    func store(_ item: Item, via: String?, time: Int64) throws -> Bool {
        if try db.count("SELECT count(*) n FROM inventory WHERE tag=212 AND raw IS NOT NULL") >= capacity {
            let relay = "own=0 AND tag=212 AND raw IS NOT NULL"
            let counts = "SELECT via,count(*) n FROM inventory WHERE \(relay) GROUP BY via"
            let totals = try db.rows("""
                SELECT coalesce(max(n),0) largest,coalesce(max(CASE WHEN via=? THEN n END),0) mine
                FROM (\(counts))
                """, [via ?? ""]).first
            // A local message has no share of the relay groups.
            let mine: Int64 = via == nil ? 0 : (try totals?.int("mine") ?? 0)
            let rule = try eviction(mine: mine,largest: totals?.int("largest") ?? 0,now: time)
            guard let row = try db.rows("""
                SELECT id FROM inventory WHERE \(relay) AND arrival<=?
                AND via IN (SELECT via FROM (\(counts)) WHERE n>=?) ORDER BY arrival,rowid LIMIT 1
                """, [rule.latest,rule.minimum]).first else { return false }
            try remember(row.bytes("id"))
            try increment("envelopes_evicted")
        }
        try db.run("""
            INSERT INTO inventory(id,tag,expires,raw,own,via,arrival,preferred) VALUES(?,212,?,?,?,?,?,1)
            """, [item.id,item.expires,item.raw,via == nil ? 1 : 0,via ?? "",time])
        return true
    }

    // Always called inside the same transaction as the author or recipient state change.
    func replace(_ item: Item, _ time: Int64, local: Bool = false) throws -> Bool {
        let old = try db.rows("SELECT tag,preferred FROM inventory WHERE id=?", [item.id]).first
        if try old?.int("tag") == 164 { return false }
        // A private delivery can succeed even when we refused to carry its envelope.
        let preferred: Int64 = local ? 1 : (try old?.int("preferred") ?? 0)
        var victim: Data?
        if try db.count("SELECT count(*) n FROM inventory WHERE tag=164") >= receiptCapacity {
            guard preferred != 0, let row = try db.rows("""
                SELECT id FROM inventory WHERE tag=164 ORDER BY preferred,expires,rowid LIMIT 1
                """).first else { return false }
            victim = try row.bytes("id")
        }
        // Promoting a remembered id frees its slot for the displaced receipt.
        try db.run("DELETE FROM inventory WHERE id=?", [item.id])
        if let victim { try remember(victim) }
        try db.run("INSERT INTO inventory(id,tag,expires,raw,arrival,preferred) VALUES(?,164,?,?,?,?)",
                   [item.id,item.expires,item.raw,time,preferred])
        try db.run("DELETE FROM due WHERE id=?", [item.id])
        try db.run("""
            UPDATE message SET state='delivered',secret=NULL WHERE eid=? AND state IN ('waiting','travelling')
            """, [item.id])
        return true
    }

    func expire(_ hour: Int64) throws {
        let changed = try change {
            let removed = try db.count("""
                SELECT count(*) n FROM inventory WHERE expires<=? AND tag=212 AND raw IS NOT NULL
                """, [hour])
            if removed > 0 { try increment("envelopes_expired",removed) }
            try db.run("DELETE FROM inventory WHERE expires<=?", [hour])
            let removedEntries = db.changes
            let observed = min(max(0,wall()), (1 << 48)-1)
            let dueHour = min(hour,observed/hourMS)
            try db.run("UPDATE delivered SET seen=NULL WHERE seen IS NOT NULL AND (until>? OR seen>?)",
                       [dueHour,observed])
            try db.run("DELETE FROM delivered WHERE until<=? AND seen<=?", [dueHour,observed-hourMS])
            try db.run("UPDATE delivered SET seen=? WHERE until<=? AND seen IS NULL", [observed,dueHour])
            try db.run("DELETE FROM due WHERE id NOT IN (SELECT id FROM delivered)")
            try db.run("""
                UPDATE message SET state='expired',secret=NULL WHERE expires<=? AND state IN ('waiting','travelling')
                """, [hour*hourMS])
            return removedEntries > 0 || db.changes > 0
        }
        if changed { onChange?(.other) }
    }

    func inventory(_ hour: Int64) throws -> [Entry] {
        let rows = try db.rows("""
            SELECT rowid,id,tag,expires FROM inventory WHERE expires>? AND expires<=?
            """, [hour,hour+192])
        return try rows.compactMap { row in
            guard let id = try? row.bytes("id"), id.count == 16,
                  let tag = try? row.int("tag"), tag == 164 || tag == 212,
                  let expires = try? row.int("expires") else {
                try discardDamaged(row)
                return nil
            }
            return Entry(id: id, tag: UInt8(tag), expires: expires)
        }
    }

    func choose(_ ids: [Data], _ count: Int) throws -> [Data] {
        guard !ids.isEmpty && count > 0 else { return [] }
        // Remembered ids participate in reconciliation but cannot be offered.
        let rows = try db.rows("SELECT id FROM inventory WHERE tag=212 AND raw IS NOT NULL")
        let available = Set(try rows.map { try $0.bytes("id") })
        return Array(shuffle(ids.filter { available.contains($0) }).prefix(count))
    }

    // One transaction per RECEIPTS frame. Charge only new receipts after commit.
    func learn(_ items: [Item]) -> Bool {
        let stamp = elapsed(), room = budget.receiptRoom(stamp)
        guard room > 0 else { return false }
        do {
            let time = now()
            let count = try change {
                var kept = 0
                for item in items where live(item.expires,time/hourMS) {
                    if try replace(item,time) { kept += 1 }
                    if kept == room { break }
                }
                if kept > 0 { try increment("receipts_learned",Int64(kept)) }
                return kept
            }
            budget.learned(count,at:stamp)
            if count > 0 { onChange?(.offer) }
            return count > 0
        } catch { return false }
    }

    // Only database changes here. A file step may roll back and replay these decisions.
    private func admit(_ item: Item, via: String, time: Int64, room: Bool, linkTime: Int64? = nil) throws -> UInt8 {
        if let old = try db.rows("SELECT tag FROM inventory WHERE id=?", [item.id]).first,
           try !item.isReceipt || old.int("tag") == 164 { return 2 }
        guard room && live(item.expires,time/hourMS) else { return 0 }
        if let linkTime, !item.isReceipt, !budget.canStore(linkTime,via:via) { return 0 }
        func insert() throws -> UInt8 {
            if item.isReceipt {
                guard try replace(item,time) else { return 0 }
                try increment("receipts_learned")
            } else {
                guard try store(item,via: via,time: time) else { return 0 }
                try increment("envelopes_stored")
            }
            return 1
        }
        return try db.inTransaction ? insert() : change(insert)
    }

    private func record(_ item: Item, status: UInt8, time: Int64, pending: inout [Arrival]) {
        guard !item.isReceipt else { return }
        if status == 2 { statistics.count("envelopes_known"); return }
        if status == 0 { statistics.count("envelopes_refused") }
        // A live refusal still gets one private opening attempt, even at the file storage limit.
        if identity != nil && live(item.expires,time/hourMS) {
            if status == 1 { pending.append(Arrival(item:item,time:time)) }
            else if !refused.contains(item.id) {
                if refused.count == 512 { refused.removeFirst() }
                refused.append(item.id)
                pending.append(Arrival(item:item,time:time))
            }
        }
    }

    func accept(_ item: Item, via: String, file: Bool, pending: inout [Arrival], room: Bool = true) -> UInt8 {
        let stamp = elapsed(), time = now()
        let status = (try? admit(item,via:via,time:time,room:room,linkTime:file ? nil : stamp)) ?? 0
        if status == 1 {
            if !file { budget.stored(stamp,via:via) }
            onChange?(.offer)
        }
        record(item,status:status,time:time,pending:&pending)
        return status
    }

    private func importBatch(_ items: [Item], via: String, room: Int, pending: inout [Arrival]) -> [UInt8] {
        guard !items.isEmpty else { return [] }
        let time = now()
        do {
            let statuses = try change {
                var left = room
                return try items.map { item in
                    let status = try admit(item,via:via,time:time,room:left > 0)
                    if status == 1 { left -= 1 }
                    return status
                }
            }
            for (item,status) in zip(items,statuses) { record(item,status:status,time:time,pending:&pending) }
            if statuses.contains(1) { onChange?(.offer) }
            return statuses
        } catch {
            // Even SQLITE_FULL can roll back the entire transaction. Retry only this step, one item at a time.
            var left = room
            return items.map { item in
                let status = accept(item,via:via,file:true,pending:&pending,room:left > 0)
                if status == 1 { left -= 1 }
                return status
            }
        }
    }

    func export() throws -> (Data,Int) {
        let hour = now()/hourMS
        let rows = try db.rows("""
            SELECT rowid,id,tag,expires,raw FROM inventory WHERE raw IS NOT NULL AND expires>? AND expires<=?
            ORDER BY id
            """, [hour,hour+192])
        var envelopes: [Data:Item] = [:], receipts: [Item] = [], ids: [Data] = []
        for row in rows {
            guard let item = try checked(row) else { continue }
            if item.isReceipt { receipts.append(item) }
            else { envelopes[item.id] = item; ids.append(item.id) }
        }
        let items = shuffle(ids).compactMap { envelopes[$0] } + receipts
        return (writeFile(items),items.count)
    }

    func importSteps(_ data: Data) throws -> () throws -> Imported? {
        let via = UUID().uuidString
        var file = FileReader(data), inspected = 0, done = false
        var result = Imported(stored: 0, known: 0, refused: 0, damaged: false)
        return { [self] in
            guard !done else { return nil }
            var items: [Item] = [], pending: [Arrival] = []
            for _ in 0..<16 {
                guard !file.finished, inspected < 100000 else { break }
                inspected += 1
                guard let raw = file.next() else { continue }
                items.append(try Item(raw))
            }
            for status in importBatch(items,via:via,room:4096-result.stored,pending:&pending) {
                switch status {
                case 1: result.stored += 1
                case 2: result.known += 1
                default: result.refused += 1
                }
            }
            result.truncated = !file.finished && inspected == 100000
            done = file.finished || result.truncated
            result.damaged = file.damaged
            if !pending.isEmpty {
                do { try consider(pending,time: now()) }
                catch {
                    enqueue(pending)
                    guard let failure = error as? StoreError, failure.retryable else { throw error }
                }
            }
            return result
        }
    }
}
