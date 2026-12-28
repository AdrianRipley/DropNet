// SPDX-License-Identifier: GPL-3.0-or-later

/// When to look for Bluetooth neighbours. On screen: a window, then a pause, more often for a while after a neighbour
/// was seen. A scan reports each neighbour once, so starting it again is also what finds the same neighbour later.
/// In the background timers stop with the app and the system slows the scan down by itself: there it stays on whenever
/// no link is up. Values are estimates, not measured on devices; the window is longer than on Android because a phone
/// that saves power announces itself about once a second.
public struct ScanSchedule {
    public enum Action: Equatable { case none, start, stop }

    private let window, pause, boostWindow, boostPause, boost: Int64
    private var since: Int64 = 0
    private var pausedAt: Int64?
    private var boostUntil: Int64 = .min
    private var retry: Int64 = .max
    private var boosted = false
    public private(set) var scanning = false

    public init(window: Int64 = 2_000, pause: Int64 = 9_000, boostWindow: Int64 = 4_000, boostPause: Int64 = 4_000,
                boost: Int64 = 60_000) {
        precondition(window > 0 && pause > 0 && boostWindow > 0 && boostPause > 0 && boost >= 0)
        self.window = window; self.pause = pause; self.boostWindow = boostWindow; self.boostPause = boostPause
        self.boost = boost
    }

    /// A neighbour is around, or there is something new for those around.
    public mutating func hurry(now: Int64) { boostUntil = now + boost }

    /// Keep a restored scan only when the system is still looking for the right service.
    public mutating func reset(restoringAt now: Int64? = nil) {
        scanning = now != nil
        since = now ?? 0
        boosted = false
        pausedAt = nil
        retry = .max
    }

    /// Background discoveries are coalesced. Restart once when the first blocked peer can be called.
    public mutating func retryScan(at time: Int64) -> Bool {
        guard scanning, time < retry else { return false }
        retry = time
        return true
    }

    /// What to do now and when to ask again. No timer is needed for .max.
    public mutating func tick(now: Int64, linked: Bool, background: Bool) -> (action: Action, next: Int64) {
        if linked || !background { retry = .max }
        if linked {
            let action: Action = scanning ? .stop : .none
            if scanning { scanning = false; pausedAt = now }
            return (action, .max)
        }
        if background {
            if scanning && now < retry { return (.none, retry) }
            retry = .max
            scanning = true; since = now; boosted = false
            return (.start, .max)
        }
        if scanning {
            let end = since + (boosted ? boostWindow : window)
            if now < end { return (.none, end) }
            scanning = false; pausedAt = now
            return (.stop, now + (now < boostUntil ? boostPause : pause))
        }
        if let pausedAt {
            let end = pausedAt + (now < boostUntil ? boostPause : pause)
            if now < end { return (.none, end) }
        }
        scanning = true; since = now; boosted = now < boostUntil
        return (.start, now + (boosted ? boostWindow : window))
    }
}
