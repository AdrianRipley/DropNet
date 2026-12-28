// SPDX-License-Identifier: GPL-3.0-or-later
import DropNetCore

/// A random label for every address or system identifier of a neighbour. Only the label leaves the link, and only
/// until the app stops: the node uses it to share space fairly.
public struct Labels {
    private let capacity: Int
    private var labels: [String: String] = [:]
    private var order: [String] = []

    public init(capacity: Int = 256) { precondition(capacity > 0); self.capacity = capacity }

    public mutating func label(for address: String) -> String {
        order.removeAll { $0 == address }
        order.append(address)
        if let known = labels[address] { return known }
        if order.count > capacity { labels[order.removeFirst()] = nil }
        let label = String(UInt64.random(in: 0 ... .max), radix: 16)
        labels[address] = label
        return label
    }

    public var count: Int { labels.count }
}

/// Room for encounters, shared by all links of the node. Neighbours never get the last place: it is for a call made
/// here, or a few devices that keep calling would decide whom this one meets.
public final class LinkSlots {
    public let limit: Int
    public private(set) var used = 0
    private var incoming = 0

    public init(limit: Int = 3) { precondition(limit > 1); self.limit = limit }

    public func take(incoming guest: Bool) -> Bool {
        guard used < limit, !guest || incoming < limit - 1 else { return false }
        used += 1
        if guest { incoming += 1 }
        return true
    }

    public func giveBack(incoming guest: Bool) {
        used -= 1
        if guest { incoming -= 1 }
        precondition(incoming >= 0 && used >= incoming)
    }
}

/// One link with each neighbour. When two call each other at the same moment, both refuse: the random part of the
/// pause decides who comes first the next time.
public enum OneLink {
    public static func mayCall<ID: Hashable>(_ neighbour: ID, calling: ID?, guests: Set<ID>) -> Bool {
        calling == nil && !guests.contains(neighbour)
    }

    public static func mayWelcome<ID: Hashable>(_ neighbour: ID, calling: ID?) -> Bool { calling != neighbour }
}

/// Whose place a new connection gets when those for incoming links are taken: the oldest one that has not said a valid
/// HELLO for two seconds.
public func silentGuest<ID>(_ guests: [(id: ID, since: Int64, greeted: Bool)], now: Int64) -> ID? {
    guests.filter { !$0.greeted && now - $0.since >= 2_000 }.min { $0.since < $1.since }?.id
}

/// A Bluetooth connection carries one link, from the first subscription on. The system does not tell the end of a
/// subscription from the end of the connection: a neighbour that subscribes again within `gap` is taken to be still on
/// the same connection, because a new one takes longer and comes after a pause. This is a guess, not a proof.
public struct UsedConnections<ID: Hashable> {
    public enum Answer: Equatable {
        /// May open a link.
        case new
        /// The system says again what is already known: nothing to do.
        case duplicate
        /// This connection has already had its link, or there are too many: say goodbye.
        case refused
    }

    private let gap: Int64
    private let capacity: Int
    /// When the subscription ended; `max` while it lasts.
    private var ends: [ID: Int64] = [:]

    public init(gap: Int64 = 2_000, capacity: Int = 32) { self.gap = gap; self.capacity = capacity }

    public var count: Int { ends.count }

    public mutating func subscribed(_ neighbour: ID, now: Int64) -> Answer {
        ends = ends.filter { $0.value > now - gap }
        let known = ends[neighbour]
        if known == .max { return .duplicate }
        guard known != nil || ends.count < capacity else { return .refused }
        ends[neighbour] = .max
        return known == nil ? .new : .refused
    }

    public mutating func unsubscribed(_ neighbour: ID, now: Int64) { if ends[neighbour] != nil { ends[neighbour] = now } }

    public mutating func clear() { ends = [:] }
}

/// The end of a Bluetooth link started here. Only this side can disconnect, and a write is lost if the connection ends
/// before it has been confirmed: an end that is wanted waits for the confirmation, but not for ever.
public struct CallEnd {
    private static let patience: Int64 = 5_000
    private var reason: String?
    private var since: Int64 = 0

    public init() {}

    /// Nothing more is sent or read.
    public var pending: Bool { reason != nil }

    /// The reason when the connection can be ended now, nil when the end has to wait.
    public mutating func want(_ reason: String, writing: Bool, now: Int64) -> String? {
        guard self.reason == nil else { return nil }
        guard writing else { return reason }
        self.reason = reason
        since = now
        return nil
    }

    /// The write has been confirmed or refused.
    public func confirmed() -> String? { reason }

    public func late(now: Int64) -> String? { now - since >= Self.patience ? reason : nil }
}

/// Whom to call on the local network, and who may call.
///
/// Names are random and anybody can announce any number of them, with addresses of others too. Of two nodes that see
/// each other the one with the smaller name calls first; the other asks as if it were `yield` earlier. A name is
/// forgotten after three calls in a row that failed or ten minutes after it was last confirmed; what the system still
/// lists can then come back. Addresses never leave the link.
public struct NetworkPeers {
    public static let version = "4"
    private struct Peer { let seen: Int64; var confirmed: Int64; var address: String?; var failures = 0 }
    private static let old: Int64 = 600_000
    public let capacity: Int
    private var me: String
    private let yield: Int64
    private var peers: [String: Peer] = [:]
    /// Names whose calls failed, and until when they are not taken back.
    private var forgotten: [String: Int64] = [:]
    private var pause = ReconnectPause()
    private var refused = ReconnectPause()

    public init(me: String, capacity: Int = 64, yield: Int64 = 15_000) { self.me = me; self.capacity = capacity; self.yield = yield }

    public var names: Set<String> { Set(peers.keys) }

    public func accepts(name: String, version: String?) -> Bool {
        version == Self.version && name != me && !name.isEmpty && name.utf8.count <= 63
    }

    /// Rotate the local name when browsing resumes, keeping the pauses from recent calls.
    public mutating func announce(as name: String) {
        me = name
        peers = [:]
        forgotten = [:]
    }

    /// What the system lists now, also when nothing has changed: names already known stay, new ones fill the places left.
    public mutating func listed(_ names: Set<String>, now: Int64) {
        peers = peers.filter { names.contains($0.key) && now - $0.value.confirmed < Self.old }
        forgotten = forgotten.filter { names.contains($0.key) && now < $0.value }
        for name in names where peers.count < capacity && name != me && peers[name] == nil && forgotten[name] == nil {
            peers[name] = Peer(seen: now, confirmed: now)
        }
    }

    /// A neighbour to call now, if any. `busy`: addresses with an open link.
    public func next(now: Int64, revision: Int64, busy: Set<String>) -> String? {
        peers.keys.filter { due($0, now: now, revision: revision, busy: busy) }.randomElement()
    }

    /// `name` has been found at `address` just now: whether to call it there.
    public mutating func resolved(_ name: String, address: String, now: Int64, revision: Int64, busy: Set<String>) -> Bool {
        guard peers[name] != nil else { return false }
        peers[name]?.address = address
        peers[name]?.confirmed = now
        return due(name, now: now, revision: revision, busy: busy)
    }

    private func due(_ name: String, now: Int64, revision: Int64, busy: Set<String>) -> Bool {
        guard let peer = peers[name], !busy.contains(peer.address ?? "") else { return false }
        // The side that waits lets the other call first after a pause too.
        let time = me < name ? now : now - yield
        guard time >= peer.seen, !pause.blocked("name:" + name, now: time, revision: revision) else { return false }
        if let address = peer.address, pause.blocked("address:" + address, now: time, revision: revision) { return false }
        return true
    }

    public func failures(_ name: String) -> Int { peers[name]?.failures ?? 0 }

    /// A call made here is over. A failure counts only against the name: anybody can announce the address of a good
    /// neighbour.
    public mutating func ended(_ name: String, address: String?, now: Int64, revision: Int64, outcome: Outcome, jitter: Int64 = 0) {
        pause.record("name:" + name, now: now, revision: revision, outcome: outcome, jitter: jitter)
        if outcome != .failed {
            peers[name]?.failures = 0
            if let address {
                pause.record("address:" + address, now: now, revision: revision, outcome: outcome, jitter: jitter)
                refused.clear(address)
            }
        } else if let failures = peers[name]?.failures {
            peers[name]?.failures = failures + 1
            if failures + 1 >= 3 {
                peers[name] = nil
                forgotten[name] = now + Self.old
            }
        }
    }

    public func mayEnter(_ address: String, now: Int64, busy: Set<String>) -> Bool {
        !busy.contains(address) && !refused.blocked(address, now: now, revision: 0)
    }

    /// A link that somebody else started is over: it sets no pause for the calls made here.
    public mutating func guestLeft(_ address: String, now: Int64, outcome: Outcome) {
        if outcome == .failed { refused.record(address, now: now, revision: 0, outcome: .failed) } else { refused.clear(address) }
    }
}
