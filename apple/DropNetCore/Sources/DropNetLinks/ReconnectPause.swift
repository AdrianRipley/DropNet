// SPDX-License-Identifier: GPL-3.0-or-later
import DropNetCore

/// How long a neighbour is left alone after an encounter that was started here (docs/ARCHITECTURE.md, section 10);
/// ReconnectPause.kt and pauses.py have the same rules. Monotonic milliseconds, bounded memory.
public struct ReconnectPause {
    private struct State { let outcome: Outcome; let streak: Int; let shortEnd, end, revision: Int64 }
    private static let short: Int64 = 10_000, longest: Int64 = 300_000, idle: Int64 = 900_000
    private let capacity: Int
    private var states: [String: State] = [:]
    private var order: [String] = []

    public init(capacity: Int = 128) { precondition(capacity > 0); self.capacity = capacity }

    public var count: Int { states.count }

    /// `revision` is that of the start of the encounter: something new that came during it was perhaps not offered.
    /// `hidden`: others cannot find this device now, so it must look for them more often.
    @discardableResult
    public mutating func record(_ neighbour: String, now: Int64, revision: Int64, outcome: Outcome, jitter: Int64 = 0,
                                hidden: Bool = false) -> Int64 {
        var streak = 0
        if outcome == .failed, let previous = states[neighbour], previous.outcome == .failed { streak = min(previous.streak + 1, 5) }
        var pause = min(Self.short << Int64(streak), Self.longest)
        if outcome == .idle { pause = hidden ? Self.longest : Self.idle }
        clear(neighbour)
        // One that is over is not missed; among the others the oldest goes.
        if order.count >= capacity { clear(order.first { !blocked($0, now: now, revision: revision) } ?? order[0]) }
        order.append(neighbour)
        states[neighbour] = State(outcome: outcome, streak: streak, shortEnd: now + Self.short + jitter,
                                  end: now + pause + jitter, revision: revision)
        return pause + jitter
    }

    public func blocked(_ neighbour: String, now: Int64, revision: Int64) -> Bool {
        now < until(neighbour, revision: revision)
    }

    public func until(_ neighbour: String, revision: Int64) -> Int64 {
        guard let state = states[neighbour] else { return .min }
        return state.outcome == .idle && revision > state.revision ? state.shortEnd : state.end
    }

    public mutating func clear(_ neighbour: String) {
        if states.removeValue(forKey: neighbour) != nil { order.removeAll { $0 == neighbour } }
    }

    public mutating func clear() { states = [:]; order = [] }
}
