// SPDX-License-Identifier: GPL-3.0-or-later
import Foundation

/// The last events of the links for the test report, with times relative to the start of the app. Callers write only
/// words chosen in the code and numbers: never names, texts, keys, ids, addresses or absolute times.
public final class EventLog {
    private let capacity: Int
    private let elapsed: () -> Int64
    private var start: Int64
    public private(set) var lines: [String] = []

    public init(capacity: Int = 200, elapsed: @escaping () -> Int64) {
        precondition(capacity > 0)
        self.capacity = capacity; self.elapsed = elapsed; start = elapsed()
    }

    public func add(_ event: String) {
        if lines.count == capacity { lines.removeFirst() }
        lines.append(String(format: "+%.1f s ", Double(elapsed() - start) / 1000) + String(event.prefix(200)))
    }

    func clear() {
        lines.removeAll()
        start = elapsed()
    }
}

/// The whole report as the user reads it before sharing it.
public func testReport(header: [String], counters: [String: Int64], events: [String]) -> String {
    (header + [""] + counters.sorted { $0.key < $1.key }.map { "\($0.key)=\($0.value)" } + [""] + events)
        .joined(separator: "\n") + "\n"
}
