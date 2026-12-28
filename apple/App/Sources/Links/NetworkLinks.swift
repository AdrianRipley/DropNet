// SPDX-License-Identifier: GPL-3.0-or-later
import DropNetCore
import DropNetLinks
import Foundation
import Network

/// TCP links on the local network (section 9): the node announces itself with DNS-SD, looks for others and calls them.
/// Nothing goes to the Internet: names are looked up only in `local.`, mobile data is not used, and only addresses that
/// an own interface reaches without a router are called or answered. `includePeerToPeer` lets two Apple devices meet
/// without a router.
///
/// Never compiled or run on a real device by its author: see apple/README.md.
final class NetworkLinks: Transport {
    static let type = "_dropnet._tcp"
    private static let version = "4"
    private static let connectTime: Int64 = 15_000
    private static let retryTime: Int64 = 10_000
    private static let lookupTime: Int64 = 5_000
    private static let listTime: Int64 = 30_000
    /// Answer of the DNS-SD service when the user has not allowed the local network (kDNSServiceErr_PolicyDenied).
    private static let refusedByUser: Int32 = -65_570

    private enum Part { case off, starting, on, denied, failed }

    private let engine: Engine
    private let onlyOnScreen: Bool
    private var wanted = false
    private var onScreen = false
    private var running = false
    private var name = ""
    private var peers = NetworkPeers(me: "")
    /// Where the system hears each neighbour in `peers`.
    private var interfaces: [String: [NWInterface]] = [:]
    private var lookup: LocalLookup?
    /// Some neighbour is announced, also one that is forgotten for now.
    private var hears = false
    private var listedAt: Int64 = 0
    private var labels = Labels()
    private var listener: NWListener?
    private var browser: NWBrowser?
    private var listening = Part.off { didSet { update() } }
    private var browsing = Part.off { didSet { update() } }
    private var links: [ObjectIdentifier: Link] = [:]
    private var clock: DispatchSourceTimer?

    private(set) var state = LinkState.off {
        didSet { if state != oldValue { engine.linksChanged?() } }
    }

    private final class Link {
        let connection: NWConnection
        /// Name of the neighbour, only for a call made here.
        let name: String?
        let address: String
        let started: Int64
        /// What this device had to offer when the link began.
        let revision: Int64
        var driver: LinkDriver?
        init(_ connection: NWConnection, name: String?, address: String, started: Int64, revision: Int64) {
            self.connection = connection; self.name = name; self.address = address
            self.started = started; self.revision = revision
        }
    }

    /// `onlyOnScreen`: iOS stops the network of an app in the background, so there nothing is announced meanwhile.
    init(engine: Engine, onlyOnScreen: Bool) { self.engine = engine; self.onlyOnScreen = onlyOnScreen }

    // MARK: Transport

    func start() {
        guard !wanted else { return }
        wanted = true
        refresh()
    }

    func stop() {
        guard wanted else { return }
        wanted = false
        refresh()
    }

    func forgetNeighbours() {
        labels = Labels()
        name = ""
        peers = NetworkPeers(me: name)
    }

    func hurry() { callNext() }

    func foreground(_ yes: Bool) {
        onScreen = yes
        refresh()
    }

    private func refresh() {
        let run = wanted && (onScreen || !onlyOnScreen)
        if run != running {
            running = run
            if run {
                name = String(UInt64.random(in: 0 ... .max), radix: 16)
                peers.announce(as: name)
                listen()
                browse()
            } else {
                for link in Array(links.values) { close(link, "stopped", record: false) }
                closeListener(.off)
                closeBrowser(.off)
            }
            tickWhileNeeded()
        }
        update()
    }

    private func update() {
        guard wanted, running else { state = .off; return }
        switch (listening, browsing) {
        case (.denied, _), (_, .denied): state = .denied
        case (.on, .on): state = .on
        case (.failed, .on): state = .lookingOnly
        case (.failed, _), (_, .failed): state = .failed
        default: state = .starting
        }
    }

    private static func parameters() -> NWParameters {
        let tcp = NWProtocolTCP.Options()
        tcp.noDelay = true
        tcp.connectionTimeout = 15
        let parameters = NWParameters(tls: nil, tcp: tcp)
        parameters.includePeerToPeer = true
        parameters.prohibitedInterfaceTypes = [.cellular]
        parameters.acceptLocalOnly = true
        return parameters
    }

    // MARK: Being found and finding

    private func listen() {
        guard running, listener == nil else { return }
        listening = .starting
        guard let listener = try? NWListener(using: Self.parameters()) else {
            listening = .failed
            retry { [weak self] in self?.listen() }
            return
        }
        self.listener = listener
        let text = NWTXTRecord(["v": Self.version])
        listener.service = NWListener.Service(name: name, type: Self.type, domain: "local.", txtRecord: text)
        listener.stateUpdateHandler = { [weak self, weak listener] state in
            guard let self, let listener, self.listener === listener else { return }
            switch state {
            case .ready: self.listening = .on
            case .waiting(let error): self.listening = Self.denied(error) ? .denied : .starting
            case .failed(let error):
                self.closeListener(Self.denied(error) ? .denied : .failed)
                self.retry { [weak self] in self?.listen() }
            default: break
            }
        }
        listener.newConnectionHandler = { [weak self, weak listener] connection in
            guard let self, let listener, self.listener === listener else { connection.cancel(); return }
            self.welcome(connection)
        }
        listener.start(queue: engine.queue)
    }

    private func browse() {
        guard running, browser == nil else { return }
        browsing = .starting
        let browser = NWBrowser(for: .bonjourWithTXTRecord(type: Self.type, domain: "local."), using: Self.parameters())
        self.browser = browser
        browser.stateUpdateHandler = { [weak self, weak browser] state in
            guard let self, let browser, self.browser === browser else { return }
            switch state {
            case .ready: self.browsing = .on
            case .waiting(let error): self.browsing = Self.denied(error) ? .denied : .starting
            case .failed(let error):
                self.closeBrowser(Self.denied(error) ? .denied : .failed)
                self.retry { [weak self] in self?.browse() }
            default: break
            }
        }
        browser.browseResultsChangedHandler = { [weak self, weak browser] results, _ in
            guard let self, let browser, self.browser === browser else { return }
            self.list(results)
            self.callNext()
        }
        browser.start(queue: engine.queue)
    }

    private static func denied(_ error: NWError) -> Bool {
        if case .dns(let code) = error { return Int32(code) == refusedByUser }
        return false
    }

    private func closeListener(_ part: Part) {
        listener?.cancel()
        listener = nil
        listening = part
    }

    private func closeBrowser(_ part: Part) {
        browser?.cancel()
        browser = nil
        lookup?.cancel()
        lookup = nil
        list([])
        browsing = part
    }

    private func retry(_ work: @escaping () -> Void) { engine.after(Self.retryTime, work) }

    private func list(_ results: Set<NWBrowser.Result>) {
        var now: [String: [NWInterface]] = [:]
        for result in results {
            guard case .service(let name, _, _, _) = result.endpoint, name != self.name, name.utf8.count <= 63 else { continue }
            // Without a record yet the neighbour is tried: the first frame says the version too.
            if case .bonjour(let text) = result.metadata, let version = text["v"], version != Self.version { continue }
            let places = result.interfaces.filter { $0.index > 0 && $0.type != .cellular }
            if !places.isEmpty { now[name, default: []] += places }
        }
        listedAt = engine.elapsed()
        hears = !now.isEmpty
        peers.listed(Set(now.keys), now: listedAt)
        let names = peers.names
        interfaces = now.filter { names.contains($0.key) }.mapValues { $0.sorted { $0.index < $1.index } }
        tickWhileNeeded()
    }

    // MARK: Time

    private func tickWhileNeeded() {
        let needed = running && (!links.isEmpty || hears)
        if needed, clock == nil {
            let timer = DispatchSource.makeTimerSource(queue: engine.queue)
            timer.schedule(deadline: .now() + 1, repeating: 1)
            timer.setEventHandler { [weak self] in self?.tick() }
            clock = timer
            timer.resume()
        } else if !needed {
            clock?.cancel()
            clock = nil
        }
    }

    private func tick() {
        let now = engine.elapsed()
        for link in Array(links.values) {
            if let driver = link.driver { driver.tick(now: now); pump(link) }
            else if now - link.started >= Self.connectTime { close(link, "no connection") }
        }
        // The system tells only changes: names that were left out or forgotten come back here.
        if let browser, now - listedAt >= Self.listTime { list(browser.browseResults) }
        callNext()
    }

    // MARK: Encounters

    /// Addresses with an open link.
    private var busy: Set<String> { Set(links.values.map(\.address)) }

    /// One call at a time. The address is asked just before each call.
    private func callNext() {
        let revision = engine.revision
        guard running, lookup == nil, !links.values.contains(where: { $0.name != nil }), engine.slots.used < engine.slots.limit,
              let name = peers.next(now: engine.elapsed(), revision: revision, busy: busy) else { return }
        guard let places = interfaces[name], !places.isEmpty else { return }
        // After a failure the next interface is tried.
        let place = places[peers.failures(name) % places.count]
        guard let index = UInt32(exactly: place.index) else { return }
        let subnets = ownSubnets()
        let lookup = LocalLookup(queue: engine.queue, accept: { $1 == index && isOnLink($0, interface: index, subnets) }, done: { [weak self] found in
            self?.call(name, at: found, revision)
        })
        self.lookup = lookup
        engine.after(Self.lookupTime) { [weak self, weak lookup] in
            guard let self, let lookup, self.lookup === lookup else { return }
            lookup.cancel()
            self.call(name, at: nil, revision)
        }
        lookup.start(name: name, type: Self.type, interface: index)
    }

    private func call(_ name: String, at place: LocalLookup.Place?, _ revision: Int64) {
        lookup = nil
        guard running else { return }
        let now = engine.elapsed()
        guard let place, let interface = interfaces[name]?.first(where: { $0.index == Int(place.interface) }),
              let bytes = localDestination(place.address, interface: place.interface, ownSubnets()),
              let host = Self.host(bytes, interface), let port = NWEndpoint.Port(rawValue: place.port) else {
            engine.log.add("tcp client not found")
            ended(name, nil, now, revision, .failed)
            return
        }
        let address = addressName(place.address)
        guard peers.resolved(name, address: address, now: now, revision: revision, busy: busy),
              engine.slots.take(incoming: false) else { return }
        let parameters = Self.parameters()
        parameters.requiredInterface = interface
        open(Link(NWConnection(host: host, port: port, using: parameters), name: name, address: address, started: now,
                  revision: revision))
    }

    /// An address that is valid only on its link needs the interface.
    private static func host(_ address: [UInt8], _ interface: NWInterface) -> NWEndpoint.Host? {
        if address.count == 4 { return IPv4Address(Data(address)).map { .ipv4($0) } }
        if address.starts(with: [0xFE, 0x80]) {
            return IPv6Address(Data(address), interface).map { .ipv6($0) }
        }
        return IPv6Address(Data(address)).map { .ipv6($0) }
    }

    private func ended(_ name: String, _ address: String?, _ now: Int64, _ revision: Int64, _ outcome: Outcome) {
        peers.ended(name, address: address, now: now, revision: revision, outcome: outcome, jitter: .random(in: 0...3_000))
    }

    private func welcome(_ connection: NWConnection) {
        let now = engine.elapsed()
        guard running, let bytes = Self.bytes(connection.endpoint), isOnLink(bytes, interface: nil, ownSubnets()),
              peers.mayEnter(addressName(bytes), now: now, busy: busy) else { connection.cancel(); return }
        if !engine.slots.take(incoming: true) {
            let guests = links.values.filter { $0.name == nil }
                .map { (id: ObjectIdentifier($0), since: $0.started, greeted: $0.driver?.greeted ?? false) }
            guard let id = silentGuest(guests, now: now), let silent = links[id] else { connection.cancel(); return }
            close(silent, "silent")
            guard engine.slots.take(incoming: true) else { connection.cancel(); return }
        }
        open(Link(connection, name: nil, address: addressName(bytes), started: now, revision: engine.revision))
    }

    private func open(_ link: Link) {
        links[ObjectIdentifier(link)] = link
        tickWhileNeeded()
        link.connection.stateUpdateHandler = { [weak self, weak link] state in
            guard let self, let link, self.links[ObjectIdentifier(link)] != nil else { return }
            switch state {
            case .ready: self.ready(link)
            case .failed: self.close(link, link.driver == nil ? "no connection" : "neighbour gone")
            default: break
            }
        }
        link.connection.start(queue: engine.queue)
    }

    private func ready(_ link: Link) {
        guard link.driver == nil else { return }
        guard let driver = engine.open(initiator: link.name != nil, neighbour: labels.label(for: link.address), link: .network,
                                       framing: StreamFraming()) else {
            close(link, "not now")
            return
        }
        link.driver = driver
        engine.linksChanged?()
        driver.start()
        receive(link)
        pump(link)
    }

    private static func bytes(_ endpoint: NWEndpoint) -> [UInt8]? {
        guard case .hostPort(let host, _) = endpoint else { return nil }
        switch host {
        case .ipv4(let address): return Array(address.rawValue)
        case .ipv6(let address): return Array(address.rawValue)
        default: return nil
        }
    }

    private func receive(_ link: Link) {
        link.connection.receive(minimumIncompleteLength: 1, maximumLength: 8_192) { [weak self, weak link] data, _, complete, error in
            guard let self, let link, self.links[ObjectIdentifier(link)] != nil else { return }
            if let data, !data.isEmpty {
                link.driver?.received(data)
                self.pump(link)
            }
            guard self.links[ObjectIdentifier(link)] != nil else { return }
            if complete || error != nil { self.close(link, "neighbour gone") } else { self.receive(link) }
        }
    }

    private func pump(_ link: Link) {
        guard links[ObjectIdentifier(link)] != nil, let driver = link.driver else { return }
        if let piece = driver.next(limit: maxFrame + 2, now: engine.elapsed()) {
            link.connection.send(content: piece, completion: .contentProcessed { [weak self, weak link] error in
                guard let self, let link, self.links[ObjectIdentifier(link)] != nil else { return }
                if error == nil { link.driver?.sent(piece) } else { link.driver?.fail("neighbour gone") }
                self.pump(link)
            })
        }
        if let reason = driver.finished { close(link, reason) }
    }

    private func close(_ link: Link, _ reason: String, record: Bool = true) {
        guard links.removeValue(forKey: ObjectIdentifier(link)) != nil else { return }
        engine.slots.giveBack(incoming: link.name == nil)
        let now = engine.elapsed()
        // `cancel` still delivers what was sent before it.
        link.connection.cancel()
        let outcome = link.driver?.end() ?? .failed
        let kind = link.name != nil ? "tcp client" : "tcp server"
        engine.log.add(link.driver?.summary(kind, now: now, reason: reason) ?? "\(kind) \(reason)")
        if record {
            if let name = link.name { ended(name, link.address, now, link.revision, outcome) }
            else { peers.guestLeft(link.address, now: now, outcome: outcome) }
        }
        tickWhileNeeded()
        engine.linksChanged?()
    }
}
