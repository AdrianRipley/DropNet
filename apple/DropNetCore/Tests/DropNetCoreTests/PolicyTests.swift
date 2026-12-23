// SPDX-License-Identifier: GPL-3.0-or-later
import XCTest
@testable import DropNetCore

private struct Reproducible: RandomNumberGenerator {
    var seed: UInt64 = 41
    mutating func next() -> UInt64 {
        seed = seed &* 6364136223846793005 &+ 1442695040888963407
        return seed
    }
}

final class PolicyTests: XCTestCase {
    func testEviction() throws {
        let largest = eviction(mine:0,largest:2,now:0)
        XCTAssertEqual(largest.minimum,2)
        XCTAssertEqual(largest.latest,Int64.max)
        let tied = eviction(mine:1,largest:2,now:2*hourMS)
        XCTAssertEqual(tied.minimum,1)
        XCTAssertEqual(tied.latest,0)
        let t = Time(), n = try t.node()
        n.capacity = 2
        n.receiptCapacity = 1
        let a = try pseudo(1), b = try pseudo(2), c = try pseudo(3)
        XCTAssertEqual(try n.importFile(writeFile([a.0,b.0])).stored,2)
        XCTAssertEqual(try n.importFile(writeFile([c.0])).stored,1)
        XCTAssertNil(try n.lookup(a.0.id))
        XCTAssertEqual(try n.importFile(writeFile([a.0])).known,1)
        XCTAssertEqual(try n.importFile(writeFile([c.1])).stored,1)
        XCTAssertEqual(try n.importFile(writeFile([pseudo(4).1])).refused,1)
        XCTAssertEqual(try n.importFile(writeFile([b.1])).stored,1)
        XCTAssertEqual(try n.importFile(writeFile([c.0])).known,1)
        XCTAssertEqual(try n.counters()["envelopes_evicted"],1)
    }

    func testLimitsAndReservations() throws {
        var budget = Budget()
        for i in 0..<256 {
            XCTAssertTrue(budget.canStore(Int64(i),via:"a"))
            budget.stored(Int64(i),via:"a")
        }
        XCTAssertFalse(budget.canStore(256,via:"a"))
        for j in 0..<32 {
            for _ in 0..<8 {
                XCTAssertTrue(budget.canStore(300,via:String(j)))
                budget.stored(300,via:String(j))
            }
            XCTAssertFalse(budget.canStore(301,via:String(j)))
        }
        XCTAssertFalse(budget.canStore(599999,via:"new"))
        XCTAssertTrue(budget.canStore(600000,via:"new"))
        for i in 0..<7 {
            XCTAssertEqual(budget.reserve(0,via:String(i),initiator:true),64)
            for _ in 0..<64 { budget.consume(0,via:String(i),attempt:true) }
            budget.end(unused:0,via:String(i),initiator:true)
        }
        XCTAssertEqual(budget.reserve(0,via:"b",initiator:true),64)
        XCTAssertEqual(budget.reserve(0,via:"b",initiator:true),0)
        XCTAssertEqual(budget.reserve(0,via:"b",initiator:true),0)
        XCTAssertNil(budget.reserve(0,via:"b",initiator:true))
        for _ in 0..<55 { budget.consume(0,via:"b",attempt:true) }
        budget.end(unused:9,via:"b",initiator:true)
        XCTAssertEqual(budget.reserve(599999,via:"b",initiator:true),8)
        budget.end(unused:8,via:"b",initiator:true)
        XCTAssertEqual(budget.reserve(600000,via:"b",initiator:true),64)
        let t = Time(), n = try t.node()
        var links: [Session] = []
        for _ in 0..<3 { links.append(try XCTUnwrap(n.open(initiator:true,neighbour:"a",link:.network))) }
        XCTAssertNil(try n.open(initiator:true,neighbour:"b",link:.network))
        XCTAssertEqual(links[0].end(),.failed)
        XCTAssertEqual(links[0].end(),.failed)
        XCTAssertNotNil(try n.open(initiator:true,neighbour:"b",link:.network))
    }

    func testTimeBoundsAndClockWarning() throws {
        let t = Time(), n = try t.node()
        let early = try pseudo(1), late = try pseudo(1930000)
        t.ms += 72*hourMS
        XCTAssertEqual(try n.importFile(writeFile([early.0,early.1])).refused,2)
        t.ms -= 72*hourMS
        XCTAssertEqual(try n.importFile(writeFile([late.0,late.1])).refused,2)
        let other = Time()
        other.ms += 2*hourMS
        let peer = try other.node()
        try meet(n,peer,via:"one")
        try meet(n,peer,via:"one")
        XCTAssertFalse(try n.overview().clockSuspect)
        try meet(n,peer,via:"two")
        XCTAssertTrue(try n.overview().clockSuspect)
        try meet(n,t.node(),via:"three")
        try meet(n,t.node(),via:"four")
        XCTAssertFalse(try n.overview().clockSuspect)
        XCTAssertEqual(try n.overview().encounters,5)
    }

    func testHostileFrames() throws {
        var rng = Reproducible()
        let t = Time(), core = try t.node(LocalIdentity())
        let e = try pseudo(4).0
        let hello = try XCTUnwrap(Memory().engine(true).poll(0))
        for n in 0..<500 {
            let session = try XCTUnwrap(core.open(initiator:false,neighbour:"x",link:.network))
            session.start()
            var raw = Data()
            if n%2 == 0 {
                for _ in 0..<Int.random(in:0...1050,using:&rng) { raw.append(rng.next() as UInt8) }
            } else {
                if n%3 == 0 { session.received(hello); raw = Frame.envelope(e).encode() }
                else { raw = hello }
                let index = Int.random(in:0..<raw.count,using:&rng)
                raw[index] ^= 1 << Int.random(in:0...7,using:&rng)
            }
            session.received(raw)
            session.tick()
            while session.poll() != nil {}
            _ = session.end()
            if n%10 == 0 { _ = try core.importFile(magic+raw) }
        }
        XCTAssertEqual(try core.db.rows("PRAGMA integrity_check").first?.string("integrity_check"),"ok")
        XCTAssertTrue(try core.chats().isEmpty)
        for row in try core.db.rows("SELECT id,raw FROM inventory WHERE raw IS NOT NULL") {
            XCTAssertEqual(try Item(row.bytes("raw")).id,try row.bytes("id"))
        }
        XCTAssertEqual(core.budget.links,0)
    }

    func testMeasurements() throws {
        let t = Time(), a = try t.node(), b = try t.node()
        let items = try (1...2048).map { try pseudo(Int64($0)).0 }
        let file = writeFile(items)
        XCTAssertEqual(try a.importFile(file).stored,2048)
        XCTAssertEqual(try b.importFile(file).stored,2048)
        func milliseconds(_ block: () throws -> Void) rethrows -> Double {
            let start = DispatchTime.now().uptimeNanoseconds
            try block()
            return Double(DispatchTime.now().uptimeNanoseconds-start)/1000000
        }
        let identity = try LocalIdentity()
        let single = try milliseconds {
            for e in items.prefix(100) {
                XCTAssertThrowsError(try e.open(identity,extra:[]) { _ in nil })
            }
        } / 100
        let equal = try milliseconds { try meet(a,b) }
        let c = try t.node(), d = try t.node(identity)
        XCTAssertEqual(try c.importFile(writeFile(Array(items.prefix(64)))).stored,64)
        let fresh = try milliseconds { try meet(c,d) }
        XCTAssertEqual(try d.overview().carried,64)
        print("Milliseconds per foreign HPKE open (1 key) \(single), equal 2048 \(equal), new 64 \(fresh)")
    }
}
