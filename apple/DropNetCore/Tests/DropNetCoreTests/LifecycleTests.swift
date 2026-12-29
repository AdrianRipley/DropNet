// SPDX-License-Identifier: GPL-3.0-or-later
import XCTest
@testable import DropNetCore

final class LifecycleTests: XCTestCase {
    let time = Time()

    func testWeeklyKeyAndFallback() throws {
        let vault = Vault(), owner = try LocalIdentity()
        let a = try time.node(owner,vault:vault), b = try time.node(LocalIdentity())
        let peer = try a.add(b), id = try b.add(a)
        XCTAssertEqual(try a.send(contact:peer,text:"introduce key",days:7),.saved)
        try meet(a,b)
        let first = try XCTUnwrap(vault.values.values.first)
        XCTAssertEqual(try b.send(contact:id,text:"weekly",days:7),.saved)
        let row = try XCTUnwrap(b.db.rows("SELECT raw FROM inventory WHERE own=1").first)
        let envelope = try Item(row.bytes("raw"))
        XCTAssertThrowsError(try envelope.open(owner,extra:[]) { _ in b.me })
        XCTAssertEqual(try envelope.open(owner,extra:[first]) { _ in b.me }.text,"weekly")
        let current = try a.weekly(time.ms/hourMS)
        XCTAssertEqual(try a.weekly(time.ms/hourMS+167),current)
        time.ms += 168*hourMS
        _ = try a.maintain()
        let next = try a.weekly(time.ms/hourMS)
        XCTAssertNotEqual(next,current)
        XCTAssertTrue(laterKey(current,next))
        XCTAssertFalse(laterKey(next,current))
        let low = Data(repeating:1,count:32)+be(500000), high = Data(repeating:2,count:32)+be(500000)
        XCTAssertTrue(laterKey(low,high))
        XCTAssertFalse(laterKey(high,low))
        time.ms += 168*hourMS
        _ = try b.maintain()
        XCTAssertEqual(try b.send(contact:id,text:"fallback",days:1),.saved)
        let raw = try XCTUnwrap(b.db.rows("SELECT raw FROM inventory WHERE own=1").first)
        XCTAssertEqual(try Item(raw.bytes("raw")).open(owner,extra:[]) { _ in b.me }.text,"fallback")
    }

    func testTextAndContactRules() throws {
        let a = try time.node(LocalIdentity()), b = try time.node(LocalIdentity()), carrier = try time.node()
        let id = try a.add(b)
        let code = try XCTUnwrap(b.me?.code)
        XCTAssertEqual(try a.addContact(name:"other",code:code,inPerson:true).0,.duplicateKey)
        XCTAssertEqual(try a.addContact(name:"  ",code:code,inPerson:true).0,.invalidName)
        for name in ["\u{200D}", "a\u{0}b", "a\nb"] {
            XCTAssertEqual(try a.addContact(name:name,code:code,inPerson:true).0,.invalidName)
        }
        XCTAssertEqual(try a.addContact(name:"other",code:"?",inPerson:true).0,.invalidCode)
        XCTAssertEqual(try a.addContact(name:"self",code:XCTUnwrap(a.me?.code),inPerson:true).0,.isSelf)
        XCTAssertEqual(try a.rename(contact:id,name:"new"),.replaced)
        XCTAssertEqual(try carrier.send(contact:id,text:"x",days:1),.noIdentity)
        XCTAssertEqual(try a.send(contact:id,text:" \n ",days:1),.empty)
        XCTAssertEqual(try a.send(contact:id,text:String(repeating:"è",count:401),days:1),.tooLong)
        XCTAssertEqual(try a.send(contact:id,text:String(repeating:"è",count:400),days:1),.saved)
        XCTAssertThrowsError(try a.send(contact:id,text:"x",days:2))
        XCTAssertEqual(try a.overview().bytes,1013)
        for _ in 1..<200 { XCTAssertEqual(try a.send(contact:id,text:"x",days:1),.saved) }
        XCTAssertEqual(try a.send(contact:id,text:"x",days:1),.full)
        XCTAssertEqual(try a.overview().onWay,200)
        XCTAssertEqual(try a.overview().waiting,200)
        XCTAssertEqual(try a.overview().travelling,0)
    }

    func testDeliveryMemoryAndDelayedPublication() throws {
        let a = try time.node(LocalIdentity()), b = try time.node(LocalIdentity())
        let id = try a.add(b)
        _ = try b.add(a)
        b.deliveredCapacity = 0
        XCTAssertEqual(try a.send(contact:id,text:"wait",days:1),.saved)
        try meet(a,b)
        XCTAssertTrue(try b.chats().isEmpty)
        b.deliveredCapacity = 1
        _ = try b.maintain()
        XCTAssertEqual(try b.chats().first?.last.text,"wait")
        XCTAssertTrue(try a.cancel(message:XCTUnwrap(a.chats().first?.last.id)))
        try meet(a,b)
        time.ms += hourMS
        _ = try b.maintain()
        XCTAssertEqual(try b.counters()["receipts_released"],0)
        XCTAssertEqual(try b.db.count("SELECT count(*) n FROM due"),0)
        XCTAssertEqual(try b.chats().first?.last.text,"wait")
    }

    func testSlidingWindowAcrossLinks() throws {
        let b = try time.node()
        for round in 0..<8 {
            let a = try time.node()
            let items = try (1...64).map { try pseudo(Int64(round*64+$0)).0 }
            XCTAssertEqual(try a.importFile(writeFile(items)).stored,64)
            let frames = try meet(a,b)
            if round >= 4 {
                // The two nodes also exchange the older envelopes in the opposite direction.
                let offered = Set(items.map { $0.id })
                let sent = try frames.filter { $0.first == 6 }.map { try Item($0.dropFirst()).id }
                    .filter { offered.contains($0) }
                let answers = frames.filter { $0.first == 7 && offered.contains($0[1..<17]) }
                XCTAssertEqual(sent.count,0)
                XCTAssertEqual(Set(answers.map { Data($0[1..<17]) }),Set(sent))
                XCTAssertTrue(answers.isEmpty)
            }
        }
        XCTAssertEqual(try b.overview().carried,256)
        let a = try time.node()
        _ = try a.importFile(writeFile((600..<616).map { try pseudo(Int64($0)).0 }))
        try meet(a,b,via:"other")
        XCTAssertEqual(try b.overview().carried,264)
        time.ms += hourMS
        try meet(a,b)
        XCTAssertEqual(try b.overview().carried,264)
        time.mono += 600000
        try meet(a,b)
        XCTAssertEqual(try b.overview().carried,272)
    }
}
