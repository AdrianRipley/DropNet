// SPDX-License-Identifier: GPL-3.0-or-later
import XCTest
@testable import DropNetCore

final class Vault: KeyVault {
    var values: [String:Data] = [:]
    func save(name: String, secret: Data) { values[name] = secret }
    func load(name: String) -> Data? { values[name] }
    func delete(name: String) { values[name] = nil }
}

final class Time {
    var ms: Int64 = 494000*hourMS
    var mono: Int64 = 0
    func node(_ identity: LocalIdentity? = nil, path: String = ":memory:", vault: Vault = Vault()) throws -> Core {
        let n = try Core(path,identity,vault,{ self.ms },{ self.mono })
        _ = try n.maintain()
        n.random = { $0 == 8 ? Data(repeating:1,count:8) : randomBytes($0) }
        n.shuffle = { $0 }
        return n
    }
}

@discardableResult
func meet(_ a: Core, _ b: Core, via: String = "peer", beforeReply: (Data) -> Void = { _ in }) throws -> [Data] {
    let i = try XCTUnwrap(a.open(initiator:true,neighbour:via,link:.network))
    let r = try XCTUnwrap(b.open(initiator:false,neighbour:via,link:.network))
    i.start()
    r.start()
    var log: [Data] = []
    for _ in 0..<2000 {
        if let frame = i.poll() {
            log.append(frame)
            r.received((Data([0])+frame).dropFirst())
        } else if let frame = r.poll() {
            log.append(frame)
            beforeReply(frame)
            i.received(frame)
        } else { break }
    }
    XCTAssertEqual(i.closed,"done")
    XCTAssertNil(r.closed)
    XCTAssertEqual(i.end(),r.end())
    return log
}

extension Core {
    func add(_ other: Core, _ verified: Bool = true, name: String = "peer") throws -> Int64 {
        let added = try addContact(name:name,code:XCTUnwrap(other.me).code,inPerson:verified)
        return try XCTUnwrap(added.1).id
    }
}

final class NodeTests: XCTestCase {
    let time = Time()

    func testSendRetriesAnAllZeroSecret() throws {
        let a = try time.node(LocalIdentity()), peer = try a.add(time.node(LocalIdentity()))
        var calls = 0
        a.random = { size in
            calls += 1
            XCTAssertEqual(size,16)
            return Data(repeating:calls == 1 ? 0 : 7,count:size)
        }
        XCTAssertEqual(try a.send(contact:peer,text:"test",days:1),.saved)
        XCTAssertEqual(calls,2)
        XCTAssertEqual(try a.db.rows("SELECT secret FROM message").first?.bytes("secret"),Data(repeating:7,count:16))
    }

    func testSameMillisecondPreservesOrderAndTextOnBothSides() throws {
        let a = try time.node(LocalIdentity()), b = try time.node(LocalIdentity())
        let peer = try a.add(b), sender = try b.add(a)
        time.ms += hourMS-1
        for text in ["\u{1c}one\u{1f}", "\u{200b}two\u{200b}", "three"] {
            XCTAssertEqual(try a.send(contact:peer,text:text,days:1),.saved)
        }
        let own = try a.messages(contact:peer,limit:3)
        XCTAssertEqual(own.map(\.text),["one","\u{200b}two\u{200b}","three"])
        XCTAssertEqual(own.map(\.created),[time.ms,time.ms+1,time.ms+2])
        XCTAssertEqual(own.map(\.received),own.map(\.created))
        _ = try b.importFile(a.export().0)
        let got = try b.messages(contact:sender,limit:3).sorted { $0.created < $1.created }
        XCTAssertEqual(got.map(\.created),own.map(\.created))
        XCTAssertEqual(got.map(\.text),own.map(\.text))
        time.ms -= 48*hourMS
        XCTAssertEqual(try a.send(contact:peer,text:"after correction",days:1),.saved)
        let rows = try a.db.rows("SELECT created FROM message ORDER BY id DESC LIMIT 1")
        XCTAssertEqual(try rows.first?.int("created"),time.ms)
    }

    func testLifetimeAddsMillisecondJitterBeforeRounding() throws {
        let a = try time.node(LocalIdentity()), peer = try a.add(time.node(LocalIdentity()))
        time.ms += 1
        for days in [1,3,7] {
            let span = (days == 1 ? 6 : 12)*hourMS
            for offset in [-span, -1, 0, span] {
                a.expiryOffset = { range in
                    XCTAssertEqual(range,-span...span)
                    return offset
                }
                XCTAssertEqual(try a.send(contact:peer,text:"\u{2003}test\u{00a0}",days:days),.saved)
                let rounded = (time.ms + offset + hourMS-1)/hourMS
                let message = try XCTUnwrap(a.messages(contact:peer,limit:1).first)
                XCTAssertEqual(message.expires,(rounded+Int64(days*24))*hourMS)
                XCTAssertEqual(message.text,"test")
            }
        }
    }

    func testPrivateOpeningRestartAndReceipt() throws {
        let file = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at:file) }
        let identity = try LocalIdentity(), vault = Vault()
        let a = try time.node(LocalIdentity()), carrier = try time.node(LocalIdentity())
        var b = try time.node(identity,path:file.path,vault:vault)
        let id = try a.add(b), sender = try b.add(a)
        XCTAssertEqual(try a.send(contact:id,text:"  ciao ",days:3),.saved)
        var events = 0
        b.onChange = { if $0 == .arrived { events += 1 } }
        let log = try meet(a,b)
        XCTAssertEqual(log,try meet(a,carrier))
        XCTAssertEqual(try meet(b,time.node()),try meet(carrier,time.node()))
        XCTAssertEqual(try b.overview().carried,1)
        XCTAssertEqual(try b.chats().first?.last.text,"ciao")
        XCTAssertEqual(try b.overview().unread,1)
        try b.markRead(contact:sender)
        XCTAssertEqual(try b.overview().unread,0)
        XCTAssertEqual(try a.messages(contact:id,limit:10).first?.state,.travelling)
        XCTAssertEqual(events,1)
        let due = try b.db.count("SELECT release n FROM due")
        XCTAssertTrue((600000...3600000).contains(due-time.ms))
        b = try time.node(identity,path:file.path,vault:vault)
        XCTAssertEqual(try b.db.count("SELECT release n FROM due"),due)
        time.ms = due-1
        _ = try b.maintain()
        XCTAssertEqual(try b.overview().carried,1)
        time.ms += 1
        _ = try b.maintain()
        try meet(b,a)
        XCTAssertEqual(try a.messages(contact:id,limit:1).first?.state,.delivered)
        XCTAssertEqual(try b.overview().carried,0)
        XCTAssertEqual(try b.messages(contact:sender,limit:1).first?.text,"ciao")
        XCTAssertEqual(try b.counters()["receipts_released"],1)
    }

    func testPendingChangedAndCancellation() throws {
        let a = try time.node(LocalIdentity()), b = try time.node(LocalIdentity()), c = try time.node(LocalIdentity())
        let id = try a.add(b), sender = try b.add(a,false)
        XCTAssertEqual(try a.send(contact:id,text:"first",days:1),.saved)
        try meet(a,b)
        XCTAssertEqual(try b.overview().heldBack,1)
        XCTAssertTrue(try b.chats().isEmpty)
        XCTAssertTrue(try b.verify(contact:sender,shown:XCTUnwrap(a.me)))
        XCTAssertEqual(try b.chats().first?.last.text,"first")
        XCTAssertEqual(try b.add(c),sender)
        XCTAssertEqual(try b.contacts().first?.state,.keyChanged)
        XCTAssertEqual(try b.send(contact:sender,text:"blocked",days:1),.notVerified)
        XCTAssertFalse(try b.verify(contact:sender,shown:XCTUnwrap(a.me)))
        let target = try c.add(b)
        XCTAssertEqual(try c.send(contact:target,text:"new",days:1),.saved)
        try meet(c,b)
        XCTAssertEqual(try b.overview().heldBack,1)
        XCTAssertTrue(try b.verify(contact:sender,shown:XCTUnwrap(c.me)))
        XCTAssertEqual(try b.db.count("SELECT count(*) n FROM due"),1,"only the new sender")
        XCTAssertEqual(try b.messages(contact:sender,limit:10).count,2)
        let message = try XCTUnwrap(c.messages(contact:target,limit:1).first)
        XCTAssertFalse(try c.delete(message:message.id))
        XCTAssertTrue(try c.cancel(message:message.id))
        XCTAssertFalse(try c.cancel(message:message.id))
        try meet(c,b)
        XCTAssertEqual(try c.messages(contact:target,limit:1).first?.state,.cancelled)
        XCTAssertTrue(try c.delete(message:message.id))
        try a.removeContact(id)
        XCTAssertTrue(try a.chats().isEmpty)
        XCTAssertEqual(try a.overview().travelling,0)
        XCTAssertEqual(try a.export().0.count,8+55)
    }

    func testExpiryClockAndDeletion() throws {
        let vault = Vault(), a = try time.node(LocalIdentity(),vault:vault), b = try time.node(LocalIdentity())
        let key = try XCTUnwrap(vault.values.keys.first)
        let id = try a.add(b)
        _ = try b.add(a)
        XCTAssertEqual(try a.send(contact:id,text:"no receipt",days:1),.saved)
        try meet(a,b)
        b.receipts = false
        let now = time.ms
        time.ms -= 24*hourMS
        XCTAssertEqual(a.now(),now)
        time.ms -= 1
        XCTAssertEqual(a.now(),time.ms)
        time.ms = now+hourMS
        _ = try b.maintain()
        XCTAssertEqual(try b.overview().carried,1)
        time.ms = now+48*hourMS
        var expired = false
        a.onChange = { if $0 == .other { expired = true } }
        _ = try a.maintain()
        XCTAssertTrue(expired)
        XCTAssertEqual(try a.messages(contact:id,limit:1).first?.state,.expired)
        time.ms = now+528*hourMS
        _ = try a.maintain()
        XCTAssertNotNil(vault.values[key])
        time.ms = now+50*hourMS
        _ = try a.maintain()
        time.ms = now+530*hourMS
        _ = try a.maintain()
        XCTAssertNotNil(vault.values[key])
        time.ms += hourMS
        _ = try a.maintain()
        XCTAssertNil(vault.values[key])
    }

    func testTransactionsAndRetry() throws {
        let a = try time.node(LocalIdentity()), b = try time.node(LocalIdentity())
        let id = try a.add(b)
        _ = try b.add(a)
        func fail(_ core: Core, _ table: String) throws {
            try core.db.run("CREATE TRIGGER broken BEFORE INSERT ON \(table) BEGIN SELECT RAISE(ABORT,'test'); END")
        }
        try fail(a,"message")
        XCTAssertThrowsError(try a.send(contact:id,text:"write",days:1))
        XCTAssertEqual(try a.export().1,0)
        try a.db.run("DROP TRIGGER broken")
        XCTAssertEqual(try a.send(contact:id,text:"write",days:1),.saved)
        let carrier = try time.node()
        try fail(carrier,"inventory")
        let log = try meet(a,carrier)
        XCTAssertEqual(log.first { $0.first == 7 }?.last,0)
        XCTAssertEqual(try carrier.export().1,0)
        try carrier.db.run("DROP TRIGGER broken")
        XCTAssertEqual(try meet(a,carrier).first { $0.first == 7 }?.last,1)
        try fail(b,"due")
        try meet(a,b)
        XCTAssertTrue(try b.chats().isEmpty)
        XCTAssertEqual(try b.db.count("SELECT count(*) n FROM delivered"),0)
        try b.db.run("DROP TRIGGER broken")
        _ = try b.maintain()
        XCTAssertEqual(try b.chats().count,1)
        try fail(a,"inventory")
        let own = try XCTUnwrap(a.messages(contact:id,limit:1).first)
        XCTAssertThrowsError(try a.cancel(message:own.id))
        XCTAssertEqual(try a.overview().travelling,1)
        XCTAssertEqual(try a.export().1,1)
    }

    func testFullAndRefusedDelivery() throws {
        let a = try time.node(LocalIdentity()), b = try time.node(LocalIdentity())
        let id = try a.add(b), sender = try b.add(a)
        b.capacity = 1
        XCTAssertEqual(try b.send(contact:sender,text:"mine",days:3),.saved)
        XCTAssertEqual(try b.send(contact:sender,text:"extra",days:3),.full)
        XCTAssertEqual(try a.send(contact:id,text:"for b",days:1),.saved)
        let file = try a.export().0
        let log = try meet(a,b)
        XCTAssertTrue(log.contains { $0.first == 7 && $0.last == 0 })
        XCTAssertEqual(try b.overview().carried,0)
        let received = try XCTUnwrap(b.messages(contact:sender,limit:10).first { $0.text=="for b" })
        XCTAssertTrue(try b.delete(message:received.id))
        b.capacity = 2
        XCTAssertEqual(try b.importFile(file).stored,1)
        XCTAssertEqual(try b.messages(contact:sender,limit:10).count,1)
        XCTAssertEqual(try b.counters()["messages_opened"],1)
        let own = try XCTUnwrap(b.db.rows("SELECT id FROM inventory WHERE own=1").first?.bytes("id"))
        let foreign = try XCTUnwrap(b.db.rows("SELECT id FROM inventory WHERE own=0").first?.bytes("id"))
        b.shuffle = { $0.reversed() }
        XCTAssertEqual(try b.choose([own,foreign],1),[foreign])
        XCTAssertEqual(try b.choose([foreign,own],1),[own])
    }

    func testBadDatabasePreserved() throws {
        let path = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at:path) }
        try Database(path.path).run("PRAGMA user_version=9")
        let before = try Data(contentsOf:path)
        XCTAssertThrowsError(try time.node(path:path.path))
        XCTAssertEqual(try Data(contentsOf:path),before)
        try Data([1,2,3]).write(to:path)
        XCTAssertThrowsError(try time.node(path:path.path))
        XCTAssertEqual(try Data(contentsOf:path),Data([1,2,3]))
    }
}
