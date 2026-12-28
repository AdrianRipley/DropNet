// SPDX-License-Identifier: GPL-3.0-or-later
import Foundation
#if canImport(SQLite3)
import SQLite3
#else
import CSQLite
#endif

enum StoreError: Error {
    case sqlite(Int32), invalidDatabase, incompatibleSchema(Int64), missingKey, invalidLifetime, tooManyRows

    var retryable: Bool {
        guard case .sqlite(let rc) = self else { return false }
        return [SQLITE_BUSY,SQLITE_LOCKED,SQLITE_READONLY,SQLITE_IOERR,SQLITE_FULL,SQLITE_CONSTRAINT].contains(rc)
    }
}

struct Row {
    fileprivate let values: [String: Any]
    func int(_ key: String) throws -> Int64 {
        guard let value = values[key] as? Int64 else { throw StoreError.invalidDatabase }
        return value
    }
    func string(_ key: String) throws -> String {
        guard let value = values[key] as? String else { throw StoreError.invalidDatabase }
        return value
    }
    func bytes(_ key: String) throws -> Data {
        guard let value = values[key] as? Data else { throw StoreError.invalidDatabase }
        return value
    }
    func isNull(_ key: String) -> Bool { values[key] == nil }
}

final class Database {
    private let handle: OpaquePointer
    private let transient = unsafeBitCast(-1, to: sqlite3_destructor_type.self)
    var inTransaction: Bool { sqlite3_get_autocommit(handle) == 0 }
    var totalChanges: Int64 { sqlite3_total_changes64(handle) }
    var changes: Int32 { sqlite3_changes(handle) }

    init(_ path: String) throws {
        var db: OpaquePointer?
        let rc = sqlite3_open_v2(path, &db, SQLITE_OPEN_READWRITE | SQLITE_OPEN_CREATE, nil)
        guard rc == SQLITE_OK, let connection = db else {
            sqlite3_close(db)
            throw StoreError.sqlite(rc)
        }
        handle = connection
        sqlite3_limit(handle, SQLITE_LIMIT_LENGTH, 65536)
        try run("PRAGMA trusted_schema = OFF")
        try run("PRAGMA secure_delete = ON")
        try run("PRAGMA foreign_keys = ON")
        let version = try count("PRAGMA user_version", key: "user_version")
        if version == 0 {
            guard try count("SELECT count(*) n FROM sqlite_master") == 0 else { throw StoreError.invalidDatabase }
            try transaction {
                for statement in Self.schema + Self.version2 { try run(statement) }
                try run(Self.version3)
                try run("PRAGMA user_version = 3")
            }
        } else if !(1...3).contains(version) { throw StoreError.incompatibleSchema(version) }
        guard try rows("PRAGMA quick_check(1)").first?.string("quick_check") == "ok" else {
            throw StoreError.invalidDatabase
        }
        for table in Self.tables {
            guard try count("SELECT count(*) n FROM sqlite_master WHERE type='table' AND name=?", [table]) == 1
            else { throw StoreError.invalidDatabase }
        }
        let mode = try rows("PRAGMA journal_mode=WAL").first?.string("journal_mode")
        guard mode == "wal" || (path == ":memory:" && mode == "memory") else { throw StoreError.invalidDatabase }
        try run("PRAGMA synchronous = FULL")
        // Request a hardware flush on Apple for both committed writes and WAL checkpoints.
        try run("PRAGMA fullfsync = ON")
        try run("PRAGMA checkpoint_fullfsync = ON")
        if version == 1 || version == 2 {
            try transaction {
                if version == 1 { for statement in Self.version2 { try run(statement) } }
                try run(Self.version3)
                try run("PRAGMA user_version = 3")
            }
        }
        // Find the next sixteen releases without sorting the entire remaining queue each time.
        try run("CREATE INDEX IF NOT EXISTS due_release ON due(release)")
    }

    deinit { sqlite3_close(handle) }

    func transaction<T>(_ block: () throws -> T) throws -> T {
        try run("BEGIN IMMEDIATE")
        do {
            let result = try block()
            try run("COMMIT")
            return result
        } catch {
            try? run("ROLLBACK")
            throw error
        }
    }

    func run(_ sql: String, _ args: [Any] = []) throws { _ = try rows(sql, args) }

    func count(_ sql: String, _ args: [Any] = [], key: String = "n") throws -> Int64 {
        guard let first = try rows(sql, args).first else { throw StoreError.invalidDatabase }
        return try first.int(key)
    }

    func rows(_ sql: String, _ args: [Any] = [], tolerateInvalidFields: Bool = false) throws -> [Row] {
        var pointer: OpaquePointer?
        let result = sqlite3_prepare_v2(handle, sql, -1, &pointer, nil)
        guard result == SQLITE_OK, let statement = pointer else { throw StoreError.sqlite(result) }
        defer { sqlite3_finalize(statement) }
        guard sqlite3_bind_parameter_count(statement) == args.count else { throw StoreError.invalidDatabase }
        for (index, arg) in args.enumerated() {
            let i = Int32(index+1), rc: Int32
            switch arg {
            case let n as Int64: rc = sqlite3_bind_int64(statement, i, n)
            case let n as Int: rc = sqlite3_bind_int64(statement, i, Int64(n))
            case let s as String:
                guard s.utf8.count <= 65536 else { throw StoreError.invalidDatabase }
                rc = sqlite3_bind_text(statement, i, s, Int32(s.utf8.count), transient)
            case let data as Data:
                guard data.count <= 65536 else { throw StoreError.invalidDatabase }
                rc = data.withUnsafeBytes { sqlite3_bind_blob(statement, i, $0.baseAddress, Int32(data.count), transient) }
            case is NSNull: rc = sqlite3_bind_null(statement, i)
            default: throw StoreError.invalidDatabase
            }
            guard rc == SQLITE_OK else { throw StoreError.sqlite(rc) }
        }
        var resultRows: [Row] = [], budget = 16 * 1024 * 1024
        while true {
            let rc = sqlite3_step(statement)
            if rc == SQLITE_DONE { return resultRows }
            guard rc == SQLITE_ROW else { throw StoreError.sqlite(rc) }
            guard resultRows.count < 16384 else { throw StoreError.tooManyRows }
            var fields: [String: Any] = [:]
            for i in 0..<sqlite3_column_count(statement) {
                let key = String(cString: sqlite3_column_name(statement, i))
                let type = sqlite3_column_type(statement, i)
                if type == SQLITE_NULL { continue }
                if type == SQLITE_INTEGER { fields[key] = sqlite3_column_int64(statement, i); continue }
                let length = Int(sqlite3_column_bytes(statement, i))
                budget -= length
                guard budget >= 0 else { throw StoreError.tooManyRows }
                var data = Data()
                if length > 0 {
                    guard let p = sqlite3_column_blob(statement, i) else { throw StoreError.invalidDatabase }
                    data = Data(bytes: p, count: length)
                }
                if type == SQLITE_BLOB { fields[key] = data }
                else if type == SQLITE_TEXT, let text = strictUTF8(data) { fields[key] = text }
                else if tolerateInvalidFields { fields[key] = NSNull() }
                else { throw StoreError.invalidDatabase }
            }
            resultRows.append(Row(values: fields))
        }
    }

    private static let tables = ["meta","contact","message","inventory","due","delivered","weekly","counter","meeting"]
    // Legacy delivery rows can lack the original envelope. Keep their id until expiry.
    private static let version2 = [
        "ALTER TABLE delivered ADD COLUMN sender BLOB",
        "ALTER TABLE delivered ADD COLUMN commitment BLOB",
        "ALTER TABLE delivered ADD COLUMN seen INTEGER",
        "CREATE UNIQUE INDEX deliveries ON delivered(sender,commitment)",
        "CREATE INDEX relayed ON inventory(via,arrival) WHERE own=0 AND tag=212 AND raw IS NOT NULL",
        "CREATE INDEX oldest ON inventory(arrival) WHERE own=0 AND tag=212 AND raw IS NOT NULL"
    ]
    // NULL on old rows. We cannot infer the recipient of a past send from today's contact.
    private static let version3 = "ALTER TABLE message ADD COLUMN earlier INTEGER"
    private static let schema = [
        "CREATE TABLE meta (name TEXT PRIMARY KEY, value INTEGER NOT NULL)",
        "INSERT INTO meta VALUES ('clock',0),('receipts',1)",
        """
        CREATE TABLE contact (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE NOT NULL,
            code TEXT UNIQUE NOT NULL, verified INTEGER NOT NULL, pending TEXT, weekly BLOB)
        """,
        """
        CREATE TABLE message (id INTEGER PRIMARY KEY AUTOINCREMENT, contact INTEGER NOT NULL,
            eid BLOB UNIQUE NOT NULL, text TEXT NOT NULL, created INTEGER NOT NULL, received INTEGER NOT NULL,
            expires INTEGER NOT NULL, state TEXT NOT NULL, secret BLOB, taken INTEGER DEFAULT 0,
            unread INTEGER DEFAULT 0, unsupported INTEGER DEFAULT 0)
        """,
        "CREATE INDEX conversation ON message(contact,received,id)",
        """
        CREATE TABLE inventory (id BLOB PRIMARY KEY, tag INTEGER NOT NULL, expires INTEGER NOT NULL,
            raw BLOB, own INTEGER DEFAULT 0, via TEXT, arrival INTEGER NOT NULL,
            opening INTEGER DEFAULT 0, preferred INTEGER DEFAULT 0)
        """,
        "CREATE INDEX inventory_kind ON inventory(tag,raw IS NULL)",
        "CREATE TABLE due (id BLOB PRIMARY KEY, raw BLOB NOT NULL, release INTEGER NOT NULL)",
        "CREATE TABLE delivered (id BLOB PRIMARY KEY, until INTEGER NOT NULL)",
        "CREATE TABLE weekly (last INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, seen INTEGER)",
        "CREATE TABLE counter (name TEXT PRIMARY KEY, value INTEGER NOT NULL)",
        "CREATE TABLE meeting (via TEXT, time INTEGER, skew INTEGER, done INTEGER)",
        "CREATE INDEX meeting_time ON meeting(time)"
    ]
}
