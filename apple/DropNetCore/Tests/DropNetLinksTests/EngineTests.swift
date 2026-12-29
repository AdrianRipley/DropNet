// SPDX-License-Identifier: GPL-3.0-or-later
import DropNetCore
import XCTest
@testable import DropNetLinks

/// Sends `out`, answers nothing, closes after `expected` frames have arrived, also with frames still to send.
final class ScriptedSession: Session {
    var out: [Data]
    var got: [Data] = []
    let expected: Int
    var ticks = 0, ends = 0, polls = 0
    var failure: String?
    init(out: [Data], expected: Int) { self.out = out; self.expected = expected }
    func start() {}
    func received(_ frame: Data) { got.append(frame) }
    func tick() { ticks += 1 }
    func poll() -> Data? { polls += 1; return out.isEmpty ? nil : out.removeFirst() }
    var closed: String? { failure ?? (got.count >= expected ? "done" : nil) }
    func end() -> Outcome { ends += 1; return got.isEmpty ? .failed : .moved }
}

final class StubNode: NodeAPI {
    var me: PublicIdentity? { nil }
    var receipts = true
    var onChange: ((Change) -> Void)?
    var maintained = 0
    var due: () -> Int64 = { .max }
    var session: Session?
    var steps: [() throws -> Imported?] = []
    func overview() throws -> Overview {
        Overview(carried: 7, travelling: 0, capacity: 0, bytes: 0, encounters: 0, lastEncounter: nil, unread: 0,
                 heldBack: 0, clockSuspect: false)
    }
    func chats() throws -> [Chat] { [] }
    func messages(contact: Int64, limit: Int) throws -> [ChatMessage] { [] }
    func markRead(contact: Int64) throws {}
    func send(contact: Int64, text: String, days: Int) throws -> SendResult { .saved }
    func send(to recipients: [Contact], text: String, days: Int) throws -> SendResult { .saved }
    func cancelOutstanding(for shown: Contact) throws -> Int? { nil }
    func cancel(message: Int64) throws -> Bool { false }
    func delete(message: Int64) throws -> Bool { false }
    func contacts() throws -> [Contact] { [] }
    func addContact(name: String, code: String, inPerson: Bool) throws -> (AddResult, Contact?) { (.invalidCode, nil) }
    func verify(contact: Int64, shown: PublicIdentity) throws -> Bool { false }
    func rename(contact: Int64, name: String) throws -> AddResult { .unchanged }
    func removeContact(_ contact: Int64) throws {}
    func counters() throws -> [String: Int64] { [:] }
    func export() throws -> (Data, Int) { (Data(), 0) }
    func importSteps(_ data: Data) throws -> () throws -> Imported? {
        { [self] in steps.isEmpty ? nil : try steps.removeFirst()() }
    }
    func open(initiator: Bool, neighbour: String, link: LinkKind) throws -> Session? { session }
    var requestMaintenance: (() -> Void)?
    var work: (() throws -> Int64?)?
    func maintenanceStep() throws -> Int64? {
        maintained += 1
        if let work { return try work() }
        return due()
    }
}

final class StubTransport: BluetoothTransport {
    var advertisingState = LinkState.off
    var state = LinkState.off
    var calls: [String] = []
    func start() { calls.append("start") }
    func stop() { calls.append("stop") }
    func forgetNeighbours() { calls.append("forget") }
    func hurry() { calls.append("hurry") }
    func foreground(_ yes: Bool) { calls.append("foreground \(yes)") }
}

final class EngineTests: XCTestCase {
    func testAlertPermissionWaitsForFirstSavedMessage() {
        var alerts = ReplyAlerts()
        for result: SendResult? in [nil, .notVerified, .noIdentity, .full, .empty, .tooLong] {
            XCTAssertFalse(alerts.shouldAsk(after: result))
        }
        XCTAssertTrue(alerts.shouldAsk(after: .saved))
        XCTAssertFalse(alerts.shouldAsk(after: .saved))
    }

    func testOnlyExplicitBooleanOptsIn() {
        for invalid: Any? in [nil, "YES", "true", 1, 1.0, ["true"], NSNull(), false] {
            XCTAssertFalse(savedChoice(invalid))
        }
        XCTAssertTrue(savedChoice(true))
        XCTAssertTrue(savedChoice(NSNumber(value: true)))
    }

    func testSeparateBluetoothRolesAndFreshness() {
        let radio = StubTransport(), network = StubTransport(), now = Date()
        network.state = .on
        radio.state = .denied
        radio.advertisingState = .starting
        let pending = LinkStatus(radio, network, connections: 1)
        XCTAssertEqual(pending.search, .denied)
        XCTAssertEqual(pending.advertising, .starting)
        XCTAssertEqual(pending.network, .on)
        XCTAssertEqual(pending.connections, 1)
        XCTAssertNil(pending.bluetoothCheck(at: now).confirmed)
        radio.advertisingState = .on
        let check = LinkStatus(radio, network, connections: 0).bluetoothCheck(at: now)
        XCTAssertEqual(check.confirmed, now)
        XCTAssertEqual(check.stale, now.addingTimeInterval(300))
        radio.state = .on
        radio.advertisingState = .failed
        XCTAssertEqual(LinkStatus(radio, network, connections: 0).bluetoothCheck(at: now).confirmed, now)
        XCTAssertNil(LinkStatus().bluetoothCheck(at: now).confirmed)
    }

    func testOnlyTypedReportFieldsCanBeShared() {
        var clock: Int64 = 123456789
        let log = EventLog { clock }
        log.add("private")
        let driver = LinkDriver(session: ScriptedSession(out: [], expected: 1), framing: ValueFraming(), now: clock + 500)
        clock += 2500
        log.ended(.central, driver: driver, outcome: .moved, reason: "private", mtu: 244)
        var links = LinkStatus()
        links.search = .on
        links.advertising = .failed
        links.network = .lookingOnly
        links.connections = 2
        let report = log.report(version: "0.7.0 (4)", system: .iOS, major: 17, carrier: false, requested: true,
                                links: links, counters: ["envelopes_stored": 3, "private": 1])
        XCTAssertEqual(report, """
            DropNet 0.7.0 (4)
            iOS 17
            role=participant
            requested=true
            bluetooth_search=on
            bluetooth_advertising=failed
            network=lookingOnly
            connections=2
            elapsed_s=2

            envelopes_stored=3

            +2.5 s central sent=0 received=0 receipts=0 bytes=0 2.0 s moved

            """)
        XCTAssertTrue(log.lines.last?.contains("mtu=244") == true)
        let other = log.report(version: "private", system: .macOS, major: 14, carrier: true, requested: false,
                               links: LinkStatus(), counters: [:])
        XCTAssertTrue(other.hasPrefix("DropNet ?\nmacOS 14\nrole=carrier\nrequested=false\n"))
        XCTAssertFalse(other.contains("private"))
    }

    private func milliseconds() -> Int64 { Int64(DispatchTime.now().uptimeNanoseconds / 1_000_000) }

    func testBluetoothCommandsPauseAndAlwaysConfirmTheLastValue() throws {
        let frame = Data(repeating: 6, count: 1014)
        let source = ScriptedSession(out: [frame, Data([9])], expected: 1)
        let sink = ScriptedSession(out: [], expected: 2)
        let call = LinkDriver(session: source, framing: ValueFraming(), now: 0)
        let guest = LinkDriver(session: sink, framing: ValueFraming(), now: 0)
        var commands = 0, room = 3
        func send() -> Data? {
            call.writeCommands(limit: 20, now: 0, supported: true, ready: { room > 0 }) { value in
                XCTAssertEqual(value.first, UInt8(commands))
                XCTAssertFalse(guest.received(value), "no reply or polling for a partial frame")
                room -= 1
                commands += 1
            }
        }
        XCTAssertNil(send())
        XCTAssertNil(send())
        XCTAssertEqual(commands, 3)
        XCTAssertEqual(call.counts.bytes, 60)
        room = 50
        let final = try XCTUnwrap(send())
        XCTAssertEqual(commands, 53)
        XCTAssertEqual(final.first, 0x80 + 53)
        XCTAssertTrue(guest.received(final))
        XCTAssertEqual(sink.got, [frame])
        XCTAssertNil(send())
        XCTAssertEqual(source.polls, 1)
        XCTAssertEqual(call.counts.sent, 0)
        call.sent(final)
        XCTAssertEqual(call.counts.sent, 1)
        let done = try XCTUnwrap(send())
        XCTAssertTrue(guest.received(done))
        XCTAssertEqual(sink.got, [frame, Data([9])])
        XCTAssertTrue(guest.received(Data([0x85, 1])), "a framing error must close the link immediately")
        XCTAssertEqual(guest.finished, "bad framing")
    }

    func testBluetoothWriteOnlyAndBlockedCommand() throws {
        for supported in [false, true] {
            let session = ScriptedSession(out: [Data(count: 30)], expected: 1)
            let link = LinkDriver(session: session, framing: ValueFraming(), now: 0, stall: 100)
            func send(_ time: Int64) -> Data? {
                link.writeCommands(limit: 20, now: time, supported: supported,
                                   ready: { XCTAssertTrue(supported); return false }, write: { _ in XCTFail() })
            }
            if supported {
                XCTAssertNil(send(0))
                XCTAssertNil(send(99))
                link.tick(now: 100)
                XCTAssertEqual(link.finished, "cannot send")
            } else {
                let first = try XCTUnwrap(send(0))
                XCTAssertEqual(first.first, 0)
                XCTAssertNil(send(1))
                link.sent(first)
                XCTAssertEqual(send(2)?.first, 0x81)
            }
        }
    }

    func testStalledAckDoesNotDelayOpeningOrResetTheWriteDeadline() throws {
        final class Vault: KeyVault {
            var keys: [String: Data] = [:]
            func save(name: String, secret: Data) { keys[name] = secret }
            func load(name: String) -> Data? { keys[name] }
            func delete(name: String) { keys[name] = nil }
        }
        var now: Int64 = 0
        func node() throws -> NodeAPI {
            try Node.open(database: ":memory:", identity: LocalIdentity(), vault: Vault(),
                          wall: { 1_800_000_000_000 + now }, elapsed: { now })
        }
        let a = try node(), b = try node()
        let peer = try XCTUnwrap(a.addContact(name: "b", code: XCTUnwrap(b.me).code, inPerson: true).1)
        _ = try XCTUnwrap(b.addContact(name: "a", code: XCTUnwrap(a.me).code, inPerson: true).1)
        XCTAssertEqual(try a.send(contact: peer.id, text: "once", days: 1), .saved)
        let left = LinkDriver(session: try XCTUnwrap(a.open(initiator: true, neighbour: "b", link: .network)),
                              framing: StreamFraming(), now: now)
        let right = LinkDriver(session: try XCTUnwrap(b.open(initiator: false, neighbour: "a", link: .network)),
                               framing: StreamFraming(), now: now)
        left.start()
        right.start()
        defer { _ = left.end() }
        var stalled: Data?
        for _ in 0..<32 {
            if let piece = left.next(limit: 0, now: now) {
                right.received(piece)
                left.sent(piece)
                // The receiver's transport becomes writable 15 seconds after DATA.
                if piece[2] == 6 { now = 15_000 }
            } else if let piece = right.next(limit: 0, now: now) {
                if piece[2] == 7 { stalled = piece; break }
                left.received(piece)
                right.sent(piece)
            } else { break }
        }
        XCTAssertEqual(try XCTUnwrap(stalled).last, 1)
        XCTAssertTrue(try b.chats().isEmpty)
        now = 30_001
        _ = try b.maintain()
        XCTAssertEqual(try b.chats().first?.last.text, "once")
        XCTAssertNil(right.next(limit: 0, now: now))
        now = 34_999
        right.tick(now: now)
        XCTAssertNil(right.finished)
        now = 35_000
        right.tick(now: now)
        XCTAssertEqual(right.finished, "cannot send")
        XCTAssertEqual(right.end(), .moved)
        XCTAssertEqual(try b.counters()["messages_opened"], 1)
    }

    func testTwoDriversExchangeFramesOverSmallValues() {
        let frames = [1, 501, 1013, 1024].map { Data(repeating: UInt8($0 & 0xFF), count: $0) }
        let a = ScriptedSession(out: frames, expected: 1), b = ScriptedSession(out: [Data([9])], expected: 4)
        let left = LinkDriver(session: a, framing: ValueFraming(), now: 0, stall: 10_000)
        let right = LinkDriver(session: b, framing: ValueFraming(), now: 0, stall: 10_000)
        left.start(); right.start()
        for _ in 0..<500 {
            if let piece = left.next(limit: 20, now: 0) {
                XCTAssertNil(left.next(limit: 20, now: 0), "one piece at a time")
                XCTAssertNil(left.finished, "not before everything has left")
                left.sent(piece); right.received(piece)
            }
            if let piece = right.next(limit: 182, now: 0) { right.sent(piece); left.received(piece) }
        }
        XCTAssertEqual(b.got, frames)
        XCTAssertEqual(left.finished, "done"); XCTAssertEqual(right.finished, "done")
        XCTAssertEqual(right.end(), .moved)
        XCTAssertNil(right.next(limit: 20, now: 0))
    }

    func testMissingOrShrinkingBluetoothLimitClosesOnlyTheLink() throws {
        for limit in [0,1,10] {
            let session = ScriptedSession(out: [Data(count: 60)], expected: 1)
            let driver = LinkDriver(session: session, framing: ValueFraming(), now: 0)
            driver.start()
            if limit == 10 {
                let piece = try XCTUnwrap(driver.next(limit: 20, now: 1))
                driver.sent(piece)
            }
            XCTAssertNil(driver.next(limit: limit, now: 2))
            XCTAssertEqual(driver.finished,"bad value length")
            XCTAssertEqual(driver.end(),.failed)
        }
    }

    func testTheNextFrameIsAskedOnlyWhenTheOneBeforeHasLeft() {
        let session = ScriptedSession(out: [Data(count: 30), Data([9])], expected: 1)
        let driver = LinkDriver(session: session, framing: ValueFraming(), now: 0)
        driver.start()
        XCTAssertEqual(session.polls, 0)
        let first = driver.next(limit: 20, now: 0)!
        driver.tick(now: 1); XCTAssertNil(driver.next(limit: 20, now: 1))
        driver.sent(first)
        let second = driver.next(limit: 20, now: 2)!
        XCTAssertEqual(second.count, 12)
        driver.sent(second, ok: false)
        XCTAssertEqual(driver.next(limit: 20, now: 3), second)
        XCTAssertEqual(session.polls, 1, "the first frame has not left yet")
        driver.sent(second)
        // Closed now, but the last frame still has to leave.
        driver.received(Data([0x80, 9]))
        XCTAssertNil(driver.finished)
        let last = driver.next(limit: 20, now: 4)!
        XCTAssertEqual(session.polls, 2)
        XCTAssertNil(driver.next(limit: 20, now: 4)); XCTAssertNil(driver.finished, "not before it has left")
        driver.sent(last)
        XCTAssertNil(driver.next(limit: 20, now: 5))
        XCTAssertEqual(driver.finished, "done")
        driver.tick(now: 6)
        XCTAssertEqual(session.ticks, 1, "a closed session is left alone")
    }

    func testAfterAFailureNotEvenTheRestOfAFrameLeaves() {
        let session = ScriptedSession(out: [Data(count: 30)], expected: 9)
        let driver = LinkDriver(session: session, framing: ValueFraming(), now: 0)
        let first = driver.next(limit: 20, now: 0)!
        session.failure = "silence"
        XCTAssertNil(driver.next(limit: 20, now: 8_000)); XCTAssertNil(driver.finished, "the first piece is still leaving")
        driver.sent(first)
        XCTAssertNil(driver.next(limit: 20, now: 8_001))
        XCTAssertEqual(driver.finished, "silence")
    }

    func testOnlyAValidFrameIsAGreeting() {
        let session = ScriptedSession(out: [], expected: 9)
        let driver = LinkDriver(session: session, framing: ValueFraming(), now: 0)
        driver.received(Data([0, 1]))
        XCTAssertFalse(driver.greeted, "half a frame")
        driver.received(Data([0x81, 1]))
        XCTAssertTrue(driver.greeted)
        let bad = ScriptedSession(out: [], expected: 1)
        let other = LinkDriver(session: bad, framing: ValueFraming(), now: 0)
        other.received(Data([0x80, 1]))
        XCTAssertFalse(other.greeted, "the session has closed")
    }

    func testAPieceThatCannotLeaveClosesTheLink() {
        let driver = LinkDriver(session: ScriptedSession(out: [Data([9])], expected: 1), framing: ValueFraming(), now: 0, stall: 10_000)
        driver.start()
        for time in stride(from: Int64(0), to: 10_000, by: 1_000) {
            guard let piece = driver.next(limit: 20, now: time) else { return XCTFail("the same piece again") }
            driver.sent(piece, ok: false)
            driver.tick(now: time)
            XCTAssertNil(driver.finished)
        }
        driver.tick(now: 10_000)
        XCTAssertEqual(driver.finished, "cannot send")
    }

    func testDamagedPieceClosesTheLinkAtOnce() {
        let session = ScriptedSession(out: [Data([9])], expected: 9)
        let driver = LinkDriver(session: session, framing: ValueFraming(), now: 0)
        driver.received(Data([0x85, 1]))
        XCTAssertEqual(driver.finished, "bad framing")
        driver.received(Data([0x80, 1]))
        XCTAssertTrue(session.got.isEmpty)
        XCTAssertNil(driver.next(limit: 20, now: 0), "nothing more is sent")
        let refused = LinkDriver(session: ScriptedSession(out: [], expected: 9), framing: ValueFraming(), now: 0)
        refused.received(ValueFraming.close)
        XCTAssertNotNil(refused.finished, "the closing value of a peripheral ends the link")
    }

    func testCountsInTheReport() {
        let session = ScriptedSession(out: [Data([6]) + Data(count: 501)], expected: 9)
        let driver = LinkDriver(session: session, framing: StreamFraming(), now: 1_000, stall: 1)
        driver.start()
        let piece = driver.next(limit: 0, now: 1_000)!
        driver.sent(piece)
        var other = StreamFraming()
        driver.received(other.cut(Data([8]) + Data(count: 106), limit: 0)[0])
        XCTAssertEqual(driver.summary("tcp", now: 5_100, reason: "done"),
                       "tcp sent=1 received=0 receipts=2 bytes=613 4.1 s done")
        var time: Int64 = 0
        let log = EventLog(capacity: 2) { time }
        time = 12_400; log.add("one"); log.add("two"); log.add(String(repeating: "x", count: 500))
        XCTAssertEqual(log.lines.count, 2)
        XCTAssertEqual(log.lines[0], "+12.4 s two")
        XCTAssertEqual(log.lines[1].count, 208)
        XCTAssertEqual(testReport(header: ["h"], counters: ["b": 2, "a": 1], events: ["e"]), "h\n\na=1\nb=2\n\ne\n")
    }

    func testEngineKeepsTheNodeGoing() {
        let queue = DispatchQueue(label: "test")
        let node = StubNode(), link = StubTransport()
        let engine = Engine(queue: queue, wall: milliseconds, elapsed: milliseconds, shortest: 20, hurryEvery: 200)
        node.due = { [milliseconds] in milliseconds() } // always late: `shortest` keeps it from spinning
        let refused = expectation(description: "no node yet")
        engine.ask({ try $0.overview().carried }, answers: queue) { if case .failure = $0 { refused.fulfill() } }
        queue.sync { engine.add(link); engine.participate(true); XCTAssertEqual(link.calls, []); engine.use(node) }
        wait(for: [refused], timeout: 5)
        queue.sync {
            XCTAssertEqual(link.calls, ["start"])
            (0..<50).forEach { _ in node.onChange?(.offer) }
            node.onChange?(.other)
            XCTAssertEqual(engine.revision, 50)
            XCTAssertEqual(link.calls, ["start"], "never from inside a call of the node")
        }
        Thread.sleep(forTimeInterval: 0.1)
        queue.sync {
            XCTAssertEqual(link.calls, ["start", "hurry"])
            node.onChange?(.offer)
        }
        Thread.sleep(forTimeInterval: 0.3)
        queue.sync {
            XCTAssertEqual(link.calls, ["start", "hurry", "hurry"])
            XCTAssertTrue((3...21).contains(node.maintained), "\(node.maintained)")
            engine.use(nil)
            XCTAssertNil(node.onChange)
            XCTAssertEqual(link.calls.last, "stop")
            node.maintained = 0
        }
        Thread.sleep(forTimeInterval: 0.1)
        queue.sync { XCTAssertEqual(node.maintained, 0) }
    }

    func testAMessageThatArrivesIsLookedAtAtOnce() {
        let queue = DispatchQueue(label: "test")
        let node = StubNode()
        let engine = Engine(queue: queue, wall: milliseconds, elapsed: milliseconds)
        queue.sync { engine.use(node) }
        queue.sync {
            XCTAssertEqual(node.maintained, 1)
            (0..<5).forEach { _ in node.onChange?(.arrived) }
            node.onChange?(.other)
            XCTAssertEqual(node.maintained, 1, "never from inside a call of the node")
        }
        queue.sync { XCTAssertEqual(node.maintained, 2, "once for all of them") }
        queue.sync { node.onChange?(.arrived) }
        queue.sync { XCTAssertEqual(node.maintained, 3) }
    }

    func testOnlyAPhoneOffScreenIsHidden() {
        let queue = DispatchQueue(label: "test")
        let phone = Engine(queue: queue, wall: milliseconds, elapsed: milliseconds, hidesOffScreen: true)
        let mac = Engine(queue: queue, wall: milliseconds, elapsed: milliseconds)
        XCTAssertTrue(phone.hidden); XCTAssertFalse(mac.hidden)
        queue.sync { phone.foreground(true) }
        XCTAssertFalse(phone.hidden)
        queue.sync { phone.foreground(false); mac.foreground(false) }
        XCTAssertTrue(phone.hidden); XCTAssertFalse(mac.hidden)
    }

    private struct Full: Error {}
    private func part(_ stored: Int) -> Imported { Imported(stored: stored, known: 0, refused: 0, damaged: false) }

    /// The outcome of an import with these steps, and what else ran on the queue meanwhile.
    private func outcome(_ steps: [() throws -> Imported?], meanwhile: ((Engine, StubNode) -> Void)? = nil)
        -> (Result<(last: Imported?, complete: Bool), Error>?) {
        let queue = DispatchQueue(label: "test"), node = StubNode(), over = expectation(description: "over")
        let engine = Engine(queue: queue, wall: milliseconds, elapsed: milliseconds)
        node.steps = steps
        var answer: Result<(last: Imported?, complete: Bool), Error>?
        queue.sync {
            engine.use(node)
            engine.steps({ try $0.importSteps(Data()) }, answers: queue) { answer = $0; over.fulfill() }
            if let meanwhile { queue.async { meanwhile(engine, node) } }
        }
        wait(for: [over], timeout: 5)
        return queue.sync { answer }
    }

    func testLongWorkLeavesTurnsToTheLinks() throws {
        var left: Int?
        let whole = try XCTUnwrap(outcome([{ self.part(1) }, { self.part(2) }, { self.part(3) }]) { left = $1.steps.count }).get()
        XCTAssertEqual(whole.last, part(3)); XCTAssertTrue(whole.complete)
        XCTAssertEqual(left, 2, "something else ran after the first step")
    }

    func testWhatWasDoneBeforeAnInterruptionIsTold() throws {
        let failed = try XCTUnwrap(outcome([{ self.part(1) }, { throw Full() }])).get()
        XCTAssertEqual(failed.last, part(1)); XCTAssertFalse(failed.complete)
        XCTAssertThrowsError(try XCTUnwrap(outcome([{ throw Full() }])).get())
        // Everything was erased, or another node opened.
        XCTAssertThrowsError(try XCTUnwrap(outcome([{ self.part(1) }, { self.part(2) }]) { engine, _ in engine.use(nil) }).get())
        XCTAssertThrowsError(try XCTUnwrap(outcome([{ self.part(1) }, { self.part(2) }]) { engine, _ in engine.use(StubNode()) }).get())
    }

    func testNothingNewStartsWhenTheTimeInTheBackgroundIsOver() throws {
        let queue = DispatchQueue(label: "test"), node = StubNode()
        let engine = Engine(queue: queue, wall: milliseconds, elapsed: milliseconds, shortest: 20)
        node.due = { [milliseconds] in milliseconds() }
        node.steps = (1...1_000).map { number in { Thread.sleep(forTimeInterval: 0.001); return self.part(number) } }
        let over = expectation(description: "over")
        var answer: (last: Imported?, complete: Bool)?
        queue.sync { engine.use(node) }
        engine.steps({ try $0.importSteps(Data()) }, answers: queue) { answer = try? $0.get(); over.fulfill() }
        Thread.sleep(forTimeInterval: 0.05)
        engine.hold()
        wait(for: [over], timeout: 5)
        queue.sync {
            XCTAssertEqual(answer?.complete, false)
            XCTAssertEqual(answer?.last?.stored, 1_000 - node.steps.count, "what was done is told")
            XCTAssertFalse(node.steps.isEmpty)
            node.maintained = 0
        }
        let refused = expectation(description: "refused")
        engine.ask({ try $0.overview() }, answers: queue) { if case .failure = $0 { refused.fulfill() } }
        wait(for: [refused], timeout: 5)
        Thread.sleep(forTimeInterval: 0.1)
        queue.sync {
            XCTAssertEqual(node.maintained, 0, "no timer writes")
            engine.foreground(true)
            XCTAssertFalse(engine.held)
        }
        queue.sync { XCTAssertEqual(node.maintained, 1) }
    }

    func testEraseClearsLinkStateAndReport() {
        let queue = DispatchQueue(label: "test"), node = StubNode(), transport = StubTransport()
        let replacement = StubNode()
        var time: Int64 = 0
        let engine = Engine(queue: queue, wall: { time }, elapsed: { time })
        queue.sync {
            engine.add(transport)
            engine.use(node)
            engine.participate(true)
            engine.log.add("before")
            node.onChange?(.offer)
            node.onChange?(.arrived)
            time = 15000
            engine.forgetInstallation()
            XCTAssertEqual(transport.calls.last,"forget")
            XCTAssertFalse(engine.participating)
            XCTAssertNil(engine.node)
            XCTAssertEqual(engine.revision,0)
            engine.log.add("after")
            XCTAssertEqual(engine.log.lines,["+0.0 s after"])
            engine.use(replacement)
            engine.participate(true)
        }
        queue.sync {
            XCTAssertEqual(replacement.maintained, 1, "old arrivals cannot schedule work on a new installation")
            XCTAssertFalse(transport.calls.contains("hurry"))
        }
    }

    func testQueuedMaintenanceWaitsWhenBackgroundTimeRunsOut() {
        let queue = DispatchQueue(label: "test"), node = StubNode()
        let engine = Engine(queue: queue, wall: milliseconds, elapsed: milliseconds, hidesOffScreen: true)
        queue.sync {
            engine.use(node)
            node.maintained = 0
            node.onChange?(.arrived)
            engine.rest()
        }
        queue.sync {
            XCTAssertEqual(node.maintained,0)
            engine.foreground(true)
        }
        queue.sync { XCTAssertEqual(node.maintained,1) }
    }

    func testOnlyAHiddenAppRests() {
        let queue = DispatchQueue(label: "test"), node = StubNode()
        let engine = Engine(queue: queue, wall: milliseconds, elapsed: milliseconds, hidesOffScreen: true, shortest: 20)
        node.due = { [milliseconds] in milliseconds() }
        queue.sync { engine.use(node); engine.foreground(true); engine.rest(); XCTAssertFalse(engine.held) }
        queue.sync { engine.foreground(false); engine.rest(); XCTAssertTrue(engine.held); node.maintained = 0 }
        Thread.sleep(forTimeInterval: 0.1)
        queue.sync {
            XCTAssertEqual(node.maintained, 0, "no timer writes")
            // The link is served first. Maintenance resumes with the new grant of background time.
            engine.wake()
            XCTAssertEqual(node.maintained, 0)
            engine.resume()
        }
        queue.sync { XCTAssertEqual(node.maintained, 1); engine.foreground(true); XCTAssertFalse(engine.held) }
    }

    func testSavedParticipationRequiresBothChoices() {
        for invalid: Any? in [nil, false, "true", 1] {
            XCTAssertFalse(ParticipationChoice(welcomed:invalid, participating:true).participating)
            let paused = ParticipationChoice(welcomed:true, participating:invalid)
            XCTAssertTrue(paused.welcomed)
            XCTAssertFalse(paused.participating)
        }
        XCTAssertTrue(ParticipationChoice(welcomed:true, participating:true).participating)
    }

    func testLinksStartBeforeMaintenanceAndGetTurnsBeforeNormalRelease() {
        let queue = DispatchQueue(label:"test"), node = StubNode(), link = StubTransport()
        let engine = Engine(queue:queue, wall:{ 0 }, elapsed:{ 0 }, hidesOffScreen:true)
        let finished = expectation(description:"released after the last batch")
        node.session = ScriptedSession(out:[Data([6])], expected:1)
        node.work = { [weak node] in
            XCTAssertEqual(link.calls,["start"])
            return node?.maintained == 3 ? .max : nil
        }
        queue.sync {
            engine.add(link)
            engine.participate(true)
            engine.use(node)
            XCTAssertEqual(node.maintained,0)
            XCTAssertEqual(link.calls,["start"])
            queue.async {
                XCTAssertEqual(node.maintained,1)
                let driver = engine.open(initiator:true, neighbour:"n", link:.network, framing:StreamFraming())
                driver?.start()
                XCTAssertEqual(driver?.next(limit:0, now:0)?.last,6)
                _ = driver?.end()
                engine.restWhenIdle {
                    XCTAssertEqual(node.maintained,3)
                    XCTAssertTrue(engine.held)
                    finished.fulfill()
                }
            }
        }
        wait(for:[finished],timeout:5)
    }

    func testUnlockRetriesMaintenanceWithoutReplacingTheNodeOrWaitingForTimer() {
        let queue = DispatchQueue(label:"test"), node = StubNode()
        let engine = Engine(queue:queue,wall:{ 0 },elapsed:{ 0 })
        node.work = { throw Full() }
        queue.sync { engine.use(node) }
        queue.sync {
            XCTAssertEqual(node.maintained,1)
            node.work = nil
            engine.wake()
        }
        queue.sync { XCTAssertEqual(node.maintained,1); engine.unlocked() }
        queue.sync { XCTAssertEqual(node.maintained,2); XCTAssertTrue(engine.node === node); engine.unlocked() }
        queue.sync { XCTAssertEqual(node.maintained,2, "no extra work after a successful retry") }
    }

    func testExpirationDoesNotWaitForBusyQueue() {
        let queue = DispatchQueue(label:"test")
        let engine = Engine(queue:queue,wall:{ 0 },elapsed:{ 0 })
        let release = DispatchSemaphore(value:0)
        queue.async { XCTAssertEqual(release.wait(timeout:.now()+5),.success) }
        engine.hold()
        release.signal()
        queue.sync { XCTAssertTrue(engine.held) }
    }

    func testRoomIsCountedInBytes() {
        XCTAssertNil(MessageRoom.left("short"))
        XCTAssertEqual(MessageRoom.left(String(repeating: "a", count: 700)), 100)
        XCTAssertEqual(MessageRoom.left(String(repeating: "è", count: 401)), -2)
    }
}
