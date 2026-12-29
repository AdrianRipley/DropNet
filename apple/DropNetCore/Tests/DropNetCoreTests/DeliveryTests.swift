// SPDX-License-Identifier: GPL-3.0-or-later
import XCTest
@testable import DropNetCore

final class DeliveryTests: XCTestCase {
    let time = Time()

    func testCancellationInSameImportStepDoesNotScheduleAnotherReceipt() throws {
        let a = try time.node(LocalIdentity()), b = try time.node(LocalIdentity())
        let peer = try a.add(b), sender = try b.add(a)
        XCTAssertEqual(try a.send(contact:peer,text:"once",days:1),.saved)
        let envelope = try a.export().0
        let message = try XCTUnwrap(a.messages(contact:peer,limit:1).first)
        XCTAssertTrue(try a.cancel(message:message.id))
        let receipt = try a.export().0
        XCTAssertEqual(try b.importFile(envelope + receipt.dropFirst(magic.count)).stored,2)
        XCTAssertEqual(try b.messages(contact:sender,limit:2).map(\.text),["once"])
        XCTAssertEqual(try b.export().0,receipt)
        XCTAssertEqual(try b.db.count("SELECT count(*) n FROM due"),0)
    }

    func testLateAckAtExpiryBeforeMaintenance() throws {
        let a = try time.node(LocalIdentity()), b = try time.node()
        let peer = try a.add(time.node(LocalIdentity()))
        XCTAssertEqual(try a.send(contact:peer,text:"late",days:1),.saved)
        let message = try XCTUnwrap(a.messages(contact:peer,limit:1).first)
        try meet(a,b) { frame in
            if frame.first == 7 {
                XCTAssertEqual(frame.last,1)
                self.time.ms = message.expires
            }
        }
        XCTAssertEqual(try a.counters()["envelopes_taken"],1)
        XCTAssertEqual(try a.messages(contact:peer,limit:1).first?.state,.waiting)
        _ = try a.maintain()
        let after = try XCTUnwrap(a.messages(contact:peer,limit:1).first)
        XCTAssertEqual(after.state,.expired)
        XCTAssertEqual(after.takenBy,0)
    }

    func testDeliveries() throws {
        let people = try cases("identities",3)
        let alice = try XCTUnwrap(people.first { $0.name == "alice" })
        let bob = try XCTUnwrap(people.first { $0.name == "bob" })
        let identity = try LocalIdentity(imported:bob.data("ed_seed")+bob.data("x_private"))
        for v in try cases("deliveries",10) {
            time.ms = Int64(v["hour"])! * hourMS
            let node = try time.node(identity)
            let contact = try XCTUnwrap(node.addContact(name:"a",code:alice["code"],inPerson:true).1)
            var count = 0, pending = false, checks = 0
            for (field,value) in v.entries {
                switch field {
                case "hour":
                    time.ms = try XCTUnwrap(Int64(value)) * hourMS
                    _ = try node.maintain()
                case "envelope":
                    XCTAssertFalse(pending)
                    let item = try Item(hex(value))
                    let result = try node.importFile(writeFile([item]))
                    XCTAssertEqual(result.stored+result.known,1,v.name)
                    pending = true
                case "shown":
                    XCTAssertTrue(pending)
                    XCTAssertTrue(["0","1"].contains(value))
                    count += value == "1" ? 1 : 0
                    XCTAssertEqual(try node.messages(contact:contact.id,limit:10).count,count,v.name)
                    pending = false
                case "key":
                    XCTAssertFalse(pending)
                    XCTAssertEqual(try node.destination(contact,hour:node.clock/hourMS),hex(value),v.name)
                    checks += 1
                default: XCTFail(field)
                }
            }
            XCTAssertFalse(pending)
            XCTAssertGreaterThanOrEqual(checks,2)
            XCTAssertEqual(try node.counters()["messages_opened"],Int64(count))
        }
    }

    func testSecondEnvelopeWithSameSenderAndCommitmentIsFinal() throws {
        let a = try time.node(LocalIdentity()), b = try time.node(LocalIdentity())
        let peer = try b.add(a), key = try XCTUnwrap(b.me)
        func seal(_ text: String) throws -> Item {
            try Item.seal(text,from:XCTUnwrap(a.identity),to:key,key:key.x,
                          created:time.ms,expires:time.ms/hourMS+72,secret:Data(repeating:1,count:16),
                          weekly:a.weekly(time.ms/hourMS))
        }
        let first = try seal("first"), second = try seal("second")
        XCTAssertNotEqual(first.id,second.id)
        XCTAssertEqual(try b.importFile(writeFile([first,second])).stored,2)
        XCTAssertEqual(try b.messages(contact:peer,limit:10).map { $0.text },["first"])
        XCTAssertEqual(try b.db.count("SELECT opening n FROM inventory WHERE id=?", [second.id]),3)
        XCTAssertEqual(try b.db.count("SELECT count(*) n FROM due"),1)
    }

    func testSameCommitmentDifferentSendersAndExpiry() throws {
        let a = try time.node(LocalIdentity()), b = try time.node(LocalIdentity()), c = try time.node(LocalIdentity())
        let peer = try b.add(a)
        let other = try b.add(c,name:"c")
        let secret = Data(repeating:1,count:16)
        func seal(_ sender: Core) throws -> Item {
            let key = try XCTUnwrap(b.me)
            return try Item.seal("same",from:XCTUnwrap(sender.identity),to:key,key:key.x,
                                 created:time.ms,expires:time.ms/hourMS+72,secret:secret,
                                 weekly:sender.weekly(time.ms/hourMS))
        }
        let first = try seal(a), second = try seal(a), third = try seal(c)
        XCTAssertNotEqual(first.id,second.id)
        XCTAssertEqual(b.deliveredCapacity,100000)
        XCTAssertEqual(b.senderCapacity,10000)
        b.senderCapacity = 1
        XCTAssertEqual(try b.importFile(writeFile([first,second,third])).stored,3)
        XCTAssertEqual(try b.messages(contact:peer,limit:10).count,1)
        XCTAssertEqual(try b.messages(contact:other,limit:10).count,1)
        XCTAssertEqual(try b.db.count("SELECT count(*) n FROM due"),2)
        XCTAssertEqual(try b.db.count("SELECT count(*) n FROM delivered"),2)
        _ = try b.importFile(writeFile([first.receipt(secret)]))
        XCTAssertEqual(try b.lookup(first.id)?.tag,164)
        XCTAssertEqual(try b.lookup(second.id)?.tag,212)
        XCTAssertEqual(try b.lookup(third.id)?.tag,212)
        try b.removeContact(peer)
        let restored = try b.add(a)
        let original = time.ms
        time.ms += 100*hourMS
        _ = try b.maintain()
        time.ms = original
        _ = try b.maintain()
        _ = try b.importFile(writeFile([first,second]))
        XCTAssertTrue(try b.messages(contact:restored,limit:10).isEmpty)
        time.ms += 96*hourMS
        _ = try b.maintain()
        XCTAssertEqual(try b.db.count("SELECT count(*) n FROM delivered"),2)
        time.ms += hourMS
        _ = try b.maintain()
        XCTAssertEqual(try b.db.count("SELECT count(*) n FROM delivered"),0)
    }

    func testTextOrderingAndReadNotifications() throws {
        let a = try time.node(LocalIdentity()), b = try time.node(LocalIdentity())
        let peer = try a.add(b), sender = try b.add(a)
        let text = "\u{FEFF}one\0two\u{FFFF}\u{10FFFF}"
        XCTAssertEqual(try a.send(contact:peer,text:text,days:7),.saved)
        XCTAssertEqual(try a.chats().first.map { Data($0.last.text.utf8) },Data(text.utf8))
        time.ms += 48*hourMS
        XCTAssertEqual(try b.send(contact:sender,text:"new",days:7),.saved)
        _ = try b.importFile(a.export().0)
        XCTAssertEqual(try b.chats().first.map { Data($0.last.text.utf8) },Data(text.utf8))
        XCTAssertEqual(try b.messages(contact:sender,limit:1).first?.text,text)
        var notifications = 0
        b.onChange = { _ in notifications += 1 }
        try b.markRead(contact:sender)
        let writes = b.db.totalChanges
        try b.markRead(contact:sender)
        XCTAssertEqual(b.db.totalChanges,writes)
        XCTAssertEqual(notifications,1)
    }

    func testNamesKeepNothingThatNobodySees() throws {
        let a = try time.node(LocalIdentity()), b = try time.node(LocalIdentity()), c = try time.node(LocalIdentity())
        let anna = try b.add(a,name:"\u{202e}\u{200b}An\u{ad}na\u{feff} "), other = try b.add(c,name:"Else")
        XCTAssertEqual(try b.contacts().first { $0.id == anna }?.name,"Anna")
        for name in ["An\u{200b}na","An\u{200d}na","\u{2066}anna\u{2069}","ANNA\u{200e}"] {
            XCTAssertEqual(try b.rename(contact:other,name:name),.nameTaken,name.debugDescription)
        }
        for name in ["\u{200b}","\u{202e}\u{2066} \u{feff}",String(repeating:"x",count:41)] {
            XCTAssertEqual(try b.rename(contact:other,name:name),.invalidName,name.debugDescription)
        }
        // Joiners belong to the spelling of some languages.
        XCTAssertEqual(try b.rename(contact:other,name:"نامه\u{200c}ها"),.replaced)
        XCTAssertEqual(try b.contacts().first { $0.id == other }?.name,"نامه\u{200c}ها")
    }

    func testNamesCodeAndVerificationAfterRefusal() throws {
        let a = try time.node(LocalIdentity()), b = try time.node(LocalIdentity()), c = try time.node(LocalIdentity())
        let code = try XCTUnwrap(a.me?.code)
        for extra in ["\u{00a0}","\u{0b}","\u{feff}","\0"] {
            XCTAssertEqual(try b.addContact(name:"a",code:extra+code,inPerson:true).0,.invalidCode)
        }
        let contact = try XCTUnwrap(b.addContact(name:"Straße",code:" \r\n"+code+"\t",inPerson:false).1)
        let destination = try a.add(b)
        XCTAssertEqual(try a.send(contact:destination,text:"pending",days:1),.saved)
        b.capacity = 0
        try meet(a,b)
        XCTAssertTrue(try b.chats().isEmpty)
        XCTAssertEqual(b.refused.count,1)
        XCTAssertTrue(try b.verify(contact:contact.id,shown:contact.key))
        XCTAssertTrue(b.refused.isEmpty)
        try meet(a,b)
        XCTAssertEqual(try b.chats().first?.last.text,"pending")
        XCTAssertEqual(try b.add(c,name:"ＳＴＲＡＳＳＥ"),contact.id)
        XCTAssertEqual(try b.contacts().first?.state,.keyChanged)
        let old = try XCTUnwrap(b.addContact(name:"strasse",code:code,inPerson:false).1)
        XCTAssertEqual(old.state,.keyChanged)
        XCTAssertEqual(old.name,"Straße")
        XCTAssertEqual(old.pendingKey,old.key)
        XCTAssertEqual(try b.send(contact:contact.id,text:"blocked",days:1),.notVerified)
        XCTAssertFalse(try b.verify(contact:contact.id,shown:XCTUnwrap(c.me)))
        XCTAssertTrue(try b.verify(contact:contact.id,shown:old.shownKey))
        XCTAssertEqual(try b.contacts().first?.state,.verified)
        XCTAssertNil(try b.contacts().first?.pendingKey)
        let id = try b.add(c,name:"other")
        XCTAssertEqual(try b.rename(contact:id,name:"STRASSE"),.nameTaken)
        XCTAssertEqual(try b.contacts().count,2)
    }

    func testFailedRefusalBatchIsRetriedWithoutAnotherOffer() throws {
        let a = try time.node(LocalIdentity()), b = try time.node(LocalIdentity())
        let peer = try a.add(b)
        _ = try b.add(a)
        b.capacity = 0
        for text in ["one","two"] {
            XCTAssertEqual(try a.send(contact:peer,text:text,days:1),.saved)
        }
        try b.db.run("CREATE TRIGGER broken BEFORE INSERT ON message BEGIN SELECT RAISE(ABORT,'full'); END")
        try meet(a,b)
        XCTAssertEqual(b.deferred.count,2)
        XCTAssertTrue(b.refused.isEmpty)
        try b.db.run("DROP TRIGGER broken")
        _ = try b.maintain()
        XCTAssertTrue(b.deferred.isEmpty)
        XCTAssertEqual(try b.db.count("SELECT count(*) n FROM message"),2)
    }

    func testOpeningDeadlineWhileReceivingLinkIsStillOpen() throws {
        let a = try time.node(LocalIdentity()), b = try time.node(LocalIdentity())
        let peer = try a.add(b)
        _ = try b.add(a)
        let link = try XCTUnwrap(b.open(initiator:false,neighbour:"busy",link:.network))
        defer { _ = link.end() }
        XCTAssertEqual(try a.send(contact:peer,text:"still open",days:1),.saved)
        let item = try Item(XCTUnwrap(a.db.rows("SELECT raw FROM inventory").first?.bytes("raw")))
        var pending: [Arrival] = []
        XCTAssertEqual(b.accept(item,via:"busy",file:true,pending:&pending),1)
        b.enqueue(pending)
        time.ms += 30000
        XCTAssertEqual(try b.maintain(),time.ms+1)
        XCTAssertTrue(try b.chats().isEmpty)
        time.ms += 1
        _ = try b.maintain()
        XCTAssertEqual(try b.chats().first?.last.text,"still open")
        XCTAssertTrue(b.deferred.isEmpty)
    }

    func testArrivalWhileAnotherLinkIsOpen() throws {
        let a = try time.node(LocalIdentity()), b = try time.node(LocalIdentity())
        let peer = try a.add(b)
        _ = try b.add(a)
        let link = try XCTUnwrap(b.open(initiator:false,neighbour:"busy",link:.network))
        link.start()
        XCTAssertEqual(try a.send(contact:peer,text:"while busy",days:1),.saved)
        let arrival = time.ms
        try meet(a,b)
        XCTAssertTrue(try b.chats().isEmpty)
        time.ms += 15000
        _ = link.end()
        XCTAssertEqual(try b.chats().first?.last.received,arrival)
    }

    func testSenderLimitWaitsAndRetries() throws {
        let a = try time.node(LocalIdentity()), b = try time.node(LocalIdentity())
        let peer = try a.add(b), sender = try b.add(a)
        b.senderCapacity = 1
        var delays: [Int64] = [600000,3600000]
        b.delay = { range in
            XCTAssertEqual(range,600000...3600000)
            return delays.removeFirst()
        }
        for text in ["first","second"] {
            XCTAssertEqual(try a.send(contact:peer,text:text,days:1),.saved)
            _ = try b.importFile(a.export().0)
        }
        XCTAssertEqual(try b.messages(contact:sender,limit:10).map { $0.text },["first"])
        b.senderCapacity = 2
        _ = try b.maintain()
        XCTAssertEqual(try b.messages(contact:sender,limit:10).map { $0.text },["first","second"])
        let releases = try b.db.rows("SELECT release FROM due").map { try $0.int("release") }
        XCTAssertEqual(Set(releases),[time.ms+600000,time.ms+3600000])
        XCTAssertTrue(releases.allSatisfy { (600000...3600000).contains($0-time.ms) })
    }
}
