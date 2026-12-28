// SPDX-License-Identifier: GPL-3.0-or-later
import XCTest
@testable import DropNetCore

final class LimitTests: XCTestCase {
    let time = Time()

    func testOffersShuffleAllAvailableItemsBeforeApplyingRoom() throws {
        let n = try time.node(LocalIdentity()), peer = try n.add(time.node(LocalIdentity()))
        XCTAssertEqual(try n.send(contact:peer,text:"mine",days:1),.saved)
        let own = try XCTUnwrap(n.db.rows("SELECT id FROM inventory WHERE own=1").first?.bytes("id"))
        let relay = try pseudo(1).0
        XCTAssertEqual(try n.importFile(writeFile([relay])).stored,1)
        n.shuffle = { ids in
            XCTAssertEqual(ids,[own,relay.id])
            return ids.reversed()
        }
        XCTAssertEqual(try n.choose([own,relay.id],1),[relay.id])
        XCTAssertEqual(try n.choose([own,relay.id],2),[relay.id,own])
    }

    func testWithdrawalsDoNotCountAsRefusals() throws {
        let source = Memory(), target = Memory()
        for index in 1...8 { _ = try source.learn(pseudo(Int64(index)).0) }
        let sender = source.engine(true), receiver = target.engine(false)
        receiver.receive(try XCTUnwrap(sender.poll(0)),0)
        while let f = receiver.poll(0) { sender.receive(f,0) }
        receiver.receive(try XCTUnwrap(sender.poll(0)),0)
        sender.receive(try XCTUnwrap(receiver.poll(0)),0)
        // Memory chooses in byte order. Withdraw the whole queued window before the first DATA.
        let ids = source.items.keys.sorted { $0.lexicographicallyPrecedes($1) }
        for id in ids.prefix(4) { source.items[id] = nil }
        var sent: [Data] = []
        while let frame = sender.poll(0) {
            if case .envelope(let item) = try Frame.decode(frame) { sent.append(item.id) }
        }
        XCTAssertEqual(sent,Array(ids.suffix(4)))
    }

    func testListClockCutAndMultiFrameMissing() throws {
        func listing(_ count: Int, limit: Int = 10240) throws -> Encounter {
            let entries = (0..<count).map { Entry(id:Data(repeating:0,count:12)+be(Int64($0)),tag:212,expires:494001) }
            let engine = Encounter(Memory(),inventory:entries,initiator:true,hour:494000,room:64,
                                   nonce:Data(repeating:1,count:8),limit:limit)
            engine.start(0)
            _ = engine.poll(0)
            engine.receive(Frame.hello(Hello(nonce:Data(repeating:2,count:8),hour:494000,size:20,room:64,
                                             digest:Data(repeating:0,count:8))).encode(),1)
            guard case .sketch(let values) = try Frame.decode(XCTUnwrap(engine.poll(0))) else {
                throw Rejection.MALFORMED
            }
            engine.receive(Frame.diff(bitmap(Array(repeating:true,count:values.count))).encode(),15000)
            return engine
        }
        let slow = try listing(800)
        XCTAssertEqual(slow.poll(29999)?[1],0)
        XCTAssertEqual(slow.poll(30000)?[1],2)
        XCTAssertNil(slow.poll(30001))
        let first = try listing(300)
        XCTAssertEqual(first.poll(30001)?.count,1022)
        XCTAssertNil(first.poll(30002))
        let exact = try listing(255)
        XCTAssertEqual(exact.poll(30000)?[1],1)
        let early = try listing(300)
        early.receive(Frame.missing(1,Data()).encode(),15001)
        XCTAssertEqual(early.closed,"error")
        let full = try listing(1022*8)
        while full.poll(15001) != nil {}
        full.receive(Frame.missing(0,Data(count:1022)).encode(),15002)
        XCTAssertEqual(full.closed,"error", "There is no room for a final bitmap byte")
        for limit in [10240,100000] {
            let many = try listing(11000,limit:limit)
            var count = 0, end: UInt8 = 0
            while let f = many.poll(15001) {
                guard case .list(let last,let tokens) = try Frame.decode(f) else { return XCTFail() }
                count += tokens.count
                end = last
            }
            if limit == 10240 { XCTAssertEqual(count,10240); XCTAssertEqual(end,2) }
            else { XCTAssertGreaterThan(count,10240); XCTAssertEqual(end,1) }
            many.receive(Frame.missing(0,Data(repeating:0,count:1022)).encode(),15002)
            XCTAssertNil(many.poll(15002))
            many.receive(Frame.missing(1,Data(repeating:0,count:(count+7)/8-1022)).encode(),15003)
            XCTAssertEqual(many.poll(15003),Data([9]))
        }
    }

    func testDurationsAndReceiptsAtPollTime() throws {
        for kind in [LinkKind.bluetooth,.network] {
            let node = try time.node()
            time.mono = 0
            let session = try XCTUnwrap(node.open(initiator:false,neighbour:"m",link:kind))
            session.start()
            let hello = Hello(nonce:Data(repeating:1,count:8),hour:494000,size:0,room:64,digest:Data(repeating:0,count:8))
            session.received(Frame.hello(hello).encode())
            session.received(Frame.sketch([0]).encode())
            let duration = kind == .bluetooth ? 90000 : 300000
            for n in 1..<(duration/10000) {
                time.mono = Int64(n)*10000
                let base = Int64(n)*255
                session.received(Frame.list(0,(base..<base+255).map { $0 }).encode())
            }
            time.mono = Int64(duration)-1
            session.tick()
            XCTAssertNil(session.closed)
            time.mono += 1
            session.tick()
            XCTAssertEqual(session.closed,"time over")
            _ = session.end()
        }
        let source = try time.node()
        _ = try source.importFile(writeFile([pseudo(1).1]))
        func ready() throws -> Session {
            let receiver = Memory().engine(false)
            let session = try XCTUnwrap(source.open(initiator:true,neighbour:"m",link:.network))
            session.start()
            receiver.receive(try XCTUnwrap(session.poll()),0)
            while let f = receiver.poll(0) { session.received(f) }
            receiver.receive(try XCTUnwrap(session.poll()),0)
            session.received(try XCTUnwrap(receiver.poll(0)))
            // MISSING is sent ahead of the receipt.
            XCTAssertEqual(session.poll()?.first,5)
            return session
        }
        let sending = try ready()
        XCTAssertEqual(sending.poll()?.first,8)
        XCTAssertEqual(sending.end(),.moved)
        let expired = try ready()
        time.ms += 72*hourMS
        XCTAssertEqual(expired.poll()?.first,9)
        XCTAssertEqual(expired.end(),.failed)
    }

    func testRefusedCacheIsBoundedAndKnownEnvelopesAreNotRetried() throws {
        let n = try time.node(LocalIdentity())
        n.capacity = 0
        var pending: [Arrival] = []
        let first = try pseudo(1).0
        for i in 1...513 {
            let item = try pseudo(Int64(i)).0
            XCTAssertEqual(n.accept(item,via:"v",file:true,pending:&pending),0)
            XCTAssertEqual(n.accept(item,via:"v",file:true,pending:&pending),0)
        }
        XCTAssertEqual(pending.count,513)
        XCTAssertEqual(n.refused.count,512)
        XCTAssertFalse(n.refused.contains(first.id))
        n.capacity = 1
        XCTAssertEqual(n.accept(first,via:"v",file:true,pending:&pending),1)
        XCTAssertEqual(n.accept(first,via:"v",file:true,pending:&pending),2)
        XCTAssertEqual(pending.count,514)
    }

    func testKnownDataAndIncomingSlots() throws {
        let n = try time.node()
        let known = try pseudo(1).0
        _ = try n.importFile(writeFile([known]))
        let remote = Memory()
        remote.items[known.id] = known
        for _ in 0..<5 {
            let session = try XCTUnwrap(n.open(initiator:false,neighbour:"same",link:.network))
            session.start()
            session.received(try XCTUnwrap(remote.engine(true).poll(0)))
            guard case .hello(let hello) = try Frame.decode(XCTUnwrap(session.poll())) else { return XCTFail() }
            XCTAssertEqual(hello.room,64)
            _ = session.poll()
            for _ in 0..<64 {
                session.received(Frame.envelope(known).encode())
                XCTAssertEqual(session.poll()?.last,2)
            }
            _ = session.end()
        }
        XCTAssertEqual(try n.counters()["envelopes_known"],320)
        XCTAssertEqual(try n.counters()["envelopes_stored"],1)
        let one = try XCTUnwrap(n.open(initiator:false,neighbour:"a",link:.bluetooth))
        let two = try XCTUnwrap(n.open(initiator:false,neighbour:"b",link:.network))
        XCTAssertNil(try n.open(initiator:false,neighbour:"c",link:.network))
        let local = try XCTUnwrap(n.open(initiator:true,neighbour:"c",link:.network))
        _ = one.end()
        let replacement = try XCTUnwrap(n.open(initiator:false,neighbour:"d",link:.network))
        _ = replacement.end()
        _ = local.end()
        _ = two.end()
        var budget = Budget()
        for _ in 0..<3 {
            XCTAssertEqual(budget.reserve(0,via:"a",initiator:false),64)
            for _ in 0..<64 { budget.consume(0,via:"a",attempt:true) }
            budget.end(unused:0,via:"a",initiator:false)
        }
        XCTAssertEqual(budget.reserve(0,via:"a",initiator:true),64)
        XCTAssertEqual(budget.reserve(0,via:"a",initiator:false),0)
        XCTAssertEqual(budget.reserve(0,via:"b",initiator:false),64)
        budget.end(unused:64,via:"a",initiator:true)
        XCTAssertEqual(budget.reserve(0,via:"a",initiator:true),64)
    }

    func testExpiredDataAndOverlappingReservations() throws {
        let n = try time.node(LocalIdentity())
        let known = try pseudo(1).0, unknown = try pseudo(2).0
        _ = try n.importFile(writeFile([known]))
        time.ms += 72*hourMS // Retained until maintenance, absent from the live inventory.
        func session(_ room: Int) throws -> Session {
            let link = try XCTUnwrap(n.open(initiator:false,neighbour:"same",link:.network))
            link.start()
            link.received(try XCTUnwrap(Memory().engine(true).poll(0)))
            guard case .hello(let hello) = try Frame.decode(XCTUnwrap(link.poll())) else { throw Rejection.MALFORMED }
            XCTAssertEqual(hello.room,room)
            _ = link.poll()
            return link
        }
        func exhaustOneLink() throws {
            let link = try session(64)
            for _ in 0..<64 {
                link.received(Frame.envelope(unknown).encode())
                XCTAssertEqual(link.poll()?.last,0)
            }
            _ = link.end()
        }
        for _ in 0..<3 { try exhaustOneLink() }
        let last = try session(64)
        for _ in 0..<64 {
            last.received(Frame.envelope(known).encode())
            XCTAssertEqual(last.poll()?.last,2)
        }
        _ = try session(0).end() // The known frames still hold their reservation.
        _ = last.end()
        try exhaustOneLink()
        XCTAssertTrue(n.refused.isEmpty)
        time.mono = 599999
        _ = try session(0).end()
        time.mono += 1
        _ = try session(64).end()
    }

    func testReceiptWindowAndAtomicFrame() throws {
        let n = try time.node()
        let receipts = try (1...1026).map { try pseudo(Int64($0)).1 }
        XCTAssertFalse(n.learn([try pseudo(1930000).1]))
        XCTAssertTrue(n.learn([receipts[0],receipts[0]]))
        XCTAssertFalse(n.learn([receipts[0]]))
        try n.db.run("""
            CREATE TRIGGER broken BEFORE INSERT ON inventory WHEN (SELECT count(*) FROM inventory)>1
            BEGIN SELECT RAISE(ABORT,'full'); END
            """)
        XCTAssertFalse(n.learn([receipts[1],receipts[2]]))
        XCTAssertNil(try n.lookup(receipts[1].id))
        try n.db.run("DROP TRIGGER broken")
        for start in stride(from:1,to:1024,by:19) {
            XCTAssertTrue(n.learn(Array(receipts[start...].prefix(19))))
        }
        XCTAssertEqual(try n.counters()["receipts_learned"],1024)
        time.mono = 599999
        XCTAssertFalse(n.learn([receipts[1024]]))
        XCTAssertEqual(try n.importFile(writeFile([receipts[1025]])).stored,1)
        time.mono += 1
        XCTAssertTrue(n.learn([receipts[1024]]))
    }

    func testFileStepsAndOrder() throws {
        let n = try time.node()
        let items = try (1...35).map { try pseudo(Int64($0)).0 }
        let next = try n.importSteps((Data([0])+writeFile(items)+Data([1])).dropFirst())
        XCTAssertEqual(try next()?.stored,16)
        XCTAssertEqual(try n.overview().carried,16)
        XCTAssertFalse(n.db.inTransaction)
        XCTAssertEqual(try next()?.stored,32)
        XCTAssertEqual(try next(),Imported(stored:35,known:0,refused:0,damaged:true))
        XCTAssertNil(try next())
        let receipt = try pseudo(40).1
        _ = try n.importFile(writeFile([receipt]))
        n.shuffle = { $0.reversed() }
        let expected = items.sorted { $1.id.lexicographicallyPrecedes($0.id) }
        XCTAssertEqual(try n.export().0,writeFile(expected+[receipt]))
        let m = try time.node()
        m.receiptCapacity = 4097 // Test the file limit independently of a full receipt store.
        let all = try (100...4196).map { try pseudo(Int64($0)).1 }
        let file = writeFile(Array(repeating:all[0],count:20)+all)
        XCTAssertEqual(try m.importFile(file),Imported(stored:4096,known:20,refused:1,damaged:false))
        XCTAssertEqual(try m.importFile(file),Imported(stored:1,known:4116,refused:0,damaged:false))
        let limited = try time.node()
        let expired = try pseudo(1930000).1
        let mixed = writeFile([expired]+all+[all[0]])
        XCTAssertEqual(try limited.importFile(mixed),Imported(stored:4096,known:1,refused:2,damaged:false))
        XCTAssertEqual(try limited.importFile(writeFile([all[4096],all[0]])),
                       Imported(stored:0,known:1,refused:1,damaged:false))
        var long = magic
        for _ in 0..<99999 { long += Data([0,1,0]) }
        XCTAssertEqual(try m.importFile(long),Imported(stored:0,known:0,refused:0,damaged:false))
        let exact = long + writeFile([all[4096]]).dropFirst(8)
        XCTAssertEqual(try m.importFile(exact),Imported(stored:0,known:1,refused:0,damaged:false))
        XCTAssertEqual(try m.importFile(exact+Data([0])),Imported(stored:0,known:1,refused:0,damaged:false,truncated:true))
        long += writeFile([items[0],items[1],items[2]]).dropFirst(8)
        XCTAssertEqual(try m.importFile(long),Imported(stored:1,known:0,refused:0,damaged:false,truncated:true))
        XCTAssertNil(try m.lookup(items[1].id))
        XCTAssertNil(try m.lookup(items[2].id))
    }

    func testLiveFileRefusalsOpenOnceAndExpiredQueuedItemsStayClosed() throws {
        let a = try time.node(LocalIdentity()), b = try time.node(LocalIdentity())
        let peer = try a.add(b)
        _ = try b.add(a)
        a.expiryOffset = { _ in 0 }
        XCTAssertEqual(try a.send(contact:peer,text:"test",days:1),.saved)
        let raw = try XCTUnwrap(a.db.rows("SELECT raw FROM inventory").first?.bytes("raw"))
        let item = try Item(raw)
        var pending: [Arrival] = []
        for _ in 0..<2 {
            XCTAssertEqual(b.accept(item,via:"file",file:true,pending:&pending,room:false),0)
        }
        XCTAssertEqual(pending.count,1)
        try b.consider(pending,time:time.ms)
        XCTAssertEqual(try b.chats().first?.last.text,"test")
        XCTAssertNil(try b.lookup(item.id))

        let c = try time.node(XCTUnwrap(b.identity))
        _ = try c.add(a)
        pending = []
        XCTAssertEqual(c.accept(item,via:"file",file:true,pending:&pending),1)
        c.enqueue(pending)
        time.ms += 24*hourMS
        try c.drain(time:time.ms,all:true)
        XCTAssertTrue(try c.chats().isEmpty)
        XCTAssertEqual(try c.db.count("SELECT count(*) n FROM due"),0)
    }

    func testLocalWriteUsesLargestRelayGroupAndProtectsRecentSingles() throws {
        let n = try time.node()
        n.capacity = 3
        let e = try (1...5).map { try pseudo(Int64($0)).0 }
        func admit(_ i: Int, _ via: String?) throws -> Bool {
            try n.db.transaction { try n.store(e[i],via:via,time:time.ms) }
        }
        XCTAssertTrue(try admit(0,"small"))
        XCTAssertTrue(try admit(1,"large"))
        XCTAssertTrue(try admit(2,"large"))
        XCTAssertTrue(try admit(3,nil))
        XCTAssertNotNil(try n.lookup(e[0].id))
        XCTAssertNil(try n.lookup(e[1].id))
        XCTAssertFalse(try admit(4,nil))
        time.ms += 2*hourMS
        XCTAssertTrue(try admit(4,nil))
        XCTAssertNil(try n.lookup(e[0].id))
        XCTAssertNotNil(try n.lookup(e[3].id))
    }

    func testActualEvictionAndRememberedIds() throws {
        let n = try time.node()
        n.capacity = 3
        let e = try (1...6).map { try pseudo(Int64($0)).0 }
        func admit(_ i: Int, _ via: String?) throws -> Bool {
            try n.db.transaction { try n.store(e[i],via:via,time:time.ms) }
        }
        XCTAssertTrue(try admit(0,"a"))
        XCTAssertTrue(try admit(1,"b"))
        XCTAssertTrue(try admit(2,"b"))
        XCTAssertFalse(try admit(3,"a"))
        XCTAssertTrue(try admit(3,"c"))
        XCTAssertNil(try n.lookup(e[1].id))
        XCTAssertEqual(try n.choose([e[1].id,e[2].id],1),[e[2].id])
        time.ms += 2*hourMS
        XCTAssertTrue(try admit(4,"b"))
        XCTAssertNil(try n.lookup(e[0].id))
        XCTAssertTrue(try admit(5,nil))
        XCTAssertNil(try n.lookup(e[2].id))
        try n.db.run("""
            WITH RECURSIVE seq(x) AS (VALUES(1) UNION ALL SELECT x+1 FROM seq WHERE x<4093)
            INSERT INTO inventory(id,tag,expires,arrival) SELECT randomblob(16),212,494072,0 FROM seq
            """)
        let incoming = try pseudo(20).0
        XCTAssertTrue(try n.db.transaction { try n.store(incoming,via:nil,time:time.ms) })
        XCTAssertEqual(try n.db.count("SELECT count(*) n FROM inventory WHERE raw IS NULL"),4096)
    }
}
