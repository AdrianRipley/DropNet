// SPDX-License-Identifier: GPL-3.0-or-later
import DropNetCore
import Foundation

public enum ReportSystem: String { case iOS, iPadOS, macOS }
public enum LinkRole: String { case central, peripheral, client, server }

/// The last events of the links for the test report, with times relative to the start of the app. Callers write only
/// words chosen in the code and numbers: never names, texts, keys, ids, addresses or absolute times.
public final class EventLog {
    private let capacity: Int
    private let elapsed: () -> Int64
    private var start: Int64
    private var entries: [(local: String, share: String?)] = []
    public var lines: [String] { entries.map(\.local) }

    public init(capacity: Int = 200, elapsed: @escaping () -> Int64) {
        precondition(capacity > 0)
        self.capacity = capacity; self.elapsed = elapsed; start = elapsed()
    }

    public func add(_ event: String) {
        append(event, share: nil)
    }

    /// Keep diagnostic detail local. The shareable line uses only fixed roles, outcomes, counts and setup details.
    public func ended(_ role: LinkRole, driver: LinkDriver?, outcome: Outcome, reason: String, mtu: Int? = nil,
                      setup: LinkSetup? = nil) {
        let now = elapsed()
        let kind = role.rawValue + (mtu.map { " mtu=\($0)" } ?? "")
        let detail = driver?.summary(kind, now: now, reason: reason) ?? "\(kind) \(reason)"
        var safe = driver?.summary(role.rawValue, now: now, reason: String(describing: outcome)) ?? "\(role.rawValue) \(outcome)"
        if outcome == .failed, let setup {
            safe += " stage=\(setup.stage.rawValue) elapsed=\(setup.bucket(at: now))"
        }
        append(detail, share: safe)
    }

    private func append(_ event: String, share: String?) {
        if entries.count == capacity { entries.removeFirst() }
        let stamp = String(format: "+%.1f s ", Double(elapsed() - start) / 1000)
        entries.append((stamp + String(event.prefix(200)), share.map { stamp + $0 }))
    }

    public func report(version: String, system: ReportSystem, major: Int, carrier: Bool, requested: Bool,
                       links: LinkStatus, counters: [String: Int64]) -> String {
        let version = version.allSatisfy { "0123456789. ()".contains($0) } ? version : "?"
        let header = [
            "DropNet \(version)", "\(system.rawValue) \(major)", "role=\(carrier ? "carrier" : "participant")",
            "requested=\(requested)", "bluetooth_search=\(links.search)", "bluetooth_advertising=\(links.advertising)",
            "network=\(links.network)", "connections=\(links.connections)", "elapsed_s=\((elapsed() - start) / 1000)"
        ]
        return testReport(header: header, counters: counters.filter { Node.counterNames.contains($0.key) },
                          events: entries.compactMap(\.share))
    }

    func clear() {
        entries.removeAll()
        start = elapsed()
    }
}

/// The whole report as the user reads it before sharing it.
func testReport(header: [String], counters: [String: Int64], events: [String]) -> String {
    (header + [""] + counters.sorted { $0.key < $1.key }.map { "\($0.key)=\($0.value)" } + [""] + events)
        .joined(separator: "\n") + "\n"
}
