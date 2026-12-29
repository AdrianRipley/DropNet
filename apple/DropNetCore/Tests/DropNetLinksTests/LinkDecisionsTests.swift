// SPDX-License-Identifier: GPL-3.0-or-later
import XCTest
@testable import DropNetLinks

final class LinkDecisionsTests: XCTestCase {
    func testBluetoothRestorationAndAnnouncement() {
        for filtered in [true, false] {
            for connected in [true, false] {
                for scanning in [true, false] {
                    let keep = BluetoothDecision.keepScan(serviceOnly: filtered, hasConnections: connected, scanning: scanning)
                    XCTAssertEqual(keep, filtered && !connected && scanning)
                }
            }
        }
        for state: LinkState in [.off, .starting, .unsupported, .denied, .poweredOff] {
            XCTAssertEqual(BluetoothDecision.announcement(power: state, advertising: true), state)
        }
        XCTAssertEqual(BluetoothDecision.announcement(power: .on, advertising: nil), .starting)
        XCTAssertEqual(BluetoothDecision.announcement(power: .on, advertising: false), .failed)
        XCTAssertEqual(BluetoothDecision.announcement(power: .on, advertising: true), .on)
    }

    func testNetworkConsentForegroundAndPartialFailures() {
        XCTAssertFalse(NetworkPart.shouldRun(wanted: false, onScreen: true, onlyOnScreen: false))
        XCTAssertFalse(NetworkPart.shouldRun(wanted: true, onScreen: false, onlyOnScreen: true))
        XCTAssertTrue(NetworkPart.shouldRun(wanted: true, onScreen: true, onlyOnScreen: true))
        XCTAssertTrue(NetworkPart.shouldRun(wanted: true, onScreen: false, onlyOnScreen: false))
        let status = NetworkPart.state
        XCTAssertEqual(status(false, .on, .on), .off)
        XCTAssertEqual(status(true, .starting, .on), .starting)
        XCTAssertEqual(status(true, .on, .on), .on)
        XCTAssertEqual(status(true, .failed, .on), .lookingOnly)
        XCTAssertEqual(status(true, .on, .failed), .failed)
        XCTAssertEqual(status(true, .failed, .denied), .denied)
        XCTAssertEqual(status(true, .denied, .on), .denied)
    }

    func testChatReasonDistinguishesQuietFromUnavailableAndPaused() {
        var links = LinkStatus()
        func issue(_ waiting: Bool = true, recent: Bool = false) -> ChatIssue? {
            links.chatIssue(participating: true, waiting: waiting, recent: recent)
        }
        XCTAssertEqual(issue(), .unavailable)
        links.search = .starting
        XCTAssertNil(issue())
        links.network = .lookingOnly
        XCTAssertEqual(issue(), .quiet)
        XCTAssertNil(issue(false))
        XCTAssertNil(issue(recent: true))
        links.connections = 1
        XCTAssertNil(issue())
        links.search = .poweredOff
        XCTAssertEqual(issue(false), .poweredOff)
        links.advertising = .denied
        XCTAssertEqual(issue(), .denied)
        XCTAssertEqual(links.chatIssue(participating: false, waiting: true, recent: false), .paused)
    }

    func testFailedSetupExportsOnlyStageAndDurationBucket() {
        var clock: Int64 = 20_000
        let log = EventLog { clock }
        var setup = LinkSetup(started: clock)
        XCTAssertEqual(setup.stage, .connect)
        for (elapsed, bucket) in [(0, "<1s"), (999, "<1s"), (1000, "1-4s"), (4999, "1-4s"),
                                  (5000, "5-14s"), (14999, "5-14s"), (15000, "15s+")] {
            clock = setup.started + Int64(elapsed)
            XCTAssertEqual(setup.timedOut(at: clock), elapsed >= 15000)
            XCTAssertEqual(setup.bucket(at: clock), bucket)
        }
        for stage: LinkSetup.Stage in [.lookup, .connect, .services, .characteristics, .subscribe, .session, .exchange] {
            setup.stage = stage
            log.ended(.central, driver: nil, outcome: .failed, reason: "private", mtu: 244, setup: setup)
            let report = log.report(version: "1", system: .iOS, major: 17, carrier: false, requested: true,
                                    links: LinkStatus(), counters: [:])
            XCTAssertTrue(report.hasSuffix("central failed stage=\(stage.rawValue) elapsed=15s+\n"))
            XCTAssertFalse(report.contains("private") || report.contains("244"))
            XCTAssertTrue(log.lines.last?.hasSuffix("mtu=244 private") == true)
        }
    }
}
