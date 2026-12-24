// SPDX-License-Identifier: GPL-3.0-or-later
import Foundation

struct Meeting {
    let via: String
    let time: Int64
    let skew: Bool
}

struct Statistics {
    var counters: [String:Int64] = [:]
    var meetings: [Meeting] = []
    var clock: Int64?
    var lastFlush: Int64 = 0

    mutating func count(_ name: String) { counters[name,default:0] += 1 }

    mutating func record(_ meeting: Meeting) {
        if meetings.count >= 16384 { meetings.removeFirst(1024) }
        meetings.append(meeting)
    }

    var dirty: Bool { clock != nil || !meetings.isEmpty || !counters.isEmpty }
}

extension Core {
    func increment(_ name: String, _ amount: Int64 = 1) throws {
        try db.run("INSERT INTO counter VALUES (?,?) ON CONFLICT(name) DO UPDATE SET value=value+excluded.value",
                   [name,amount])
    }

    // Keep the buffered values until COMMIT succeeds, even when the disk fills up mid-transaction.
    func change<T>(_ block: () throws -> T) throws -> T {
        var flushed = false
        let result = try db.transaction {
            let before = db.totalChanges
            let result = try block()
            if db.totalChanges != before && statistics.dirty {
                try saveStatistics()
                flushed = true
            }
            return result
        }
        if flushed { statistics = Statistics(lastFlush:elapsed()) }
        return result
    }

    @discardableResult
    func write(_ sql: String, _ args: [Any] = []) throws -> Int32 {
        func update() throws -> Int32 {
            try db.run(sql,args)
            return db.changes
        }
        return try db.inTransaction ? update() : change(update)
    }

    func flushStatistics() throws {
        guard statistics.dirty else { return }
        try db.transaction { try saveStatistics() }
        statistics = Statistics(lastFlush:elapsed())
    }

    private func saveStatistics() throws {
        if let clock = statistics.clock {
            try db.run("UPDATE meta SET value=? WHERE name='clock'", [clock])
        }
        for (name,amount) in statistics.counters { try increment(name,amount) }
        for m in statistics.meetings {
            try db.run("INSERT INTO meeting VALUES(?,?,?,1)", [m.via,m.time,m.skew ? 1 : 0])
        }
        try db.run("""
            DELETE FROM meeting WHERE rowid <= (SELECT max(rowid)-16384 FROM meeting)
            OR (time<=? AND rowid<>(SELECT coalesce(max(rowid),0) FROM meeting WHERE done=1))
            """, [clock-24*hourMS])
    }
}
