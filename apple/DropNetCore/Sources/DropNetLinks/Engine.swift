// SPDX-License-Identifier: GPL-3.0-or-later
import CoreFoundation
import DropNetCore
import Foundation

public enum LinkState: Equatable {
    case off, starting, on
    /// This device finds others but cannot be found by them.
    case lookingOnly
    /// Bluetooth is switched off.
    case poweredOff
    /// The user has not allowed it.
    case denied
    case unsupported, failed
}

/// UserDefaults.bool also accepts numbers and strings. Only an explicit Boolean choice survives a restart.
public func savedChoice(_ value: Any?) -> Bool {
    guard let number = value as? NSNumber, CFGetTypeID(number) == CFBooleanGetTypeID() else { return false }
    return number.boolValue
}

/// The central and peripheral can become available independently.
public protocol BluetoothTransport: Transport {
    var advertisingState: LinkState { get }
}

public struct LinkStatus: Equatable {
    public var search: LinkState = .off
    public var advertising: LinkState = .off
    public var network: LinkState = .off
    public var connections = 0
    public var bluetoothAvailable: Bool { search == .on || advertising == .on }

    /// A snapshot of availability, never a promise that a link will remain open.
    public func bluetoothCheck(at time: Date) -> (confirmed: Date?, stale: Date) {
        (bluetoothAvailable ? time : nil, time.addingTimeInterval(300))
    }

    public init() {}

    public init(_ bluetooth: BluetoothTransport, _ network: Transport, connections: Int) {
        search = bluetooth.state
        advertising = bluetooth.advertisingState
        self.network = network.state
        self.connections = connections
    }
}

/// One kind of link. Every call comes on the engine's queue.
public protocol Transport: AnyObject {
    var state: LinkState { get }
    func start()
    func stop()
    /// Forget temporary neighbour identifiers when this installation is erased.
    func forgetNeighbours()
    /// There is something new for the neighbours around.
    func hurry()
    /// The app is on screen, or no longer.
    func foreground(_ yes: Bool)
}

public extension Transport {
    func forgetNeighbours() {}
}

/// The node, its clock and its links on one serial queue. Everything except `init`, `ask` and `run` is called on it.
public final class Engine: @unchecked Sendable {
    public let queue: DispatchQueue
    public let log: EventLog
    public let slots: LinkSlots
    public let wall: () -> Int64
    public let elapsed: () -> Int64
    public private(set) var node: NodeAPI?
    public private(set) var transports: [Transport] = []
    /// Changes when there is something new to offer: long pauses end.
    public private(set) var revision: Int64 = 0
    public private(set) var participating = false
    /// No time is left in the background: only what a neighbour asks for is still done.
    public private(set) var held = false
    /// Called on the queue. The second when a link changes state.
    public var changed: ((Change) -> Void)?
    public var linksChanged: (() -> Void)?

    private let hidesOffScreen: Bool
    private var onScreen = false
    private let shortest: Int64
    private let hurryEvery: Int64
    private var next: Int64 = .max
    private var generation = 0
    private var installation = 0
    private var hurried: Int64?
    private var hurryWaiting = false
    private var maintainWaiting = false

    /// `hidesOffScreen`: other devices cannot find this one while the app is not on screen.
    public init(queue: DispatchQueue, wall: @escaping () -> Int64, elapsed: @escaping () -> Int64,
                hidesOffScreen: Bool = false, shortest: Int64 = 1_000, hurryEvery: Int64 = 10_000) {
        self.queue = queue; self.wall = wall; self.elapsed = elapsed
        self.hidesOffScreen = hidesOffScreen; self.shortest = shortest; self.hurryEvery = hurryEvery
        log = EventLog(elapsed: elapsed)
        slots = LinkSlots()
    }

    public struct NotReady: Error { public init() {} }

    public var hidden: Bool { hidesOffScreen && !onScreen }

    /// Runs `work` on the queue, then `done` on `answers`.
    public func ask<T>(_ work: @escaping (NodeAPI) throws -> T, answers: DispatchQueue = .main,
                       done: @escaping (Result<T, Error>) -> Void) {
        queue.async {
            let result = Result { () throws -> T in
                guard let node = self.node, !self.held else { throw NotReady() }
                return try work(node)
            }
            answers.async { done(result) }
        }
    }

    /// Runs long work in short steps, each in its own turn of the queue, so that links are served in between. `begin`
    /// returns the step to repeat until it gives nil. The answer is the last value and whether nothing is left to do:
    /// a step that fails, or the end of the time in the background, leaves what was done before.
    public func steps<T>(_ begin: @escaping (NodeAPI) throws -> () throws -> T?, answers: DispatchQueue = .main,
                         done: @escaping (Result<(last: T?, complete: Bool), Error>) -> Void) {
        queue.async {
            do {
                guard let node = self.node, !self.held else { throw NotReady() }
                self.go(on: node, try begin(node), nil) { answer in answers.async { done(answer) } }
            } catch { answers.async { done(.failure(error)) } }
        }
    }

    private func go<T>(on node: NodeAPI, _ step: @escaping () throws -> T?, _ last: T?,
                       _ done: @escaping (Result<(last: T?, complete: Bool), Error>) -> Void) {
        guard node === self.node else { done(.failure(NotReady())); return }
        guard !held else { done(.success((last, false))); return }
        do {
            guard let value = try step() else { done(.success((last, true))); return }
            queue.async { self.go(on: node, step, value, done) }
        } catch { done(last == nil ? .failure(error) : .success((last, false))) }
    }

    /// The time in the background is over. Returns when the work under way is finished, so that the app is not put to
    /// sleep with its database locked. Never call it on the queue.
    public func hold() { queue.sync { held = true } }

    /// The same, on the queue: nothing is under way off screen, and the system may put the app to sleep at any moment.
    public func rest() { if hidden { held = true } }

    public func run(_ work: @escaping (Engine) -> Void) { queue.async { work(self) } }

    public func add(_ transport: Transport) { transports.append(transport) }

    /// Starts to work with `node`; nil stops the links and lets the old one go, so that its database is closed.
    public func use(_ node: NodeAPI?) {
        self.node?.onChange = nil
        if node == nil { transports.forEach { $0.stop() } }
        installation += 1
        maintainWaiting = false
        hurryWaiting = false
        self.node = node
        node?.onChange = { [weak self] change in self?.nodeChanged(change) }
        generation += 1
        next = .max
        guard node != nil else { return }
        maintain()
        if participating { transports.forEach { $0.start() } }
    }

    public func participate(_ on: Bool) {
        guard on != participating else { return }
        participating = on
        guard node != nil else { return }
        transports.forEach { on ? $0.start() : $0.stop() }
    }

    public func forgetInstallation() {
        participate(false)
        use(nil)
        transports.forEach { $0.forgetNeighbours() }
        log.clear()
        revision = 0
        hurried = nil
    }

    public func foreground(_ yes: Bool) {
        onScreen = yes
        if yes { held = false }
        transports.forEach { $0.foreground(yes) }
        wake()
    }

    /// Timers do not run while the app or the device sleeps: call this when something wakes it.
    public func wake() { if node != nil, wall() >= next { maintain() } }

    /// A new encounter, or nil when the node wants none now. `neighbour` is a random label.
    public func open(initiator: Bool, neighbour: String, link: LinkKind, framing: Framing) -> LinkDriver? {
        wake()
        guard let node, let session = try? node.open(initiator: initiator, neighbour: neighbour, link: link) else { return nil }
        return LinkDriver(session: session, framing: framing, now: elapsed())
    }

    public func after(_ milliseconds: Int64, _ work: @escaping () -> Void) {
        queue.asyncAfter(deadline: .now() + .milliseconds(Int(max(0, milliseconds))), execute: DispatchWorkItem(block: work))
    }

    private func maintain() {
        guard let node else { return }
        do { next = try node.maintain() } catch {
            log.add("maintain failed")
            next = wall() + 60_000
        }
        generation += 1
        let mine = generation
        after(min(max(next - wall(), shortest), 3_600_000)) { [weak self] in
            guard let self, mine == self.generation else { return }
            guard !self.held else { self.next = .min; return }
            self.maintain()
        }
    }

    private func nodeChanged(_ change: Change) {
        if change == .offer {
            revision += 1
            hurry()
        }
        if change == .arrived { maintainSoon() }
        changed?(change)
    }

    /// A message that arrives can make a receipt due earlier than what `next` says. Never from inside a call of the node.
    private func maintainSoon() {
        guard !maintainWaiting else { return }
        maintainWaiting = true
        let mine = installation
        queue.async {
            guard mine == self.installation else { return }
            self.maintainWaiting = false
            guard !self.held else { self.next = .min; return }
            self.maintain()
        }
    }

    /// Many envelopes can arrive together: the links hear of them once in a while. Never from inside a call of the node.
    private func hurry() {
        guard !hurryWaiting else { return }
        hurryWaiting = true
        let mine = installation
        let wait = hurried.map { max(0, $0 + hurryEvery - elapsed()) } ?? 0
        after(wait) { [weak self] in
            guard let self, mine == self.installation else { return }
            self.hurryWaiting = false
            self.hurried = self.elapsed()
            if self.participating, self.node != nil { self.transports.forEach { $0.hurry() } }
        }
    }
}

/// Bytes of a text as the protocol counts them.
public enum MessageRoom {
    public static let limit = 800
    /// Bytes left, or nil while there is still plenty.
    public static func left(_ text: String) -> Int? {
        let left = limit - text.utf8.count
        return left <= 100 ? left : nil
    }
}

/// A saved message can get a reply. Do not interrupt pairing or ask after a failed attempt.
public struct ReplyAlerts {
    private var asked = false

    public init() {}

    public mutating func shouldAsk(after result: SendResult?) -> Bool {
        guard result == .saved, !asked else { return false }
        asked = true
        return true
    }
}
