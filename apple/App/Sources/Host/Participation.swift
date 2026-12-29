// SPDX-License-Identifier: GPL-3.0-or-later
import Combine
import DropNetCore
import DropNetLinks
import Foundation
#if os(iOS)
import UIKit
#endif

/// The one node of this app as the screens see it. The node and its links work on one serial queue, inside `Engine`;
/// everything here is on the main thread.
@MainActor
final class Participation: ObservableObject {
    static let shared = make()

    enum Phase {
        case starting
        /// Files or keys cannot be read yet, usually before the first unlock.
        case locked
        case open
        /// The database could not be opened. It is kept as it is.
        case failed
    }

    @Published private(set) var phase = Phase.starting
    /// Changes when messages, contacts, numbers or links may have changed: ask again.
    @Published private(set) var revision = 0
    @Published private(set) var links = LinkStatus()
    #if LIVE_ACTIVITY && os(iOS)
    @Published private(set) var activityUnavailable = false
    #endif
    @Published private(set) var identityProblem: IdentityProblem?
    /// The user's wish to take part, also when no link can work right now.
    @Published private(set) var participating = false
    @Published private(set) var welcomed = false
    @Published private(set) var me: PublicIdentity?
    /// A file is being read: one at a time.
    @Published private(set) var importing = false

    let notices = Notices()
    private let engine: Engine
    private let bluetoothLinks: BluetoothTransport
    private let networkLinks: Transport
    private let source: Source
    private let settings: UserDefaults
    private var onScreen = false
    private var opening: UUID?
    private var waitingToTell = false
    /// Changes when everything is erased: what was started before must not reach the new installation.
    private var installationID = UUID()
    /// Requests that the engine has not finished yet, and whether a link is open.
    private var pending = 0
    private var linked = false
    private var activity: NSObjectProtocol?
    #if os(iOS)
    private var awake = UIBackgroundTaskIdentifier.invalid
    private var releasing = false
    #endif

    enum Source {
        case installation
        /// A node with invented content, for the tests of the screens.
        case invented(NodeAPI, welcomed: Bool)
    }

    init(engine: Engine, bluetooth: BluetoothTransport, network: Transport, source: Source, settings: UserDefaults) {
        self.engine = engine; bluetoothLinks = bluetooth; networkLinks = network
        self.source = source; self.settings = settings
        engine.run { [weak self] engine in
            engine.add(bluetooth)
            engine.add(network)
            engine.changed = { [weak self] change in
                DispatchQueue.main.async { MainActor.assumeIsolated { self?.changed(change) } }
            }
            engine.linksChanged = { [weak self] in
                let status = LinkStatus(bluetooth, network, connections: engine.slots.used)
                DispatchQueue.main.async { MainActor.assumeIsolated { self?.linksChanged(status) } }
            }
        }
        #if os(iOS)
        // Before the first unlock nothing can be opened, for example when the system starts the app after a restart.
        _ = NotificationCenter.default.addObserver(forName: UIApplication.protectedDataDidBecomeAvailableNotification,
                                                   object: nil, queue: .main) { [weak self] _ in
            MainActor.assumeIsolated { self?.openIfNeeded() }
        }
        #endif
        open(replaceLost: false)
    }

    private static func make() -> Participation {
        let queue = DispatchQueue(label: "org.dropnet.node", qos: .utility)
        let start = ContinuousClock.now
        #if os(iOS)
        let onlyOnScreen = true
        #else
        let onlyOnScreen = false
        #endif
        let engine = Engine(queue: queue, wall: { Int64(Date().timeIntervalSince1970 * 1000) }, elapsed: {
            let passed = (ContinuousClock.now - start).components
            return passed.seconds * 1000 + passed.attoseconds / 1_000_000_000_000_000
        }, hidesOffScreen: onlyOnScreen)
        #if DEBUG
        if let invented = invented(engine) { return invented }
        #endif
        return Participation(engine: engine, bluetooth: BluetoothLinks(engine: engine),
                             network: NetworkLinks(engine: engine, onlyOnScreen: onlyOnScreen),
                             source: .installation, settings: .standard)
    }

    // MARK: What the screens ask

    /// Runs `work` on the node's queue.
    func ask<T>(_ work: @escaping (NodeAPI) throws -> T) async throws -> T {
        begin()
        defer { end() }
        return try await withCheckedThrowingContinuation { answer in
            engine.ask(work) { answer.resume(with: $0) }
        }
    }

    enum FileEnd {
        /// Not `whole` when it stopped before the end of the file; the numbers are those until then.
        case read(Imported, whole: Bool)
        case unreadable
        /// Another file is being read.
        case busy
        /// Everything was erased meanwhile.
        case erased
    }

    /// Takes over a `.dropnet` file chosen by the user, in short steps between which the links go on.
    func importFile(_ url: URL) async -> FileEnd {
        guard !importing else { return .busy }
        importing = true
        begin()
        defer { importing = false; end() }
        let id = installationID
        // Files chosen by the user are outside the sandbox of the app.
        let granted = url.startAccessingSecurityScopedResource()
        let prefix = await Task.detached { try? readBundlePrefix(url) }.value
        if granted { url.stopAccessingSecurityScopedResource() }
        #if os(iOS)
        // What another app hands over can be a copy that iOS leaves in the app's own Documents/Inbox.
        let inbox = URL.documentsDirectory.appending(path: "Inbox").resolvingSymlinksInPath().path
        if url.resolvingSymlinksInPath().deletingLastPathComponent().path == inbox { try? FileManager.default.removeItem(at: url) }
        #endif
        guard id == installationID, phase == .open else { return .erased }
        guard let prefix else { return .unreadable }
        let result: Result<(last: Imported?, complete: Bool), Error> = await withCheckedContinuation { answer in
            engine.steps({ try $0.importSteps(prefix.data) }) { answer.resume(returning: $0) }
        }
        guard id == installationID else { return .erased }
        guard case .success(let (last, whole)) = result else { return .unreadable }
        let totals = last ?? Imported(stored: 0, known: 0, refused: 0, damaged: false)
        return .read(totals, whole: whole && !prefix.truncated && !totals.truncated)
    }

    func participate(_ on: Bool) {
        if case .installation = source { settings.set(on, forKey: "participating") }
        guard on != participating else { return }
        participating = on
        apply()
    }

    func finishWelcome(participate on: Bool) {
        participate(on)
        welcomed = true
        if case .installation = source { settings.set(true, forKey: "welcomed") }
    }

    /// Only after the user has confirmed, and only if the identity is really gone.
    func replaceIdentity() {
        guard identityProblem == .lost else { return }
        phase = .starting
        engine.run { $0.use(nil) }
        open(replaceLost: true)
    }

    /// Deletes messages, contacts, envelopes and keys, then starts as a new installation.
    func eraseEverything() async -> Bool {
        installationID = UUID()
        Clipboard.forgetPrivate()
        participate(false)
        phase = .starting
        begin()
        defer { end() }
        let source = source, settings = settings
        let done: Bool = await withCheckedContinuation { answer in
            engine.run { engine in
                engine.forgetInstallation()
                var done = true
                if case .installation = source {
                    do { try Installation.standard(settings).erase() } catch { done = false }
                }
                answer.resume(returning: done)
            }
        }
        if done {
            if case .installation = source { notices.clear() }
            welcomed = false
        }
        open(replaceLost: false)
        return done
    }

    /// The preview and the share sheet use this same snapshot.
    func report() async -> String {
        #if os(iOS)
        let system: ReportSystem = UIDevice.current.userInterfaceIdiom == .pad ? .iPadOS : .iOS
        #else
        let system = ReportSystem.macOS
        #endif
        let version = Self.version, major = ProcessInfo.processInfo.operatingSystemVersion.majorVersion
        let bluetooth = bluetoothLinks, network = networkLinks
        return await withCheckedContinuation { answer in
            engine.run { engine in
                let counters = (try? engine.node?.counters()) ?? [:]
                let links = LinkStatus(bluetooth, network, connections: engine.slots.used)
                answer.resume(returning: engine.log.report(version: version, system: system, major: major,
                    carrier: engine.node?.me == nil, requested: engine.participating, links: links, counters: counters))
            }
        }
    }

    static var version: String {
        let info = Bundle.main.infoDictionary
        return "\(info?["CFBundleShortVersionString"] as? String ?? "?") (\(info?["CFBundleVersion"] as? String ?? "?"))"
    }

    // MARK: Start

    private func openIfNeeded() {
        if phase == .locked || (phase == .open && identityProblem == .unreadable) {
            open(replaceLost: false)
        } else if phase == .open {
            // The identity may have been readable when a weekly key was not.
            begin()
            engine.run { [weak self] engine in
                engine.unlocked()
                DispatchQueue.main.async { MainActor.assumeIsolated { self?.end() } }
            }
        }
    }

    /// When the user asks.
    func tryAgain() { if phase == .failed || phase == .locked { open(replaceLost: false) } }

    private func open(replaceLost: Bool) {
        guard opening != installationID else { return }
        let id = installationID
        opening = id
        begin()
        let source = source, settings = settings
        engine.run { engine in
            var phase = Phase.open
            var problem: IdentityProblem?
            var me: PublicIdentity?
            var choice: ParticipationChoice?
            do {
                engine.use(nil)
                let node: NodeAPI
                switch source {
                case .invented(let invented, let welcomed):
                    node = invented
                    choice = ParticipationChoice(welcomed: welcomed, participating: welcomed)
                case .installation:
                    (node, problem) = try Installation.standard(settings).open(replaceLost: replaceLost, wall: engine.wall,
                                                                       elapsed: engine.elapsed)
                    // Read the choice only after protected data became available.
                    choice = ParticipationChoice(welcomed: settings.object(forKey: "welcomed"),
                                                 participating: settings.object(forKey: "participating"))
                }
                me = node.me
                engine.participate(choice?.participating == true)
                engine.use(node)
            } catch is Installation.Locked { phase = .locked } catch {
                engine.log.add("cannot open")
                phase = .failed
            }
            let result = (phase, problem, me, choice)
            DispatchQueue.main.async { MainActor.assumeIsolated {
                defer { self.end() }
                guard self.installationID == id else { return }
                self.opening = nil
                self.opened(result.0, result.1, result.2, result.3)
            } }
        }
    }

    private func opened(_ phase: Phase, _ problem: IdentityProblem?, _ me: PublicIdentity?, _ choice: ParticipationChoice?) {
        self.phase = phase
        identityProblem = problem
        self.me = me
        revision += 1
        guard phase == .open, let choice else { return }
        welcomed = choice.welcomed
        participating = choice.participating
        apply()
    }

    /// Tells the engine what the user wants and whether the app is on screen.
    private func apply() {
        let on = participating, onScreen = onScreen, ready = phase == .open
        begin()
        engine.run { [weak self] engine in
            engine.foreground(onScreen)
            if ready { engine.participate(on) }
            // Only now Core Bluetooth has been started: an activity that comes before it gives it nothing.
            DispatchQueue.main.async { MainActor.assumeIsolated { self?.applied() } }
        }
        #if os(macOS)
        // Without this macOS slows down the timers of an app whose window is hidden.
        if on, activity == nil {
            activity = ProcessInfo.processInfo.beginActivity(options: .userInitiatedAllowingIdleSystemSleep,
                                                             reason: "Carrying messages between neighbours")
        } else if !on, let old = activity {
            ProcessInfo.processInfo.endActivity(old)
            activity = nil
        }
        #endif
    }

    private func applied() {
        keepActive(participating)
        end()
    }

    // MARK: Time off screen

    private func begin() {
        pending += 1
        stayAwake()
    }

    private func end() {
        pending -= 1
        stayAwake()
    }

    /// iOS closes an app that is put to sleep while its database is locked. While something is asked of the engine, or a
    /// link is open off screen, ask for time. Expiration stops maintenance between batches.
    private func stayAwake() {
        #if os(iOS)
        if pending > 0 || (linked && !onScreen) {
            guard awake == .invalid else { return }
            awake = UIApplication.shared.beginBackgroundTask(withName: "database") { [weak self] in
                MainActor.assumeIsolated { self?.timeIsOver() }
            }
            if awake != .invalid { engine.run { $0.resume() } }
            else if !onScreen { engine.hold() }
        } else if awake != .invalid, !releasing {
            // The queue may still be writing for a link that has just ended.
            releasing = true
            engine.run { [weak self] engine in
                engine.restWhenIdle {
                    DispatchQueue.main.async { MainActor.assumeIsolated { self?.release() } }
                }
            }
        }
        #endif
    }

    #if os(iOS)
    private func release() {
        releasing = false
        if pending == 0, !linked || onScreen { sleep() }
        else if awake != .invalid { engine.run { $0.resume() } }
    }

    private func timeIsOver() {
        if !onScreen { engine.hold() }
        sleep()
    }

    private func sleep() {
        guard awake != .invalid else { return }
        let old = awake
        awake = .invalid
        UIApplication.shared.endBackgroundTask(old)
    }
    #endif

    // MARK: Changes

    private func changed(_ change: Change) {
        if case .installation = source, change == .arrived, !onScreen { notices.arrived() }
        tell()
    }

    private func linksChanged(_ status: LinkStatus) {
        linked = status.connections > 0
        stayAwake()
        if links != status {
            #if LIVE_ACTIVITY && os(iOS)
            let refresh = links.bluetoothAvailable != status.bluetoothAvailable
            #endif
            links = status
            #if LIVE_ACTIVITY && os(iOS)
            if refresh, participating, keepsActive { KeepActive.update(status) }
            #endif
        }
        tell()
    }

    /// Many changes can come together: the screens hear of them a few times a second. On iOS nobody sees them off
    /// screen: they are read again on the return.
    private func tell() {
        #if os(iOS)
        guard onScreen else { return }
        #endif
        guard !waitingToTell else { return }
        waitingToTell = true
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.25) {
            MainActor.assumeIsolated {
                self.waitingToTell = false
                self.revision += 1
            }
        }
    }

    /// The app is on screen, or no longer.
    func foreground(_ yes: Bool) {
        guard yes != onScreen else { return }
        onScreen = yes
        if yes {
            if case .installation = source { notices.clear() }
            revision += 1
        }
        apply()
        if yes { openIfNeeded() }
    }

    // MARK: Live Activity, a separate step of the build (apple/project.live-activity.yml)

    var keepsActive: Bool {
        get {
            guard case .installation = source else { return false }
            return savedChoice(settings.object(forKey: "keepActive"))
        }
        set {
            guard case .installation = source else { return }
            objectWillChange.send()
            settings.set(newValue, forKey: "keepActive")
            apply()
        }
    }

    /// An activity can only be started while the app is on screen.
    private func keepActive(_ on: Bool) {
        #if LIVE_ACTIVITY && os(iOS)
        guard case .installation = source else { return }
        if on, keepsActive {
            if onScreen { activityUnavailable = !KeepActive.start(links) }
        } else {
            activityUnavailable = false
            KeepActive.stop()
        }
        #endif
    }
}
