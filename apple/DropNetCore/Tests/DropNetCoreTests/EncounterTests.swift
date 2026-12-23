// SPDX-License-Identifier: GPL-3.0-or-later
import XCTest
@testable import DropNetCore

func pseudo(_ n: Int64) throws -> (Item,Item) {
    let token = sha256(Data("token".utf8)+be(n)).prefix(16)
    let expires: Int64 = n < 10000 ? 494072 : 494000+n/10000
    let commit = sha256(Data("DropNet/ack/4".utf8)+token).prefix(16)
    var data = Data([0xd4])+commit+be(expires)
    for i in 0..<15 { data += sha256(Data("body".utf8)+be(n)+be(Int64(i))) }
    let item = try Item(data)
    return try (item,item.receipt(token))
}

final class Memory: Relay {
    var items: [Data:Item] = [:]
    var space = 1000
    var remembered = Set<Data>()
    var inventory: [Entry] { items.values.map { Entry(id:$0.id,tag:$0.tag,expires:$0.expires) } }
    var reads = 0
    func item(_ id: Data) -> Item? { reads += 1; return remembered.contains(id) ? nil : items[id] }
    func choose(_ ids: [Data], _ count: Int) -> [Data] {
        Array(ids.sorted { $0.lexicographicallyPrecedes($1) }.prefix(count))
    }
    func admit(_ item: Item, via: String) -> UInt8 {
        if items[item.id] != nil { return 2 }
        if space == 0 { return 0 }
        space -= 1
        items[item.id] = item
        return 1
    }
    func learn(_ batch: [Item]) -> Bool {
        for item in batch { _ = learn(item) }
        return !batch.isEmpty
    }
    func learn(_ item: Item) -> Bool { items[item.id] = item; remembered.remove(item.id); return true }
    func taken(_ id: Data) {}
    func engine(_ initiator: Bool, room: Int = 64) -> Encounter {
        let engine = Encounter(self,inventory:inventory,initiator:initiator,hour:494000,room:room,
                               nonce:Data(repeating:initiator ? 1 : 2,count:8))
        engine.start(0)
        return engine
    }
}

final class EncounterTests: XCTestCase {
    func testReplay() throws {
        for invalid in [false,true] {
            for v in try cases(invalid ? "invalid_encounters" : "encounters",invalid ? 17 : 16) {
                func engine(_ side: String) throws -> Encounter {
                    let memory = Memory()
                    for kind in ["carries","receipts","remembers"] {
                        for n in v[side+"_"+kind].split(separator:" ") {
                            let (e,r) = try pseudo(Int64(n)!)
                            memory.items[e.id] = kind == "receipts" ? r : e
                            if kind == "remembers" { memory.remembered.insert(e.id) }
                        }
                    }
                    memory.space = Int(v[side+"_space"])!
                    let machine = Encounter(memory,inventory:memory.inventory,initiator:side=="initiator",
                                            hour:Int64(v[side+"_hour"])!,room:Int(v[side+"_room"])!,
                                            nonce:v.data(side+"_nonce"),limit:Int(v[side+"_listed"])!)
                    machine.start(0)
                    return machine
                }
                let i = try engine("initiator"), r = try engine("responder")
                for (side,x) in v.entries where side=="I" || side=="R" {
                    let frame = hex(x)
                    XCTAssertEqual((side=="I" ? i : r).poll(0),frame,v.name)
                    (side=="I" ? r : i).receive(frame,0)
                }
                if invalid {
                    let victim = v["to"]=="I" ? i : r
                    XCTAssertNil(victim.closed,v.name)
                    victim.receive(v.data("wrong"),0)
                    XCTAssertEqual(victim.closed,"error",v.name)
                    XCTAssertNil(victim.poll(0))
                } else {
                    XCTAssertEqual(i.closed,"done",v.name)
                    XCTAssertTrue(r.complete,v.name)
                    XCTAssertNil(i.poll(0))
                    XCTAssertNil(r.poll(0))
                }
            }
        }
    }

    func testTimeoutsAndOversizedList() throws {
        let a = Memory(), b = Memory()
        let silent = a.engine(true)
        silent.tick(7999)
        XCTAssertNil(silent.closed)
        silent.tick(8000)
        XCTAssertEqual(silent.closed,"silence")
        let idle = a.engine(false)
        idle.receive(try XCTUnwrap(b.engine(true).poll(0)),1)
        XCTAssertNotNil(idle.poll(10000))
        idle.tick(29999)
        XCTAssertNil(idle.closed)
        idle.tick(30000)
        XCTAssertEqual(idle.closed,"silence")
        let linger = a.engine(false)
        linger.receive(try XCTUnwrap(b.engine(true).poll(0)),0)
        linger.receive(Data([9]),0)
        linger.tick(4999)
        XCTAssertNil(linger.closed)
        linger.tick(5000)
        XCTAssertEqual(linger.closed,"done")
        let item = try pseudo(1).0
        b.items[item.id] = item
        func checker() throws -> Encounter {
            let i = a.engine(true), r = b.engine(false)
            r.receive(try XCTUnwrap(i.poll(0)),0)
            i.receive(try XCTUnwrap(r.poll(0)),0)
            r.receive(try XCTUnwrap(i.poll(0)),0)
            _ = r.poll(0)
            return r
        }
        let r = try checker()
        let timed = try checker()
        for start in stride(from:0,to:99960,by:255) {
            let frame = Frame.list(0,(start..<start+255).map { Int64($0) }).encode()
            r.receive(frame,0)
            if start < 2550 { timed.receive(frame,Int64(start/255)*9900) }
        }
        timed.tick(90000)
        XCTAssertEqual(timed.closed,"time over")
        XCTAssertNil(r.closed)
        r.receive(Frame.list(1,(99960...100000).map { Int64($0) }).encode(),0)
        XCTAssertEqual(r.closed,"error")
    }

    func testReceiptsAndConcurrentClose() throws {
        let a = Memory(), b = Memory()
        let receipt = try pseudo(1).1
        let r = a.engine(false)
        r.receive(try XCTUnwrap(b.engine(true).poll(0)),0)
        for _ in 0..<13 { r.receive(Frame.receipts(Array(repeating:receipt,count:19)).encode(),0) }
        r.receive(Frame.receipts(Array(repeating:receipt,count:9)).encode(),0)
        XCTAssertNil(r.closed)
        r.receive(Frame.receipts([receipt]).encode(),0)
        XCTAssertEqual(r.closed,"error")
        let source = Memory()
        for n in 1...300 { _ = try source.learn(pseudo(Int64(n)).1) }
        let e = try pseudo(400).0
        source.items[e.id] = e
        let i = source.engine(true), receiver = b.engine(false)
        receiver.receive(try XCTUnwrap(i.poll(0)),0)
        while let f = receiver.poll(0) { i.receive(f,0) }
        receiver.receive(try XCTUnwrap(i.poll(0)),0)
        i.receive(try XCTUnwrap(receiver.poll(0)),0)
        _ = try source.learn(pseudo(400).1)
        var count = 0
        while let frame = i.poll(0) {
            if case .receipts(let items) = try Frame.decode(frame) { count += items.count }
            XCTAssertNotEqual(frame.first,6)
        }
        XCTAssertEqual(count,256)
        XCTAssertLessThanOrEqual(source.reads,258)
        XCTAssertTrue(i.moved)
    }
}
