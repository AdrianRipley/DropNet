// SPDX-License-Identifier: GPL-3.0-or-later
import XCTest
@testable import DropNetCore

final class QueueTests: XCTestCase {
    let time = Time()

    func testReturningCodeStillNeedsVerificationAndOldSendsCanBeStopped() throws {
        let a = try time.node(LocalIdentity()), old = try time.node(LocalIdentity()), next = try time.node(LocalIdentity())
        let peer = try a.add(old), other = try a.add(time.node(LocalIdentity()),name:"other")
        XCTAssertEqual(try a.send(contact:peer,text:"first",days:1),.saved)
        try meet(a,time.node())
        XCTAssertEqual(try a.send(contact:peer,text:"second",days:1),.saved)
        XCTAssertEqual(try a.send(contact:other,text:"other",days:1),.saved)
        let before = try a.export().0
        XCTAssertEqual(try a.overview().waiting,2)
        XCTAssertEqual(try a.overview().travelling,1)
        XCTAssertEqual(try a.add(next),peer)
        let change = try XCTUnwrap(a.contacts().first { $0.id == peer })
        XCTAssertEqual(change.state,.keyChanged)
        for inPerson in [false,true] {
            let (result,contact) = try a.addContact(name:"peer",code:XCTUnwrap(old.me).code,inPerson:inPerson)
            XCTAssertEqual(result,.keyChanged)
            XCTAssertEqual(contact?.shownKey,old.me)
            XCTAssertEqual(contact?.state,.keyChanged)
            XCTAssertEqual(try a.send(contact:peer,text:"blocked",days:1),.notVerified)
        }
        XCTAssertEqual(try a.export().0,before)
        XCTAssertNil(try a.cancelOutstanding(for:change))
        let shown = try XCTUnwrap(a.contacts().first { $0.id == peer })
        try a.db.run("""
            CREATE TRIGGER fail BEFORE INSERT ON inventory WHEN (SELECT count(*) FROM inventory WHERE tag=164)=1
            BEGIN SELECT RAISE(ABORT,'full'); END
            """)
        XCTAssertThrowsError(try a.cancelOutstanding(for:shown))
        XCTAssertEqual(try a.export().0,before)
        try a.db.run("DROP TRIGGER fail")
        XCTAssertEqual(try a.cancelOutstanding(for:shown),2)
        XCTAssertEqual(try a.cancelOutstanding(for:shown),0)
        XCTAssertEqual(try a.overview().onWay,1)
        XCTAssertEqual(try a.db.count("SELECT count(*) n FROM inventory WHERE tag=164"),2)
        XCTAssertEqual(try a.messages(contact:peer,limit:10).map(\.state),[.cancelled,.cancelled])
        XCTAssertEqual(try a.messages(contact:other,limit:1).first?.state,.waiting)
        XCTAssertTrue(try a.verify(contact:peer,shown:shown.shownKey))
        XCTAssertEqual(try a.send(contact:peer,text:"new",days:1),.saved)
        XCTAssertNil(try a.cancelOutstanding(for:shown))
    }

    func testReceiptAfterReplacementAndLegacyHistory() throws {
        let owner = try LocalIdentity(), vault = Vault(), old = try time.node(LocalIdentity()), next = try time.node(LocalIdentity())
        let file = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at:file) }
        let peer: Int64
        do {
            let a = try time.node(owner,path:file.path,vault:vault)
            peer = try a.add(old)
            _ = try old.add(a)
            XCTAssertEqual(try a.send(contact:peer,text:"legacy",days:3),.saved)
            try a.db.run("ALTER TABLE message DROP COLUMN earlier")
            try a.db.run("PRAGMA user_version=2")
        }
        do {
            let a = try time.node(owner,path:file.path,vault:vault)
            XCTAssertEqual(try a.chats().first?.last.code,.unknown)
            XCTAssertEqual(try a.send(contact:peer,text:"earlier",days:3),.saved)
            _ = try old.importFile(a.export().0)
            XCTAssertEqual(try a.overview().waiting,2)
            XCTAssertEqual(try a.overview().travelling,0)
            XCTAssertEqual(try a.add(next,false),peer)
            XCTAssertTrue(try a.verify(contact:peer,shown:XCTUnwrap(next.me)))
        }
        time.ms += 2*hourMS
        _ = try old.maintain()
        let a = try time.node(owner,path:file.path,vault:vault)
        _ = try a.importFile(old.export().0)
        XCTAssertEqual(try a.chats().first?.last.code,.earlier)
        XCTAssertEqual(try a.send(contact:peer,text:"new",days:3),.saved)
        let messages = try a.messages(contact:peer,limit:10)
        XCTAssertEqual(messages.map(\.text),["legacy","earlier","new"])
        XCTAssertEqual(messages.map(\.code),[.unknown,.earlier,.current])
        XCTAssertEqual(messages.map(\.state),[.delivered,.delivered,.waiting])
    }

    func testSeparateMessagesAndReceipts() throws {
        let a = try time.node(LocalIdentity()), b = try time.node(LocalIdentity()), c = try time.node(LocalIdentity())
        let first = try a.add(b), second = try a.add(c,name:"second")
        _ = try b.add(a)
        _ = try c.add(a)
        var offers = 0
        a.onChange = { if $0 == .offer { offers += 1 } }
        XCTAssertEqual(try a.send(to:a.contacts(),text:" one ",days:3),.saved)
        XCTAssertEqual(offers,1)
        XCTAssertEqual(try a.db.count("SELECT count(DISTINCT secret) n FROM message"),2)
        let (file,count) = try a.export()
        XCTAssertEqual(count,2)
        _ = try b.importFile(file)
        _ = try c.importFile(file)
        for receiver in [b,c] {
            XCTAssertEqual(try receiver.chats().map(\.last.text),["one"])
            XCTAssertEqual(try receiver.db.count("SELECT count(*) n FROM due"),1)
        }
        time.ms += 2*hourMS
        _ = try b.maintain()
        _ = try a.importFile(b.export().0)
        XCTAssertEqual(try a.messages(contact:first,limit:1).first?.state,.delivered)
        XCTAssertEqual(try a.messages(contact:second,limit:1).first?.state,.waiting)
    }

    func testBatchValidationAndRollback() throws {
        let a = try time.node(LocalIdentity())
        for i in 1...11 { _ = try a.add(time.node(LocalIdentity()),name:"peer\(i)") }
        let all = try a.contacts(), pair = Array(all.prefix(2))
        for bad in [[],all,[all[0],all[0]]] {
            XCTAssertEqual(try a.send(to:bad,text:"bad",days:1),.notVerified)
        }
        let new = try time.node(LocalIdentity())
        _ = try a.add(new,name:all[1].name)
        XCTAssertEqual(try a.send(to:pair,text:"blocked",days:1),.notVerified)
        XCTAssertTrue(try a.verify(contact:all[1].id,shown:XCTUnwrap(new.me)))
        XCTAssertEqual(try a.send(to:pair,text:"stale",days:1),.notVerified)
        let ten = Array(try a.contacts().prefix(10))
        a.capacity = 9
        XCTAssertEqual(try a.send(to:ten,text:"full",days:1),.full)
        XCTAssertTrue(try a.chats().isEmpty)
        XCTAssertEqual(try a.export().1,0)
        a.capacity = 200
        try a.db.run("CREATE TRIGGER fail BEFORE INSERT ON message WHEN NEW.contact=\(ten[1].id) BEGIN SELECT RAISE(ABORT,'full'); END")
        XCTAssertThrowsError(try a.send(to:ten,text:"fail",days:1))
        XCTAssertTrue(try a.chats().isEmpty)
        XCTAssertEqual(try a.export().1,0)
        try a.db.run("DROP TRIGGER fail")
        XCTAssertEqual(try a.send(to:ten,text:"ten",days:1),.saved)
        XCTAssertEqual(try a.overview().waiting,10)
        try a.db.run("""
            WITH RECURSIVE seq(x) AS (VALUES(1) UNION ALL SELECT x+1 FROM seq WHERE x<189)
            INSERT INTO message(contact,eid,text,created,received,expires,state)
            SELECT 1,randomblob(16),'sample',0,0,?, 'travelling' FROM seq
            """,[time.ms+hourMS])
        XCTAssertEqual(try a.send(to:Array(ten.prefix(2)),text:"one too many",days:1),.full)
        XCTAssertEqual(try a.overview().onWay,199)
        XCTAssertEqual(try a.send(to:[ten[0]],text:"last",days:1),.saved)
        XCTAssertEqual(try a.overview().onWay,200)
    }
}
