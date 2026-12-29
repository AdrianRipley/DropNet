// SPDX-License-Identifier: GPL-3.0-or-later

/// The limit is shared by Bluetooth discovery after a call and TCP connection setup. It is unmeasured.
public struct LinkSetup {
    public static let limit: Int64 = 15_000
    public enum Stage: String { case lookup, connect, services, characteristics, subscribe, session, exchange }
    public let started: Int64
    public var stage: Stage

    public init(started: Int64, stage: Stage = .connect) {
        self.started = started
        self.stage = stage
    }

    public func timedOut(at now: Int64) -> Bool { now - started >= Self.limit }

    func bucket(at now: Int64) -> String {
        switch now - started {
        case ..<1_000: return "<1s"
        case ..<5_000: return "1-4s"
        case ..<Self.limit: return "5-14s"
        default: return "15s+"
        }
    }
}

public enum NetworkPart {
    case off, starting, on, denied, failed

    public static func shouldRun(wanted: Bool, onScreen: Bool, onlyOnScreen: Bool) -> Bool {
        wanted && (onScreen || !onlyOnScreen)
    }

    public static func state(running: Bool, listening: NetworkPart, browsing: NetworkPart) -> LinkState {
        guard running else { return .off }
        switch (listening, browsing) {
        case (.denied, _), (_, .denied): return .denied
        case (.on, .on): return .on
        case (.failed, .on): return .lookingOnly
        case (.failed, _), (_, .failed): return .failed
        default: return .starting
        }
    }
}

public enum BluetoothDecision {
    /// A restored scan with other filters or outstanding connections must be replaced.
    public static func keepScan(serviceOnly: Bool, hasConnections: Bool, scanning: Bool) -> Bool {
        serviceOnly && !hasConnections && scanning
    }

    public static func announcement(power: LinkState, advertising: Bool?) -> LinkState {
        guard power == .on else { return power }
        guard let advertising else { return .starting }
        return advertising ? .on : .failed
    }
}

public enum ChatIssue { case paused, denied, poweredOff, unavailable, quiet }

extension LinkStatus {
    public func chatIssue(participating: Bool, waiting: Bool, recent: Bool) -> ChatIssue? {
        guard participating else { return .paused }
        if search == .denied || advertising == .denied { return .denied }
        if search == .poweredOff || advertising == .poweredOff { return .poweredOff }
        guard waiting, connections == 0 else { return nil }
        if bluetoothAvailable || network == .on || network == .lookingOnly { return recent ? nil : .quiet }
        if search == .starting || advertising == .starting || network == .starting { return nil }
        return .unavailable
    }
}
