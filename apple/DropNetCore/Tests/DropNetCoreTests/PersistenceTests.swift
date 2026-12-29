// SPDX-License-Identifier: GPL-3.0-or-later
import XCTest
@testable import DropNetCore

final class PersistenceTests: XCTestCase {
    let time = Time()
    let file = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    override func tearDown() { try? FileManager.default.removeItem(at:file) }

    func testImportCommitsPerStepInsteadOfPerItem() throws {
        let items = try (1...16).map { try pseudo(Int64($0)).0 }
        let n = try time.node(LocalIdentity(),path:file.path)
        try n.db.run("PRAGMA wal_checkpoint(TRUNCATE)")
        XCTAssertEqual(try n.importFile(writeFile(items)).stored,16)
        // SQLite WAL format: 32-byte header, 24-byte frame header, nonzero database size at commit.
        let wal = try Data(contentsOf:URL(fileURLWithPath:file.path+"-wal"))
        XCTAssertEqual(try n.db.count("SELECT count(*) n FROM inventory WHERE opening=1"),16)
        guard wal.count >= 32 else { return XCTFail("Missing WAL header") }
        let page = Int(number(wal[8..<12]))
        let commits = stride(from:32,to:wal.count-7,by:24+page).filter { number(wal[$0+4..<$0+8]) != 0 }
        XCTAssertEqual(commits.count,2, "One commit for admission, one for private opening results")
    }

    func testImportRecoversAfterSQLiteFull() throws {
        let n = try time.node()
        try n.db.run("PRAGMA max_page_count=1")
        let items = try (1...200).map { try pseudo(Int64($0)).0 }
        let first = try n.importFile(writeFile(items))
        XCTAssertGreaterThan(first.stored,0)
        XCTAssertGreaterThan(first.refused,0)
        XCTAssertEqual(first.stored+first.refused,items.count)
        XCTAssertEqual(try n.export().1,first.stored)
        try n.db.run("PRAGMA max_page_count=10000")
        let second = try n.importFile(writeFile(items))
        XCTAssertEqual(second,Imported(stored:first.refused,known:first.stored,refused:0,damaged:false))
        XCTAssertEqual(try n.counters()["envelopes_stored"],200)
    }

    func testOpeningFailureDoesNotLoseOtherResultsInTheStep() throws {
        let n = try time.node(LocalIdentity())
        try n.db.run("""
            CREATE TRIGGER broken AFTER UPDATE OF opening ON inventory WHEN NEW.expires=494001
            BEGIN SELECT RAISE(ROLLBACK,'full'); END
            """)
        let data = try writeFile([pseudo(1).0,pseudo(10000).0,pseudo(2).0])
        XCTAssertEqual(try n.importFile(data).stored,3)
        XCTAssertEqual(try n.db.count("SELECT count(*) n FROM inventory WHERE opening=1"),2)
        try n.db.run("DROP TRIGGER broken")
        _ = try n.maintain()
        XCTAssertEqual(try n.db.count("SELECT count(*) n FROM inventory WHERE opening=1"),3)
        XCTAssertTrue(n.deferred.isEmpty)
    }

    func testImportPublishesOnlyCommittedStepsAndIsolatesRollback() throws {
        let items = try (1...16).map { try pseudo(Int64($0)).0 }
        let broken = try pseudo(10000).0, last = try pseudo(17).0
        do {
            let n = try time.node(path:file.path), observer = try Database(file.path)
            var visible: [Int64] = []
            n.onChange = { change in
                if change == .offer {
                    visible.append((try? observer.count("SELECT count(*) n FROM inventory")) ?? -1)
                }
            }
            let next = try n.importSteps(writeFile(items + [last,broken,last,items[0],pseudo(18).0]))
            XCTAssertEqual(try next()?.stored,16)
            XCTAssertEqual(visible,[16])
            try n.db.run("""
                CREATE TRIGGER broken AFTER INSERT ON inventory WHEN NEW.expires=494001
                BEGIN SELECT RAISE(ROLLBACK,'full'); END
                """)
            XCTAssertEqual(try next(),Imported(stored:18,known:2,refused:1,damaged:false))
            XCTAssertNil(try next())
            XCTAssertFalse(n.db.inTransaction)
            XCTAssertNil(try n.lookup(broken.id))
        }
        let n = try time.node(path:file.path)
        XCTAssertEqual(try n.export().1,18)
        XCTAssertEqual(try n.counters()["envelopes_stored"],18)
        XCTAssertEqual(try n.counters()["envelopes_known"],2)
        XCTAssertEqual(try n.counters()["envelopes_refused"],1)
    }

    func testReceiptCapacityProtectsCarriedIdsAndReplacesEarliestExpiry() throws {
        let long = try pseudo(1), short = try pseudo(10000), carried = try pseudo(2), other = try pseudo(3)
        do {
            let n = try time.node(path:file.path)
            n.receiptCapacity = 2
            XCTAssertEqual(try n.importFile(writeFile([long.1,short.1,carried.0])).stored,3)
            XCTAssertEqual(try n.importFile(writeFile([other.1])).refused,1)
            XCTAssertEqual(try n.importFile(writeFile([carried.1])).stored,1)
        }
        let n = try time.node(path:file.path)
        XCTAssertNil(try n.lookup(short.0.id))
        XCTAssertEqual(try n.lookup(long.0.id)?.raw,long.1.raw)
        XCTAssertEqual(try n.lookup(carried.0.id)?.raw,carried.1.raw)
        XCTAssertEqual(try n.importFile(writeFile([short.0])).known,1)
    }

    func testNoWritesForEmptyLinksAndFlushOnClose() throws {
        try Data().write(to:file)
        do {
            let node = try time.node(path:file.path)
            let observer = try Database(file.path)
            let version = try observer.count("PRAGMA data_version",key:"data_version")
            let changes = node.db.totalChanges
            for i in 0..<1000 {
                time.ms += 1
                let session = try XCTUnwrap(node.open(initiator:false,neighbour:String(i),link:.network))
                session.start()
                XCTAssertEqual(session.end(),.failed)
            }
            XCTAssertEqual(try node.counters()["encounters_broken"],1000)
            XCTAssertEqual(try node.overview().encounters,0)
            XCTAssertEqual(node.db.totalChanges,changes)
            XCTAssertEqual(try observer.count("PRAGMA data_version",key:"data_version"),version)
        }
        let reopened = try time.node(path:file.path)
        XCTAssertEqual(try reopened.counters()["encounters_broken"],1000)
        XCTAssertEqual(try reopened.db.count("SELECT value n FROM meta WHERE name='clock'"),time.ms)
    }

    func testStatisticsContentMinuteAndSkew() throws {
        let n = try time.node(), other = Time()
        other.ms += 2*hourMS
        let peer = try other.node()
        for via in ["a","b"] {
            let i = try XCTUnwrap(peer.open(initiator:true,neighbour:via,link:.bluetooth))
            let r = try XCTUnwrap(n.open(initiator:false,neighbour:via,link:.bluetooth))
            i.start()
            r.start()
            r.received(try XCTUnwrap(i.poll()))
            XCTAssertEqual(r.end(),.failed)
            _ = i.end()
        }
        XCTAssertFalse(try n.overview().clockSuspect)
        XCTAssertNil(try n.overview().lastEncounter)
        try meet(peer,n,via:"a")
        try meet(peer,n,via:"b")
        XCTAssertTrue(try n.overview().clockSuspect)
        XCTAssertEqual(try n.overview().lastEncounter,time.ms)
        XCTAssertEqual(try n.overview().encounters,2)
        time.mono = 59999
        _ = try n.maintain()
        XCTAssertEqual(try n.db.count("SELECT count(*) n FROM meeting"),0)
        time.mono += 1
        _ = try n.maintain()
        XCTAssertEqual(try n.db.count("SELECT count(*) n FROM meeting"),2)
        try meet(peer,n,via:"c")
        _ = try n.maintain()
        XCTAssertEqual(try n.db.count("SELECT count(*) n FROM meeting"),2)
        _ = try n.importFile(writeFile([pseudo(1).0]))
        XCTAssertEqual(try n.db.count("SELECT count(*) n FROM meeting"),3)
        XCTAssertEqual(try n.db.count("SELECT value n FROM counter WHERE name='encounters_done'"),3)
        time.ms += 24*hourMS
        XCTAssertFalse(try n.overview().clockSuspect)
        var stats = Statistics()
        for i in 0..<20000 { stats.record(Meeting(via:String(i),time:1,skew:false)) }
        XCTAssertLessThanOrEqual(stats.meetings.count,16384)
    }

    func testDamagedRowsDoNotStopTheNode() throws {
        let n = try time.node(LocalIdentity()), source = try time.node(LocalIdentity())
        let peer = try source.add(n)
        _ = try n.add(source)
        let items = try (1...4).map { try pseudo(Int64($0)).0 }
        _ = try n.importFile(writeFile(items))
        try n.db.run("UPDATE inventory SET raw=?,opening=0 WHERE id=?", [items[1].raw,items[0].id])
        try n.db.run("UPDATE inventory SET expires=expires+1 WHERE id=?", [items[1].id])
        try n.db.run("UPDATE inventory SET tag=100 WHERE id=?", [items[2].id])
        try n.db.run("UPDATE inventory SET raw=? WHERE id=?", [Data([0]),items[3].id])
        XCTAssertNil(try n.lookup(items[1].id))
        _ = try n.maintain()
        XCTAssertNil(try n.lookup(items[0].id))
        XCTAssertEqual(try n.inventory(time.ms/hourMS).count,1)
        XCTAssertEqual(try n.export().1,0)
        XCTAssertEqual(try n.overview().bytes,0)
        XCTAssertEqual(try source.send(contact:peer,text:"still here",days:1),.saved)
        try meet(source,n)
        XCTAssertEqual(try n.chats().first?.last.text,"still here")
        try n.db.run("UPDATE due SET raw=?,release=0", [Data([0])])
        _ = try n.maintain()
        XCTAssertEqual(try n.db.count("SELECT count(*) n FROM due"),0)
    }

    func testRefusalAndWriteFailureOnRestart() throws {
        let owner = try LocalIdentity(), vault = Vault(), a = try time.node(LocalIdentity())
        do {
            let b = try time.node(owner,path:file.path,vault:vault)
            _ = try b.add(a)
            let peer = try a.add(b)
            XCTAssertEqual(try a.send(contact:peer,text:"readable",days:1),.saved)
            try b.db.run("CREATE TRIGGER broken BEFORE INSERT ON inventory BEGIN SELECT RAISE(ABORT,'full'); END")
            let log = try meet(a,b)
            XCTAssertEqual(log.first { $0.first == 7 }?.last,0)
            XCTAssertEqual(b.refused.count,1)
            XCTAssertEqual(try b.chats().first?.last.text,"readable")
            XCTAssertEqual(try b.export().1,0)
            try b.db.run("DROP TRIGGER broken")
            try b.db.run("CREATE TRIGGER full BEFORE INSERT ON inventory BEGIN SELECT RAISE(ABORT,'full'); END")
            try b.db.run("UPDATE due SET release=0")
        }
        let reopened = try time.node(owner,path:file.path,vault:vault)
        XCTAssertEqual(try reopened.maintain(),time.ms+60000)
        XCTAssertEqual(try reopened.chats().first?.last.text,"readable")
        XCTAssertEqual(try reopened.db.count("SELECT count(*) n FROM due"),1)
        try reopened.db.run("DROP TRIGGER full")
        _ = try reopened.maintain()
        XCTAssertEqual(try reopened.export().1,1)
    }

    func testOwnReceiptAfterRelayRefusalAndRestartWithFullReceiptTable() throws {
        for enabled in [true, false] {
            let path = file.appendingPathExtension(String(enabled))
            defer { try? FileManager.default.removeItem(at:path) }
            let owner = try LocalIdentity(), vault = Vault(), sender = try time.node(LocalIdentity())
            let old = try pseudo(1).1
            let id: Data
            do {
                let b = try time.node(owner,path:path.path,vault:vault)
                b.capacity = 0
                b.receiptCapacity = 1
                XCTAssertTrue(b.learn([old]))
                let peer = try sender.add(b)
                _ = try b.add(sender)
                XCTAssertEqual(try sender.send(contact:peer,text:"here",days:1),.saved)
                id = try XCTUnwrap(sender.db.rows("SELECT eid FROM message").first?.bytes("eid"))
                let log = try meet(sender,b)
                XCTAssertTrue(log.contains { $0.first == 7 && $0.last == 0 })
                XCTAssertEqual(try b.chats().first?.last.text,"here")
                XCTAssertNil(try b.lookup(id))
                XCTAssertEqual(try b.db.count("SELECT count(*) n FROM due"),1)
                if !enabled { try b.saveReceipts(false) }
            }
            do {
                let b = try time.node(owner,path:path.path,vault:vault)
                b.receiptCapacity = 1
                time.ms += hourMS
                _ = try b.maintain()
                XCTAssertEqual(try b.db.count("SELECT count(*) n FROM due"),0)
                XCTAssertEqual(try b.db.count("SELECT count(*) n FROM inventory WHERE tag=164"),1)
                XCTAssertEqual(try b.counters()["receipts_released"],enabled ? 1 : 0)
                XCTAssertEqual(try b.lookup(old.id) != nil,!enabled)
                XCTAssertFalse(b.learn([try pseudo(2).1]))
            }
            let b = try time.node(owner,path:path.path,vault:vault)
            XCTAssertEqual(try b.lookup(id)?.isReceipt == true,enabled)
            if enabled {
                XCTAssertEqual(try b.db.count("SELECT preferred n FROM inventory WHERE id=?", [id]),1)
                _ = try sender.importFile(b.export().0)
                XCTAssertEqual(try sender.chats().first?.last.state,.delivered)
            }
        }
    }

    func testWeeklyReadRefusalDoesNotBlockStartOrDueReceipts() throws {
        final class LockedVault: KeyVault {
            struct Locked: Error {}
            var reads = 0, locked = true
            let vault = Vault()
            func save(name: String, secret: Data) { vault.save(name:name, secret:secret) }
            func load(name: String) throws -> Data? {
                reads += 1
                if locked { throw Locked() }
                return vault.load(name:name)
            }
            func delete(name: String) { vault.delete(name:name) }
        }
        let vault = LockedVault(), owner = try LocalIdentity(), a = try time.node(LocalIdentity())
        do {
            let b = try time.node(owner,path:file.path,vault:vault.vault)
            let peer = try a.add(b)
            _ = try b.add(a)
            XCTAssertEqual(try a.send(contact:peer,text:"first",days:1),.saved)
            try meet(a,b)
            XCTAssertEqual(try a.send(contact:peer,text:"second",days:1),.saved)
            let second = try Item(XCTUnwrap(a.db.rows("SELECT raw FROM inventory ORDER BY rowid DESC").first?.bytes("raw")))
            var pending: [Arrival] = []
            XCTAssertEqual(b.accept(second,via:"v",file:true,pending:&pending),1)
        }
        let keys = vault.vault.values
        time.ms += hourMS
        let b = try Node.open(database:file.path,identity:owner,vault:vault,wall:{ self.time.ms },elapsed:{ 0 })
        XCTAssertEqual(b.me,owner.publicIdentity)
        XCTAssertEqual(vault.reads,0)
        XCTAssertThrowsError(try b.maintain()) { XCTAssertTrue($0 is LockedVault.Locked) }
        XCTAssertEqual(try b.counters()["receipts_released"],1)
        XCTAssertEqual(try b.overview().unread,1)
        XCTAssertEqual(vault.vault.values,keys)
        vault.locked = false
        _ = try b.maintain()
        XCTAssertEqual(try b.overview().unread,2)
        XCTAssertEqual(vault.vault.values,keys)
    }

    func testMaintenanceYieldsBetweenDueAndOpeningBatches() throws {
        let b = try time.node(LocalIdentity()), a = try time.node(LocalIdentity())
        let peer = try a.add(b)
        _ = try b.add(a)
        for i in 1...17 {
            let item = try pseudo(Int64(i)).1
            try b.db.run("INSERT INTO delivered(id,until) VALUES(?,?)", [item.id,item.expires+24])
            try b.db.run("INSERT INTO due VALUES(?,?,0)", [item.id,item.raw])
            XCTAssertEqual(try a.send(contact:peer,text:String(i),days:1),.saved)
        }
        XCTAssertEqual(try a.send(contact:peer,text:"last",days:1),.saved)
        var pending: [Arrival] = []
        for row in try a.db.rows("SELECT raw FROM inventory ORDER BY rowid") {
            XCTAssertEqual(b.accept(try Item(row.bytes("raw")),via:"v",file:true,pending:&pending),1)
        }
        b.senderCapacity = 1
        var sawFirstBatch = false, complete = false
        for _ in 0..<12 {
            let next = try b.maintenanceStep()
            let due = try b.db.count("SELECT count(*) n FROM due")
            if due == 1, try b.overview().unread == 0 { sawFirstBatch = true }
            if next != nil { complete = true; break }
        }
        XCTAssertTrue(sawFirstBatch)
        XCTAssertTrue(complete,"a sender at capacity must not cause an endless retry")
        XCTAssertEqual(try b.overview().unread,1)
        XCTAssertEqual(try b.counters()["receipts_released"],17)
        b.senderCapacity = 18
        var sawOpeningBatch = false
        for _ in 0..<12 {
            let next = try b.maintenanceStep()
            if try b.overview().unread == 17 { sawOpeningBatch = true }
            if next != nil { break }
        }
        XCTAssertTrue(sawOpeningBatch)
        XCTAssertEqual(try b.overview().unread,18)
    }

    func testDeferredHoldsNotifyAndVerificationSurvivesInterruptedMaintenance() throws {
        let owner = try LocalIdentity(), vault = Vault(), sender = try time.node(LocalIdentity())
        do {
            let b = try time.node(owner,path:file.path,vault:vault)
            let recipient = try sender.add(b), peer = try b.add(sender,false)
            var requests = 0, held = false
            b.requestMaintenance = { requests += 1 }
            XCTAssertEqual(try sender.send(contact:recipient,text:"here",days:1),.saved)
            try meet(sender,b)
            XCTAssertEqual(requests,1)
            XCTAssertEqual(try b.overview().heldBack,0)
            b.onChange = { if $0 == .other { held = true } }
            _ = try b.maintain()
            XCTAssertTrue(held)
            XCTAssertEqual(try b.overview().heldBack,1)
            XCTAssertTrue(try b.verify(contact:peer,shown:XCTUnwrap(sender.me)))
            XCTAssertEqual(requests,2)
            XCTAssertTrue(try b.chats().isEmpty)
        }
        let reopened = try time.node(owner,path:file.path,vault:vault)
        XCTAssertEqual(try reopened.overview().heldBack,0)
        XCTAssertEqual(try reopened.chats().first?.last.text,"here")
    }

    func testRealSQLiteFullDoesNotAcknowledgeAWrite() throws {
        let n = try time.node(LocalIdentity())
        try n.db.run("PRAGMA max_page_count=1")
        var pending: [Arrival] = []
        var refused: Item?
        for i in 1...200 {
            let item = try pseudo(Int64(i)).0
            let status = n.accept(item,via:"v",file:true,pending:&pending)
            if status == 0 { refused = item; break }
            XCTAssertEqual(status,1)
        }
        let item = try XCTUnwrap(refused)
        XCTAssertEqual(pending.last?.item.id,item.id)
        XCTAssertNil(try n.lookup(item.id))
        XCTAssertFalse(n.db.inTransaction)
        XCTAssertThrowsError(try n.db.run("CREATE TABLE overflow(data BLOB)")) { error in
            guard case StoreError.sqlite(13) = error else { return XCTFail("expected SQLITE_FULL") }
        }
        try n.db.run("PRAGMA max_page_count=10000")
        XCTAssertEqual(n.accept(item,via:"v",file:true,pending:&pending),1)
    }

    func testDeletedTextAndReceiptPrivacyAcrossRestartAndClockRollback() throws {
        let owner = try LocalIdentity(), vault = Vault()
        let a = try time.node(LocalIdentity()), b = try time.node(LocalIdentity())
        do {
            let n = try time.node(owner,path:file.path,vault:vault)
            let contact = try n.add(a)
            _ = try n.add(b,name:"second")
            for sender in [a,b] {
                XCTAssertEqual(try sender.send(contact:sender.add(n),text:"one",days:3),.saved)
                _ = try n.importFile(sender.export().0)
            }
            XCTAssertEqual(try n.db.count("SELECT count(*) n FROM due"),2)
            let message = try XCTUnwrap(n.messages(contact:contact,limit:1).first)
            XCTAssertTrue(try n.delete(message:message.id))
            time.ms -= 25*hourMS
            try n.removeContact(contact)
            XCTAssertEqual(try n.db.count("SELECT count(*) n FROM due"),1)
            XCTAssertEqual(try n.db.count("SELECT count(*) n FROM delivered"),2)
        }
        do {
            let n = try time.node(owner,path:file.path,vault:vault)
            XCTAssertEqual(try n.db.count("SELECT count(*) n FROM due"),1)
            try n.saveReceipts(false)
            XCTAssertEqual(try n.db.count("SELECT count(*) n FROM due"),0)
            try n.saveReceipts(true)
        }
        time.ms += 26*hourMS
        let n = try time.node(owner,path:file.path,vault:vault)
        XCTAssertTrue(n.receipts)
        XCTAssertEqual(try n.counters()["receipts_released"],0)
        XCTAssertEqual(try n.overview().carried,2)
    }

    func testFailedDisableIsRetriedAndCannotReviveOldReceipts() throws {
        for enable in [false,true] {
            let a = try time.node(LocalIdentity()), b = try time.node(LocalIdentity())
            _ = try b.add(a)
            XCTAssertEqual(try a.send(contact:a.add(b),text:"test",days:1),.saved)
            try meet(a,b)
            try b.db.run("CREATE TRIGGER broken BEFORE DELETE ON due BEGIN SELECT RAISE(ABORT,'full'); END")
            XCTAssertThrowsError(try b.saveReceipts(false))
            XCTAssertFalse(b.receipts)
            try b.db.run("DROP TRIGGER broken")
            if enable { try b.saveReceipts(true) }
            _ = try b.maintain()
            XCTAssertEqual(try b.db.count("SELECT count(*) n FROM due"),0)
            XCTAssertEqual(try b.db.count("SELECT value n FROM meta WHERE name='receipts'"),enable ? 1 : 0)
        }
    }

    func testReceiptPromotionReusesRememberedSlotAfterRestart() throws {
        let old = try pseudo(1), new = try pseudo(2)
        do {
            let n = try time.node(path:file.path)
            n.receiptCapacity = 1
            XCTAssertEqual(try n.importFile(writeFile([old.1,new.0])).stored,2)
            try n.db.run("UPDATE inventory SET raw=NULL WHERE id=?", [new.0.id])
            try n.db.run("""
                WITH RECURSIVE seq(x) AS (VALUES(1) UNION ALL SELECT x+1 FROM seq WHERE x<4095)
                INSERT INTO inventory(id,tag,expires,arrival) SELECT randomblob(16),212,494072,0 FROM seq
                """)
            XCTAssertEqual(try n.importFile(writeFile([new.1])).stored,1)
        }
        let n = try time.node(path:file.path)
        XCTAssertEqual(try n.db.count("SELECT count(*) n FROM inventory WHERE raw IS NULL"),4096)
        XCTAssertEqual(try n.export().0,writeFile([new.1]))
        XCTAssertEqual(try n.importFile(writeFile([old.0])).known,1)
    }

    func testMigrationRetainsLegacyDeliveryIds() throws {
        let key = try pseudo(1).0.id
        do {
            let db = try Database(file.path)
            try db.run("DROP TABLE delivered")
            try db.run("DROP INDEX due_release")
            try db.run("DROP INDEX relayed")
            try db.run("DROP INDEX oldest")
            try db.run("CREATE TABLE delivered (id BLOB PRIMARY KEY, until INTEGER NOT NULL)")
            try db.run("INSERT INTO delivered VALUES(?,?)",[key,494096])
            try db.run("ALTER TABLE message DROP COLUMN earlier")
            try db.run("PRAGMA user_version=1")
        }
        let n = try time.node(path:file.path)
        XCTAssertEqual(try n.db.count("PRAGMA user_version",key:"user_version"),3)
        XCTAssertEqual(try n.db.rows("PRAGMA index_info(due_release)").first?.string("name"),"release")
        XCTAssertEqual(try n.db.count("SELECT count(*) n FROM delivered WHERE id=? AND sender IS NULL",[key]),1)
    }

    func testRollbackClockAndSecureDeletion() throws {
        let owner = try LocalIdentity(), vault = Vault(), b = try time.node(LocalIdentity())
        let body = "something not to leave in the log"
        let wal = URL(fileURLWithPath:file.path+"-wal")
        do {
            let a = try time.node(owner,path:file.path,vault:vault)
            XCTAssertEqual(try a.db.count("PRAGMA secure_delete",key:"secure_delete"),1)
            XCTAssertEqual(try a.db.rows("PRAGMA journal_mode").first?.string("journal_mode"),"wal")
            let peer = try a.add(b)
            XCTAssertEqual(try a.send(contact:peer,text:body,days:7),.saved)
            let id = try XCTUnwrap(a.chats().first?.last.id)
            XCTAssertTrue(try a.cancel(message:id))
            XCTAssertTrue(try a.delete(message:id))
            XCTAssertEqual(try Data(contentsOf:wal).count,0)
            XCTAssertEqual(try a.send(contact:peer,text:body,days:7),.saved)
            time.ms -= 200*hourMS
            try a.removeContact(peer)
            XCTAssertEqual(try Data(contentsOf:wal).count,0)
            XCTAssertNil(try Data(contentsOf:file).range(of:Data(body.utf8)))
            XCTAssertEqual(try a.db.count("SELECT count(*) n FROM inventory WHERE tag=212"),0)
            XCTAssertEqual(try a.export().1,0)
            time.ms += 200*hourMS
            XCTAssertEqual(try a.export().1,2)
        }
        let reopened = try time.node(owner,path:file.path,vault:vault)
        XCTAssertEqual(try reopened.db.rows("PRAGMA journal_mode").first?.string("journal_mode"),"wal")
        XCTAssertTrue(try reopened.chats().isEmpty)
        for url in [file,wal] {
            XCTAssertNil(try Data(contentsOf:url).range(of:Data(body.utf8)))
        }
    }

    func testUnreadableContactStaysInStoreAndMissingWeeklyKeyIsRenewed() throws {
        let owner = try LocalIdentity(), vault = Vault()
        do {
            let node = try time.node(owner,path:file.path,vault:vault)
            let id = try node.add(time.node(LocalIdentity()))
            _ = try node.add(time.node(LocalIdentity()),name:"other")
            try node.db.run("UPDATE contact SET code=CAST(x'ff' AS TEXT) WHERE id=?", [id])
            vault.values.removeAll()
        }
        let reopened = try time.node(owner,path:file.path,vault:vault)
        XCTAssertEqual(try reopened.contacts().map { $0.name },["other"])
        XCTAssertEqual(try reopened.db.count("SELECT count(*) n FROM contact"),2)
        XCTAssertEqual(try reopened.db.count("SELECT count(*) n FROM weekly"),1)
        XCTAssertEqual(vault.values.count,1)
    }

    func testWeeklyDeletionWaitsAFullHourAfterFirstObservation() throws {
        let vault = Vault(), node = try time.node(LocalIdentity(),vault:vault)
        let first = try XCTUnwrap(vault.values.keys.first)
        time.ms += 528*hourMS
        _ = try node.maintain()
        time.ms += hourMS-1
        _ = try node.maintain()
        XCTAssertNotNil(vault.values[first])
        time.ms += 1
        _ = try node.maintain()
        XCTAssertNil(vault.values[first])
    }

    func testWeeklyDeletionNeedsTwoRealObservations() throws {
        let vault = Vault(), n = try time.node(LocalIdentity(),vault:vault)
        let first = try XCTUnwrap(vault.values.keys.first)
        time.ms += 528*hourMS
        _ = try n.maintain()
        time.ms -= hourMS
        _ = try n.maintain() // logical clock is still ahead by one hour
        time.ms += 2*hourMS
        _ = try n.maintain()
        XCTAssertNotNil(vault.values[first])
        time.ms += hourMS
        _ = try n.maintain()
        XCTAssertNil(vault.values[first])
    }

    func testWeeklyAfterFutureJumpsAndBadVault() throws {
        let vault = Vault(), node = try time.node(LocalIdentity(),vault:vault), a = try time.node(LocalIdentity())
        let peer = try a.add(node)
        _ = try node.add(a)
        let hour = time.ms/hourMS
        let weekly = try node.weekly(hour)
        for i in 1...10 { _ = try node.weekly(hour+Int64(i*700)) }
        XCTAssertEqual(try node.weekly(hour),weekly)
        try a.db.run("UPDATE contact SET weekly=? WHERE id=?", [weekly,peer])
        XCTAssertEqual(try a.send(contact:peer,text:"weekly",days:1),.saved)
        try meet(a,node)
        XCTAssertEqual(try node.chats().first?.last.text,"weekly")
        let ahead = try node.weekly(hour+7000)
        try a.db.run("UPDATE contact SET weekly=? WHERE id=?", [ahead,peer])
        time.ms += 1000
        XCTAssertEqual(try a.send(contact:peer,text:"ahead",days:1),.saved)
        try meet(a,node)
        XCTAssertEqual(try node.chats().first?.last.text,"ahead")
        let middle = try node.weekly(hour+700)
        try a.db.run("UPDATE contact SET weekly=? WHERE id=?", [middle,peer])
        time.ms += 1000
        XCTAssertEqual(try a.send(contact:peer,text:"retained",days:1),.saved)
        try meet(a,node)
        XCTAssertEqual(try node.chats().first?.last.text,"retained")
        let name = try XCTUnwrap(node.db.rows("SELECT name FROM weekly ORDER BY last LIMIT 1").first?.string("name"))
        vault.values[name] = Data([0])
        XCTAssertThrowsError(try node.consider([Arrival(item:pseudo(1).0,time:time.ms)],time:time.ms))
        _ = try node.maintain()
        XCTAssertEqual(try node.db.count("SELECT count(*) n FROM weekly WHERE name=?", [name]),0)
        XCTAssertNotEqual(try node.weekly(hour),weekly)
        XCTAssertNoThrow(try node.consider([Arrival(item:pseudo(1).0,time:time.ms)],time:time.ms))
    }

    func testWeeklyLimitWaitsForConfirmedDeletion() throws {
        let vault = Vault(), n = try time.node(LocalIdentity(),vault:vault), hour = time.ms/hourMS
        let first = try n.weekly(hour)
        for i in 1..<64 { _ = try n.weekly(hour+Int64(i*700)) }
        XCTAssertEqual(try n.weekly(hour+335),first)
        XCTAssertThrowsError(try n.weekly(hour+336))
        time.ms += 528*hourMS
        _ = try n.maintain()
        XCTAssertEqual(vault.values.count,64)
        time.ms += hourMS
        _ = try n.maintain()
        XCTAssertEqual(vault.values.count,64)
        XCTAssertNotEqual(try n.weekly(time.ms/hourMS),first)
    }
}
