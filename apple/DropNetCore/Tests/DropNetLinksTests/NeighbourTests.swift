// SPDX-License-Identifier: GPL-3.0-or-later
import DropNetCore
import XCTest
@testable import DropNetLinks

final class NeighbourTests: XCTestCase {
    func testLabelsAreStableRandomAndBounded() {
        var labels = Labels(capacity: 2)
        let a = labels.label(for: "a")
        XCTAssertEqual(labels.label(for: "a"), a)
        XCTAssertFalse(a.contains("a-address"))
        XCTAssertNotEqual(labels.label(for: "b"), a)
        _ = labels.label(for: "a")
        _ = labels.label(for: "c") // forgets b, the one not used for longest
        XCTAssertEqual(labels.count, 2)
        XCTAssertEqual(labels.label(for: "a"), a)
        var others = Labels()
        XCTAssertNotEqual(others.label(for: "a"), a)
    }

    func testNeighboursNeverGetTheLastPlace() {
        let slots = LinkSlots()
        XCTAssertTrue(slots.take(incoming: true)); XCTAssertTrue(slots.take(incoming: true))
        XCTAssertFalse(slots.take(incoming: true), "the last one is for a call made here")
        XCTAssertTrue(slots.take(incoming: false)); XCTAssertFalse(slots.take(incoming: false))
        slots.giveBack(incoming: true)
        XCTAssertTrue(slots.take(incoming: true)); XCTAssertEqual(slots.used, 3)
        slots.giveBack(incoming: false)
        XCTAssertFalse(slots.take(incoming: true))
    }

    func testOneLinkWithEachNeighbour() {
        XCTAssertTrue(OneLink.mayCall(1, calling: nil, guests: [2, 3]), "guests do not prevent calls")
        XCTAssertFalse(OneLink.mayCall(1, calling: nil, guests: [1]))
        XCTAssertFalse(OneLink.mayCall(1, calling: 2, guests: []), "one call at a time")
        XCTAssertFalse(OneLink.mayWelcome(1, calling: 1))
        XCTAssertTrue(OneLink.mayWelcome(1, calling: 2)); XCTAssertTrue(OneLink.mayWelcome(1, calling: nil))
    }

    func testASilentGuestLosesItsPlace() {
        let guests = [(id: "greeted", since: Int64(0), greeted: true), (id: "newer", since: 1_500, greeted: false),
                      (id: "older", since: 1_000, greeted: false)]
        XCTAssertNil(silentGuest(guests, now: 2_999))
        XCTAssertEqual(silentGuest(guests, now: 3_000), "older")
        XCTAssertEqual(silentGuest(guests, now: 9_000), "older")
    }

    // MARK: Local network

    func testWaitForVersionFourBeforeResolving() {
        let peers = NetworkPeers(me: "self")
        XCTAssertFalse(peers.accepts(name: "peer", version: nil))
        XCTAssertFalse(peers.accepts(name: "peer", version: "3"))
        XCTAssertFalse(peers.accepts(name: "self", version: "4"))
        XCTAssertFalse(peers.accepts(name: "", version: "4"))
        XCTAssertFalse(peers.accepts(name: String(repeating: "b", count: 64), version: "4"))
        XCTAssertTrue(peers.accepts(name: "peer", version: "4"))
    }

    private func due(_ peers: NetworkPeers, _ now: Int64, revision: Int64 = 1, busy: Set<String> = []) -> String? {
        peers.next(now: now, revision: revision, busy: busy)
    }

    func testTheSmallerNameCallsFirst() {
        var low = NetworkPeers(me: "1"), high = NetworkPeers(me: "2")
        low.listed(["1", "2"], now: 0); high.listed(["1", "2"], now: 0)
        XCTAssertEqual(low.names, ["2"], "not itself")
        XCTAssertEqual(due(low, 0), "2")
        XCTAssertNil(due(high, 14_999)); XCTAssertEqual(due(high, 15_000), "1")
        for outcome in [Outcome.moved, .idle] {
            low.ended("2", address: "B", now: 100_000, revision: 1, outcome: outcome)
            high.ended("1", address: "A", now: 100_000, revision: 1, outcome: outcome)
            let end: Int64 = outcome == .moved ? 110_000 : 1_000_000
            XCTAssertNil(due(low, end - 1)); XCTAssertEqual(due(low, end), "2")
            XCTAssertNil(due(high, end + 14_999)); XCTAssertEqual(due(high, end + 15_000), "1", "after a pause too")
        }
        XCTAssertEqual(due(low, 110_000, revision: 2), "2", "something new to offer")
    }

    func testTheAddressIsTakenIntoAccountOnceItIsKnown() {
        var peers = NetworkPeers(me: "0")
        peers.listed(["1"], now: 0)
        XCTAssertTrue(peers.resolved("1", address: "A", now: 0, revision: 1, busy: ["B"]))
        XCTAssertFalse(peers.resolved("1", address: "A", now: 0, revision: 1, busy: ["A"]), "its link is open")
        XCTAssertNil(due(peers, 0, busy: ["A"]))
        peers.ended("1", address: "A", now: 0, revision: 1, outcome: .idle)
        // The same device with a new name.
        peers.listed(["2"], now: 1_000)
        XCTAssertEqual(due(peers, 1_000), "2", "not known yet")
        XCTAssertFalse(peers.resolved("2", address: "A", now: 1_000, revision: 1, busy: []))
        XCTAssertNil(due(peers, 1_000))
        XCTAssertFalse(peers.resolved("gone", address: "C", now: 1_000, revision: 1, busy: []))
    }

    func testFailedAnnouncementCannotPauseAnAddressWithTheSameSpelling() {
        var peers = NetworkPeers(me: "0")
        peers.listed(["1","2"], now: 0)
        peers.ended("1", address: nil, now: 0, revision: 1, outcome: .failed)
        XCTAssertTrue(peers.resolved("2", address: "1", now: 0, revision: 1, busy: []))
        XCTAssertFalse(peers.resolved("1", address: "other", now: 0, revision: 1, busy: []))
    }

    func testRotatingTheLocalNamePreservesRecentPauses() {
        var peers = NetworkPeers(me: "0")
        peers.listed(["2"], now: 0)
        peers.ended("2", address: "A", now: 0, revision: 1, outcome: .idle)
        peers.guestLeft("B", now: 0, outcome: .failed)
        peers.announce(as: "1")
        peers.listed(["1", "3"], now: 1_000)
        XCTAssertEqual(peers.names, ["3"])
        XCTAssertFalse(peers.resolved("3", address: "A", now: 1_000, revision: 1, busy: []))
        XCTAssertFalse(peers.mayEnter("B", now: 1_000, busy: []))
        XCTAssertEqual(due(peers, 900_000), "3")
    }

    func testNamesWhoseCallsFailAreForgotten() {
        var peers = NetworkPeers(me: "0")
        peers.listed(["1"], now: 0)
        peers.ended("1", address: "A", now: 0, revision: 1, outcome: .failed)
        XCTAssertNil(due(peers, 9_999)); XCTAssertEqual(due(peers, 10_000), "1")
        XCTAssertEqual(peers.failures("1"), 1)
        XCTAssertTrue(peers.mayEnter("A", now: 0, busy: []), "it can be the address of somebody else")
        peers.ended("1", address: "A", now: 10_000, revision: 1, outcome: .moved)
        XCTAssertEqual(peers.failures("1"), 0)
        for now in [Int64(1), 2, 3] {
            XCTAssertEqual(peers.names, ["1"], "only three in a row")
            peers.ended("1", address: nil, now: now, revision: 1, outcome: .failed)
        }
        XCTAssertEqual(peers.names, [])
        peers.listed(["1"], now: 600_002); XCTAssertEqual(peers.names, [], "still listed by the system")
        peers.listed(["1"], now: 600_003); XCTAssertEqual(peers.names, ["1"])
    }

    func testNamesNotConfirmedAreForgotten() {
        var peers = NetworkPeers(me: "0", capacity: 2)
        peers.listed(["1", "2"], now: 0)
        _ = peers.resolved("1", address: "A", now: 100_000, revision: 1, busy: [])
        peers.listed(["1", "2", "3"], now: 599_999)
        XCTAssertEqual(peers.names, ["1", "2"])
        peers.listed(["1", "3"], now: 600_000)
        XCTAssertEqual(peers.names, ["1", "3"])
        peers.listed(["3", "4", "5"], now: 700_000)
        XCTAssertTrue(peers.names.contains("3")); XCTAssertEqual(peers.names.count, 2)
        // What was known of an old name is not kept: its address can belong to somebody else now.
        XCTAssertTrue(peers.resolved("3", address: "C", now: 700_000, revision: 1, busy: []))
        peers.listed(["3"], now: 1_299_999); XCTAssertNil(peers.next(now: 1_299_999, revision: 1, busy: ["C"]))
        // Old, but the system still lists it: it starts again and does not stay forgotten.
        peers.listed(["3"], now: 1_300_000)
        XCTAssertEqual(peers.next(now: 1_300_000, revision: 1, busy: ["C"]), "3")
    }

    func testANameLeftOutGetsThePlaceOfOneThatLeaves() {
        var peers = NetworkPeers(me: "me")
        var all = Set((0..<65).map { "n\($0)" })
        peers.listed(all.union(["me"]), now: 0)
        XCTAssertEqual(peers.names.count, 64)
        let known = peers.names, left = all.subtracting(known)
        all.remove(known.first!)
        peers.listed(all, now: 1)
        XCTAssertEqual(peers.names, known.subtracting([known.first!]).union(left))
    }

    func testAGuestThatFailedWaits() {
        var peers = NetworkPeers(me: "0")
        XCTAssertFalse(peers.mayEnter("A", now: 0, busy: ["A"]), "one link for each address")
        peers.guestLeft("A", now: 0, outcome: .failed)
        XCTAssertFalse(peers.mayEnter("A", now: 9_999, busy: [])); XCTAssertTrue(peers.mayEnter("A", now: 10_000, busy: []))
        XCTAssertTrue(peers.mayEnter("B", now: 0, busy: []))
        (0..<9).forEach { _ in peers.guestLeft("A", now: 10_000, outcome: .failed) }
        XCTAssertFalse(peers.mayEnter("A", now: 309_999, busy: [])); XCTAssertTrue(peers.mayEnter("A", now: 310_000, busy: []))
        peers.guestLeft("A", now: 20_000, outcome: .idle)
        XCTAssertTrue(peers.mayEnter("A", now: 20_000, busy: []), "a completed encounter clears it")
        peers.guestLeft("A", now: 20_000, outcome: .failed)
        XCTAssertTrue(peers.mayEnter("A", now: 30_000, busy: []), "and starts again from ten seconds")
        // It is no pause for the calls made here.
        peers.listed(["1"], now: 20_000)
        XCTAssertTrue(peers.resolved("1", address: "A", now: 20_000, revision: 1, busy: []))
        peers.ended("1", address: "A", now: 21_000, revision: 1, outcome: .moved)
        XCTAssertTrue(peers.mayEnter("A", now: 21_000, busy: []))
    }

    func testLocalTargetRequiresAnUnescapedDomainBoundary() {
        XCTAssertTrue(localTarget("peer.LOCAL."))
        XCTAssertTrue(localTarget("peer\\.name.local."))
        XCTAssertFalse(localTarget("peer\\.local."))
        XCTAssertFalse(localTarget(".local."))
        XCTAssertFalse(localTarget("peer.local.example."))
    }

    func testOnlyAddressesOfTheOwnSubnets() throws {
        let home = try XCTUnwrap(Subnet(interface: 4, address: [192, 168, 1, 7], mask: [255, 255, 255, 0]))
        let odd = try XCTUnwrap(Subnet(interface: 5, address: [10, 0, 20, 1], mask: [255, 255, 240, 0]))
        let half = [UInt8](repeating: 255, count: 8) + [UInt8](repeating: 0, count: 8)
        // The kernel of Apple can write the number of the interface inside a link-local address.
        let link = try XCTUnwrap(Subnet(interface: 4, address: [0xFE, 0x80, 0, 4] + [UInt8](repeating: 0, count: 11) + [7], mask: half))
        let all = [home, odd, link]
        XCTAssertNil(Subnet(interface: 0, address: home.own, mask: [255,255,255,0]))
        let mapped: [UInt8] = [0,0,0,0,0,0,0,0,0,0,255,255,192,168,1,8]
        XCTAssertEqual(localDestination(mapped, interface: 4, all), [192,168,1,8])
        XCTAssertNil(localDestination(mapped, interface: 4, [odd,link]), "the network changed during lookup")
        XCTAssertNil(localDestination(mapped, interface: 0, all))
        XCTAssertTrue(isOnLink([192, 168, 1, 8], interface: 4, all))
        XCTAssertTrue(isOnLink([192, 168, 1, 8], interface: nil, all))
        XCTAssertFalse(isOnLink([192, 168, 1, 8], interface: 5, all), "seen on another interface")
        XCTAssertFalse(isOnLink([192, 0, 2, 1], interface: 4, all)); XCTAssertFalse(isOnLink([192, 168, 2, 8], interface: 4, all))
        XCTAssertFalse(isOnLink([192, 168, 1, 7], interface: nil, all), "this device")
        XCTAssertTrue(isOnLink([10, 0, 31, 9], interface: 5, all)); XCTAssertFalse(isOnLink([10, 0, 32, 9], interface: 5, all))
        let other: [UInt8] = [0xFE, 0x80] + [UInt8](repeating: 0, count: 13) + [8]
        var scoped = other
        scoped[3] = 4
        XCTAssertEqual(localDestination(scoped, interface: 4, all),other)
        XCTAssertTrue(isOnLink(other, interface: 4, all)); XCTAssertFalse(isOnLink(other, interface: 5, all))
        XCTAssertTrue(isOnLink([0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 255, 255, 192, 168, 1, 8], interface: 4, all), "IPv4 inside IPv6")
        XCTAssertFalse(isOnLink([0x20, 1, 0xD, 0xB8] + [UInt8](repeating: 0, count: 12), interface: 4, all))
        XCTAssertFalse(isOnLink([], interface: nil, all)); XCTAssertFalse(isOnLink([192, 168, 1, 8], interface: 4, []))
        for mask in [[0, 0, 0, 0], [254, 0, 0, 0], [255, 0, 255, 0], [255, 255, 0]] as [[UInt8]] {
            XCTAssertNil(Subnet(interface: 1, address: [192, 168, 1, 7], mask: mask), "\(mask)")
        }
        XCTAssertEqual(addressName([0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 255, 255, 192, 168, 1, 8]), addressName([192, 168, 1, 8]))
        XCTAssertFalse(ownSubnets().contains { $0.own.first == 127 || $0.own.count == 16 && $0.own.dropLast().allSatisfy { $0 == 0 } })
    }

    func testIdentityIsNeverReplacedByMistake() {
        XCTAssertEqual(identityStep(.found, installed: true, unlocked: true), .use)
        XCTAssertEqual(identityStep(.found, installed: false, unlocked: true), .create, "left by an app that was removed")
        XCTAssertEqual(identityStep(.missing, installed: false, unlocked: true), .create)
        XCTAssertEqual(identityStep(.missing, installed: true, unlocked: true), .lost)
        XCTAssertEqual(identityStep(.missing, installed: true, unlocked: false), .unreadable)
        XCTAssertEqual(identityStep(.missing, installed: false, unlocked: false), .wait)
        for unlocked in [true, false] {
            XCTAssertEqual(identityStep(.refused, installed: true, unlocked: unlocked), .unreadable)
            // A node opened now would make files, and the keys of an app that was removed would then be taken for its own.
            XCTAssertEqual(identityStep(.refused, installed: false, unlocked: unlocked), .wait)
        }
    }

    func testAConnectionCarriesOneLink() {
        var used = UsedConnections<Int>(capacity: 2)
        XCTAssertEqual(used.subscribed(1, now: 0), .new)
        XCTAssertEqual(used.subscribed(1, now: 1_000_000), .duplicate, "still subscribed")
        XCTAssertEqual(used.subscribed(2, now: 1_000_000), .new)
        XCTAssertEqual(used.subscribed(3, now: 1_000_000), .refused, "too many")
        used.unsubscribed(1, now: 1_000_000)
        XCTAssertEqual(used.subscribed(1, now: 1_000_500), .refused, "same connection")
        XCTAssertEqual(used.subscribed(1, now: 1_000_600), .duplicate, "it has been told once")
        used.unsubscribed(1, now: 1_001_000)
        XCTAssertEqual(used.subscribed(1, now: 1_003_000), .new, "a new connection")
        used.unsubscribed(1, now: 1_003_000); used.unsubscribed(2, now: 1_003_000)
        XCTAssertEqual(used.subscribed(3, now: 1_010_000), .new)
        XCTAssertEqual(used.count, 1, "nothing is kept for neighbours that have left")
    }

    func testTheEndOfACallWaitsForTheLastWrite() {
        var idle = CallEnd()
        XCTAssertEqual(idle.want("done", writing: false, now: 0), "done")
        var end = CallEnd()
        XCTAssertNil(end.confirmed()); XCTAssertFalse(end.pending); XCTAssertNil(end.late(now: 99_000))
        XCTAssertNil(end.want("closed", writing: true, now: 100_000))
        XCTAssertTrue(end.pending)
        XCTAssertNil(end.want("other", writing: false, now: 100_000), "already waiting")
        XCTAssertNil(end.late(now: 104_999)); XCTAssertEqual(end.late(now: 105_000), "closed")
        XCTAssertEqual(end.confirmed(), "closed")
    }
}
