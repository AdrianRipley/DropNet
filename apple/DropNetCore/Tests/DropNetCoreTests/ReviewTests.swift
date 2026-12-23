// SPDX-License-Identifier: GPL-3.0-or-later
import XCTest
@testable import DropNetCore
#if canImport(CryptoKit)
import CryptoKit
#else
import Crypto
#endif

private struct Dice: RandomNumberGenerator {
    var seed: UInt64 = 7
    mutating func next() -> UInt64 {
        seed = seed &* 6364136223846793005 &+ 1442695040888963407
        return seed
    }
    mutating func bytes(_ count: Int) -> Data { Data((0..<count).map { _ in UInt8(truncatingIfNeeded: next() >> 33) }) }
}

/// Review of the node. Every test states the behaviour that is expected: a failing test shows a defect, a passing
/// one shows what was checked without finding a problem. Nothing here changes the node.
final class ReviewTests: XCTestCase {
    let time = Time()
    let file = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    override func tearDown() {
        for suffix in ["","-wal","-shm","-journal"] { try? FileManager.default.removeItem(atPath:file.path+suffix) }
    }

    // The store is full, so the envelope is refused but still read. The first reading fails while writing.
    func testRefusedEnvelopeForThisDeviceIsReadAgainAfterAFailedOpening() throws {
        let a = try time.node(LocalIdentity()), b = try time.node(LocalIdentity())
        let peer = try a.add(b)
        _ = try b.add(a)
        b.capacity = 0
        XCTAssertEqual(try a.send(contact:peer,text:"once",days:1),.saved)
        try b.db.run("CREATE TRIGGER full BEFORE INSERT ON message BEGIN SELECT RAISE(ABORT,'full'); END")
        let log = try meet(a,b)
        XCTAssertTrue(log.contains { $0.first == 7 && $0.last == 0 })
        XCTAssertTrue(try b.chats().isEmpty)
        try b.db.run("DROP TRIGGER full")
        for _ in 0..<3 {
            time.ms += 600000
            time.mono += 600000
            _ = try b.maintain()
            try meet(a,b)
        }
        XCTAssertEqual(try b.chats().first?.last.text,"once","the carrier offered it three more times")
        // Control: only the memory of refused ids keeps it away.
        b.refused.removeAll()
        try meet(a,b)
        XCTAssertEqual(try b.chats().first?.last.text,"once")
    }

    // A stored message for this device waits for the moment without any link.
    func testStoredMessageIsShownWhileAnotherLinkStaysOpen() throws {
        let a = try time.node(LocalIdentity()), b = try time.node(LocalIdentity())
        let peer = try a.add(b)
        _ = try b.add(a)
        var link = try XCTUnwrap(b.open(initiator:false,neighbour:"n0",link:.network))
        XCTAssertEqual(try a.send(contact:peer,text:"crowd",days:1),.saved)
        try meet(a,b)
        XCTAssertEqual(try b.overview().carried,1)
        // Links overlap for an hour: there is always one.
        for n in 1...60 {
            time.ms += 60000
            time.mono += 60000
            let next = try XCTUnwrap(b.open(initiator:true,neighbour:"n\(n)",link:.network))
            _ = link.end()
            link = next
            _ = try b.maintain()
        }
        XCTAssertEqual(try b.chats().first?.last.text,"crowd","stored an hour ago, opening state still 'not tried'")
        _ = link.end()
        XCTAssertEqual(try b.chats().first?.last.text,"crowd")
    }

    func testManyDueReceiptsDoNotStopMaintenance() throws {
        let n = try time.node(LocalIdentity())
        try n.db.transaction {
            for i in 1...16385 {
                let (envelope,receipt) = try pseudo(Int64(i))
                try n.db.run("INSERT INTO delivered(id,until) VALUES(?,?)", [envelope.id,envelope.expires+24])
                try n.db.run("INSERT INTO due VALUES(?,?,0)", [envelope.id,receipt.raw])
            }
        }
        XCTAssertNoThrow(try n.maintain())
        XCTAssertEqual(try n.db.count("SELECT count(*) n FROM due"),0)
    }

    // The database is there, one receive key in the vault is not.
    func testMissingReceiveKeyDoesNotStopTheNode() throws {
        let owner = try LocalIdentity(), vault = Vault()
        do { _ = try time.node(owner,path:file.path,vault:vault) }
        XCTAssertEqual(vault.values.count,1)
        vault.values.removeAll()
        XCTAssertNoThrow(try time.node(owner,path:file.path,vault:vault))
    }

    func testDamagedPrivateRowsDoNotStopTheNode() throws {
        let owner = try LocalIdentity(), vault = Vault(), other = try time.node(LocalIdentity())
        do {
            let n = try time.node(owner,path:file.path,vault:vault)
            _ = try n.add(other)
            try n.db.run("UPDATE weekly SET name='x'")
        }
        XCTAssertNoThrow(try time.node(owner,path:file.path,vault:vault),"a damaged row of weekly")
        let n = try time.node(owner)
        _ = try n.add(other)
        try n.db.run("UPDATE contact SET code='dropnet:1:x'")
        XCTAssertNoThrow(try n.chats(),"a damaged row of contact")
        XCTAssertNoThrow(try n.maintain())
    }

    func testOwnMessageWhoseEnvelopeIsDamagedDoesNotStayWaiting() throws {
        let a = try time.node(LocalIdentity()), b = try time.node(LocalIdentity())
        let peer = try a.add(b)
        XCTAssertEqual(try a.send(contact:peer,text:"gone",days:7),.saved)
        try a.db.run("UPDATE inventory SET raw=? WHERE own=1", [Data([0])])
        XCTAssertEqual(try a.export().1,0)
        _ = try a.maintain()
        let message = try XCTUnwrap(a.messages(contact:peer,limit:1).first)
        XCTAssertNotEqual(message.state,.waiting,"nothing can travel any more")
        XCTAssertFalse(try a.cancel(message:message.id))
        XCTAssertTrue(try a.delete(message:message.id),"the user cannot remove it for a week")
    }

    func testJournalIsTheOneTheDeletionRuleIsWrittenFor() throws {
        let a = try time.node(LocalIdentity(),path:file.path)
        XCTAssertEqual(try a.db.rows("PRAGMA journal_mode").first?.string("journal_mode"),"wal")
    }

    func testDeletedTextIsInNoFileWithTheJournalOfProduction() throws {
        let a = try time.node(LocalIdentity(),path:file.path), b = try time.node(LocalIdentity())
        let peer = try a.add(b)
        let body = "something not to leave behind"
        XCTAssertEqual(try a.send(contact:peer,text:body,days:7),.saved)
        let id = try XCTUnwrap(a.chats().first?.last.id)
        XCTAssertTrue(try a.cancel(message:id))
        XCTAssertTrue(try a.delete(message:id))
        XCTAssertEqual(try a.send(contact:peer,text:body,days:7),.saved)
        try a.removeContact(peer)
        let folder = file.deletingLastPathComponent()
        for name in try FileManager.default.contentsOfDirectory(atPath:folder.path)
        where name.hasPrefix(file.lastPathComponent) {
            let data = try Data(contentsOf:folder.appendingPathComponent(name))
            XCTAssertNil(data.range(of:Data(body.utf8)),name)
        }
    }

    func testSlicesThatDoNotStartAtZero() throws {
        let pad = Data([9,9,9]), owner = try LocalIdentity(), shown = owner.publicIdentity
        XCTAssertEqual(try LocalIdentity(imported:(pad+owner.export()).dropFirst(3)).publicIdentity,shown)
        XCTAssertEqual(try PublicIdentity(ed:(pad+shown.ed).dropFirst(3),x:(pad+shown.x).dropFirst(3)),shown)
        XCTAssertTrue(validEd((pad+shown.ed).dropFirst(3)))
        XCTAssertTrue(validX((pad+shown.x).dropFirst(3)))
        let (envelope,receipt) = try pseudo(3)
        XCTAssertEqual(try Item((pad+envelope.raw).dropFirst(3)).id,envelope.id)
        XCTAssertEqual(try Item((pad+envelope.raw).dropFirst(3)).bodyHash,envelope.bodyHash)
        XCTAssertEqual(try Item((pad+receipt.raw).dropFirst(3)).id,envelope.id)
        XCTAssertEqual(try Item((pad+receipt.raw).dropFirst(3)).bodyHash,envelope.bodyHash)
        XCTAssertEqual(number((pad+be(77)).dropFirst(3)),77)
        let n = try time.node(owner)
        let result = try n.importFile((pad+writeFile([envelope,receipt])).dropFirst(3))
        XCTAssertFalse(result.damaged)
        XCTAssertEqual(try n.db.count("SELECT count(*) n FROM inventory WHERE tag=164"),1)
        let sender = try time.node(LocalIdentity())
        let peer = try sender.add(n)
        _ = try n.add(sender)
        XCTAssertEqual(try sender.send(contact:peer,text:"slice",days:1),.saved)
        XCTAssertEqual(try n.importFile((pad+sender.export().0).dropFirst(3)).stored,1)
        XCTAssertEqual(try n.chats().first?.last.text,"slice")
    }

    private func damage(_ frame: Data, _ dice: inout Dice) -> [Data] {
        var copy = frame
        switch Int.random(in:0..<7,using:&dice) {
        case 0: return []
        case 1: return [frame,frame]
        case 2: return [Data(copy.prefix(Int.random(in:0...copy.count,using:&dice)))]
        case 3: return [copy+dice.bytes(Int.random(in:1...40,using:&dice))]
        case 4: return [dice.bytes(Int.random(in:0...1100,using:&dice))]
        case 5:
            // Keep the kind, change everything else.
            return [copy.prefix(1)+dice.bytes(Int.random(in:0...1030,using:&dice))]
        default:
            for _ in 0..<Int.random(in:1...4,using:&dice) where !copy.isEmpty {
                copy[Int.random(in:0..<copy.count,using:&dice)] ^= 1 << Int.random(in:0...7,using:&dice)
            }
            return [copy]
        }
    }

    // A neighbour that says anything at any point of an encounter: no trap, no endless exchange.
    func testDamagedEncountersNeverTrap() throws {
        var dice = Dice()
        let items = try (1...40).map { try pseudo(Int64($0)) }
        for _ in 0..<4000 {
            let left = Memory(), right = Memory()
            for (n,pair) in items.enumerated() {
                switch Int.random(in:0..<6,using:&dice) {
                case 0: left.items[pair.0.id] = pair.0
                case 1: right.items[pair.0.id] = pair.0
                case 2: left.items[pair.1.id] = pair.1
                case 3: right.items[pair.1.id] = pair.1
                case 4: left.items[pair.0.id] = pair.0; right.items[pair.1.id] = pair.1
                default: if n%2 == 0 { left.remembered.insert(pair.0.id) }
                }
            }
            right.space = Int.random(in:0...3,using:&dice)
            let i = left.engine(true,room:[0,4,64].randomElement(using:&dice)!), r = right.engine(false)
            let target = Int.random(in:0..<30,using:&dice)
            var step = 0, clock: Int64 = 0
            for _ in 0..<600 {
                var moved = false
                for (from,to) in [(i,r),(r,i)] {
                    guard let frame = from.poll(clock) else { continue }
                    moved = true
                    let sent = step == target ? damage(frame,&dice) : [frame]
                    step += 1
                    for frame in sent { to.receive((Data([0])+frame).dropFirst(),clock) }
                }
                if !moved {
                    if clock > 400000 { break }
                    clock += 7000
                    i.tick(clock)
                    r.tick(clock)
                }
            }
            XCTAssertNil(i.poll(clock))
            XCTAssertNil(r.poll(clock))
        }
    }

    // The same against a whole node, which stores what it accepts.
    func testDamagedEncountersWithANodeNeverTrap() throws {
        var dice = Dice(seed:99)
        let core = try time.node(LocalIdentity())
        let items = try (1...60).map { try pseudo(Int64($0)) }
        _ = try core.importFile(writeFile(items.prefix(20).map { $0.0 }+items[20..<30].map { $0.1 }))
        for run in 0..<1500 {
            time.mono += 700000
            let hostile = Memory()
            for pair in items[10...] where Bool.random(using:&dice) {
                let item = Bool.random(using:&dice) ? pair.0 : pair.1
                hostile.items[item.id] = item
            }
            let initiator = run%2 == 0
            let session = try XCTUnwrap(core.open(initiator:!initiator,neighbour:"n\(run%5)",link:.bluetooth))
            session.start()
            let engine = hostile.engine(initiator)
            let target = Int.random(in:0..<25,using:&dice)
            var step = 0
            for _ in 0..<600 {
                var moved = false
                if let frame = engine.poll(0) {
                    moved = true
                    let sent = step == target ? damage(frame,&dice) : [frame]
                    step += 1
                    for frame in sent { session.received(frame) }
                }
                if let frame = session.poll() {
                    moved = true
                    engine.receive(frame,0)
                }
                if !moved { break }
            }
            session.tick()
            _ = session.end()
        }
        XCTAssertEqual(core.budget.links,0)
        XCTAssertEqual(try core.db.rows("PRAGMA integrity_check").first?.string("integrity_check"),"ok")
        XCTAssertFalse(core.db.inTransaction)
        for row in try core.db.rows("SELECT id,raw FROM inventory WHERE raw IS NOT NULL") {
            XCTAssertEqual(try Item(row.bytes("raw")).id,try row.bytes("id"))
        }
        XCTAssertNoThrow(try core.maintain())
    }

    func testDamagedFilesNeverTrap() throws {
        var dice = Dice(seed:5)
        let core = try time.node(LocalIdentity())
        let items = try (1...30).map { try pseudo(Int64($0)) }
        let good = writeFile(items.prefix(20).map { $0.0 }+items[10...].map { $0.1 })
        for _ in 0..<1500 {
            for data in damage(good,&dice) {
                var copy = data
                if Bool.random(using:&dice), copy.count > 8 { copy.replaceSubrange(0..<8,with:magic) }
                XCTAssertNoThrow(try core.importFile((Data([1])+copy).dropFirst()))
            }
        }
        XCTAssertEqual(try core.db.rows("PRAGMA integrity_check").first?.string("integrity_check"),"ok")
    }

    // Anybody can seal any bytes to the key of this device: what is inside is read before the sender is known.
    func testAnySealedBytesAreRejectedWithoutTrap() throws {
        var dice = Dice(seed:3)
        let bob = try LocalIdentity(), alice = try LocalIdentity()
        let key = try Curve25519.KeyAgreement.PublicKey(rawRepresentation:bob.publicIdentity.x)
        var opened = 0
        for run in 0..<3000 {
            let size = run%2 == 0 ? 432 : 944
            var plain = Data()
            if run%5 == 0 { plain = dice.bytes(size) } else {
                plain.append([1,1,1,2,0,255].randomElement(using:&dice)!)
                plain += run%3 == 0 ? dice.bytes(16) : alice.publicIdentity.id
                plain += run%4 == 0 ? dice.bytes(6) : be(time.ms,6)
                plain += run%7 == 0 ? Data(repeating:0,count:16) : dice.bytes(16)
                let extension_ = dice.bytes(Int.random(in:0...60,using:&dice))
                plain.append(run%11 == 0 ? UInt8.random(in:0...255,using:&dice) : UInt8(extension_.count))
                plain += run%6 == 0 ? Data([1,36])+dice.bytes(36) : extension_
                let body = run%2 == 0 ? Data("text".utf8) : dice.bytes(Int.random(in:0...900,using:&dice))
                plain += run%13 == 0 ? dice.bytes(2) : be(Int64(body.count),2)
                plain += body + dice.bytes(64)
                if run%9 != 0 { plain += Data(repeating:0,count:max(0,size-plain.count)) }
                plain = Data(plain.prefix(size)) + dice.bytes(max(0,size-plain.count))
            }
            let header = Data([0xd4])+dice.bytes(16)+be(time.ms/hourMS+50)
            var sender = try HPKE.Sender(recipientKey:key,ciphersuite:.Curve25519_SHA256_ChachaPoly,
                                         info:Data("DropNet/hpke/4".utf8)+header)
            let item = try Item(header+sender.encapsulatedKey+sender.seal(plain))
            do {
                _ = try item.open(bob,extra:[]) { _ in alice.publicIdentity }
                opened += 1
            } catch { XCTAssertTrue(error is Rejection,"run \(run): \(error)") }
        }
        XCTAssertEqual(opened,0)
    }
}
