// SPDX-License-Identifier: GPL-3.0-or-later
import DropNetCore
import XCTest
@testable import DropNetLinks

final class PauseTests: XCTestCase {
    func testLengthOfPauses() {
        var pause = ReconnectPause()
        func record(_ outcome: Outcome, hidden: Bool = false) -> Int64 {
            pause.record("a", now: 0, revision: 1, outcome: outcome, hidden: hidden)
        }
        XCTAssertEqual((0..<7).map { _ in record(.failed) }, [10_000, 20_000, 40_000, 80_000, 160_000, 300_000, 300_000] as [Int64])
        XCTAssertEqual(record(.moved), 10_000)
        XCTAssertEqual(record(.failed), 10_000, "only failures in a row count")
        XCTAssertEqual((0..<3).map { _ in record(.idle) }, [900_000, 900_000, 900_000] as [Int64])
        XCTAssertEqual(record(.idle, hidden: true), 300_000, "nobody can find this device meanwhile")
        XCTAssertEqual(record(.moved, hidden: true), 10_000)
        XCTAssertEqual(pause.record("a", now: 0, revision: 1, outcome: .idle, jitter: 2_999), 902_999)
        XCTAssertTrue(pause.blocked("a", now: 902_998, revision: 1))
        XCTAssertFalse(pause.blocked("a", now: 902_999, revision: 1))
        XCTAssertFalse(pause.blocked("never met", now: 0, revision: 1))
    }

    func testSomethingNewEndsOnlyAnIdlePause() {
        var pause = ReconnectPause()
        // The revision is that of the start: what came during the encounter counts as new.
        pause.record("idle", now: 0, revision: 4, outcome: .idle)
        pause.record("bad", now: 0, revision: 4, outcome: .failed); pause.record("bad", now: 0, revision: 4, outcome: .failed)
        XCTAssertTrue(pause.blocked("idle", now: 10_000, revision: 4))
        XCTAssertTrue(pause.blocked("idle", now: 9_999, revision: 5))
        XCTAssertFalse(pause.blocked("idle", now: 10_000, revision: 5))
        XCTAssertTrue(pause.blocked("bad", now: 19_999, revision: 5))
    }

    func testMemoryOfPausesIsBounded() {
        var pause = ReconnectPause(capacity: 3)
        pause.record("old", now: 0, revision: 1, outcome: .idle)
        pause.record("over", now: 0, revision: 1, outcome: .moved)
        pause.record("b", now: 5_000, revision: 1, outcome: .idle)
        pause.record("c", now: 20_000, revision: 1, outcome: .idle)
        XCTAssertEqual(pause.count, 3)
        XCTAssertTrue(pause.blocked("old", now: 20_000, revision: 1), "one that is over goes first")
        pause.record("d", now: 20_000, revision: 1, outcome: .idle)
        XCTAssertFalse(pause.blocked("old", now: 20_000, revision: 1))
        XCTAssertTrue(pause.blocked("b", now: 20_000, revision: 1))
        pause.clear("b"); XCTAssertEqual(pause.count, 2)
        pause.clear(); XCTAssertEqual(pause.count, 0)
    }

    func testScanAlternatesAndHurriesAfterANeighbour() {
        var scan = ScanSchedule()
        XCTAssertTrue(scan.tick(now: 0, linked: false, background: false) == (.start, 2_000))
        XCTAssertTrue(scan.tick(now: 1_999, linked: false, background: false) == (.none, 2_000))
        XCTAssertTrue(scan.tick(now: 2_000, linked: false, background: false) == (.stop, 11_000))
        XCTAssertTrue(scan.tick(now: 10_999, linked: false, background: false) == (.none, 11_000))
        scan.hurry(now: 11_000)
        XCTAssertTrue(scan.tick(now: 11_000, linked: false, background: false) == (.start, 15_000))
        XCTAssertTrue(scan.tick(now: 15_000, linked: false, background: false) == (.stop, 19_000))
        XCTAssertTrue(scan.tick(now: 19_000, linked: false, background: false) == (.start, 23_000))
    }

    func testScanStopsDuringALinkAndStaysOnInTheBackground() {
        var scan = ScanSchedule()
        XCTAssertEqual(scan.tick(now: 0, linked: false, background: true).next, .max)
        XCTAssertTrue(scan.scanning)
        XCTAssertEqual(scan.tick(now: 500_000, linked: false, background: true).action, .none)
        XCTAssertEqual(scan.tick(now: 500_001, linked: true, background: true).action, .stop)
        XCTAssertEqual(scan.tick(now: 500_002, linked: true, background: true).action, .none)
        XCTAssertEqual(scan.tick(now: 500_002, linked: true, background: false).next, .max)
        // The app may be put to sleep right after the link: no pause before looking again.
        XCTAssertEqual(scan.tick(now: 500_003, linked: false, background: true).action, .start)
        XCTAssertEqual(scan.tick(now: 500_004, linked: false, background: true).action, .none)
        scan.reset()
        XCTAssertEqual(scan.tick(now: 500_005, linked: false, background: false).action, .start)
    }

    func testRestoredScanHasNoTimerUntilAnActualRetry() {
        var scan = ScanSchedule(boost: 0), pauses = ReconnectPause()
        scan.reset(restoringAt: 100)
        XCTAssertTrue(scan.tick(now: 100, linked: false, background: true) == (.none, Int64.max))
        pauses.record("peer", now: 100, revision: 1, outcome: .idle, jitter: 7, hidden: true)
        XCTAssertTrue(scan.retryScan(at: pauses.until("peer", revision: 1)))
        XCTAssertEqual(scan.tick(now: 200, linked: false, background: true).next, 300_107)
        XCTAssertTrue(scan.retryScan(at: pauses.until("peer", revision: 2)))
        XCTAssertFalse(scan.retryScan(at: 30_000))
        XCTAssertTrue(scan.tick(now: 10_106, linked: false, background: true) == (.none, 10_107))
        XCTAssertTrue(scan.tick(now: 10_107, linked: false, background: true) == (.start, Int64.max))
        XCTAssertEqual(scan.tick(now: 300_107, linked: false, background: true).action, .none)
        scan.reset(restoringAt: 400_000)
        XCTAssertTrue(scan.tick(now: 400_001, linked: false, background: false) == (.none, 402_000))
        scan.reset()
        XCTAssertEqual(scan.tick(now: 400_002, linked: false, background: true).action, .start)
    }
}
