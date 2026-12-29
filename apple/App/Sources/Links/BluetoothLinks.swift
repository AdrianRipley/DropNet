// SPDX-License-Identifier: GPL-3.0-or-later
import CoreBluetooth
import DropNetCore
import DropNetLinks
import Foundation

/// Bluetooth LE links of protocol 4 (section 9): this device looks for others and calls them, and at the same time
/// announces the service and answers. Everything runs on the engine's queue. The identifiers that CoreBluetooth gives
/// to neighbours stay in this class: the node sees a random label.
///
/// Never compiled or run on a real device by its author: see apple/README.md.
final class BluetoothLinks: NSObject, BluetoothTransport {
    static let service = CBUUID(string: "F7486779-3A15-4E24-A4FF-52B0BA141FAC")
    static let rx = CBUUID(string: "F748677A-3A15-4E24-A4FF-52B0BA141FAC")
    static let tx = CBUUID(string: "F748677B-3A15-4E24-A4FF-52B0BA141FAC")

    private let engine: Engine
    private var central: CBCentralManager?
    private var server: CBPeripheralManager?
    private var labels = Labels()
    private var pauses = ReconnectPause()
    private var schedule = ScanSchedule()
    private var scanTimer: DispatchSourceTimer?
    private var background = true
    private var wanted = false
    private var looking = false
    private var serving = false
    /// Nil while the system has not answered yet.
    private var advertising: Bool?
    private var retryDelay: Int64 = 10_000
    private var restoredScan = false

    private var call: Call?
    private var guests: [UUID: Guest] = [:]
    private var used = UsedConnections<UUID>()
    /// Neighbours still to be told that their link is over.
    private var farewells: [UUID: CBCentral] = [:]
    private var notify: CBMutableCharacteristic?
    private var restoredNeighbours: [CBPeripheral] = []
    private var restoredServices: [CBMutableService] = []
    private var clock: DispatchSourceTimer?

    private(set) var state = LinkState.off
    private(set) var advertisingState = LinkState.off

    /// The only link that this device starts.
    private final class Call {
        let neighbour: CBPeripheral
        var setup: LinkSetup
        /// What this device had to offer when it called.
        let revision: Int64
        var rx: CBCharacteristic?
        var driver: LinkDriver?
        var writing: Data?
        var end = CallEnd()
        var limit = 0
        init(_ neighbour: CBPeripheral, started: Int64, revision: Int64) {
            self.neighbour = neighbour; self.setup = LinkSetup(started: started); self.revision = revision
        }
    }

    /// A neighbour that called this device: it exists from the subscription on.
    private final class Guest {
        let central: CBCentral
        let driver: LinkDriver
        let started: Int64
        init(_ central: CBCentral, driver: LinkDriver, started: Int64) {
            self.central = central; self.driver = driver; self.started = started
        }
    }

    init(engine: Engine) { self.engine = engine; super.init() }

    // MARK: Transport

    func start() {
        guard !wanted else { return }
        wanted = true
        if central == nil {
            // The first of these lines makes the system ask for the permission.
            #if os(iOS)
            let look: [String: Any] = [CBCentralManagerOptionShowPowerAlertKey: false,
                                       CBCentralManagerOptionRestoreIdentifierKey: "org.dropnet.app.central"]
            let serve: [String: Any] = [CBPeripheralManagerOptionShowPowerAlertKey: false,
                                        CBPeripheralManagerOptionRestoreIdentifierKey: "org.dropnet.app.peripheral"]
            #else
            let look: [String: Any] = [CBCentralManagerOptionShowPowerAlertKey: false]
            let serve: [String: Any] = [CBPeripheralManagerOptionShowPowerAlertKey: false]
            #endif
            central = CBCentralManager(delegate: self, queue: engine.queue, options: look)
            server = CBPeripheralManager(delegate: self, queue: engine.queue, options: serve)
        }
        refresh()
    }

    func stop() {
        guard wanted else { return }
        wanted = false
        refresh()
        pauses.clear()
    }

    func forgetNeighbours() {
        labels = Labels()
        pauses.clear()
        schedule = ScanSchedule()
    }

    func hurry() {
        schedule.hurry(now: engine.elapsed())
        if background { restartScan() }
        scan()
    }

    func foreground(_ yes: Bool) {
        guard background == yes else { return }
        background = !yes
        if yes { restartScan() }
        scan()
    }

    /// Brings the radio to what the user wants and what the system allows.
    private func refresh() {
        // A stop can race restoration, before either manager first reports poweredOn.
        let hadConnections = !restoredNeighbours.isEmpty
        if central?.state == .poweredOn {
            for old in restoredNeighbours { central?.cancelPeripheralConnection(old) }
            restoredNeighbours = []
            if !wanted {
                restoredScan = false
                if schedule.scanning || central?.isScanning == true { central?.stopScan() }
            }
        }
        if !wanted, server?.state == .poweredOn, !restoredServices.isEmpty || (!serving && server?.isAdvertising == true) {
            restoredServices = []
            server?.stopAdvertising()
            withdraw()
        }
        let canLook = wanted && central?.state == .poweredOn
        if canLook != looking {
            looking = canLook
            if canLook {
                let keep = BluetoothDecision.keepScan(serviceOnly: restoredScan, hasConnections: hadConnections,
                                                      scanning: central?.isScanning == true)
                restoredScan = false
                schedule.reset(restoringAt: keep ? engine.elapsed() : nil)
                scan()
            } else {
                closeCall("stopped", record: false)
                schedule.reset()
                scanTimer?.cancel()
                scanTimer = nil
            }
        }
        let canServe = wanted && server?.state == .poweredOn
        if canServe != serving {
            serving = canServe
            if canServe { retryDelay = 10_000; publish() } else {
                let on = server?.state == .poweredOn
                for id in Array(guests.keys) { closeGuest(id, "stopped", tell: on) }
                advertising = nil
                if on {
                    server?.stopAdvertising()
                    // Neighbours need a moment to hear that their link is over and to disconnect.
                    engine.after(used.count == 0 ? 0 : 5_000) { [weak self] in
                        if let self, !self.serving { self.withdraw() }
                    }
                } else { withdraw() }
            }
        }
        updateStates()
    }

    private func withdraw() {
        if server?.state == .poweredOn { server?.removeAllServices() }
        notify = nil
        used.clear()
        farewells = [:]
    }

    private func updateStates() {
        let search = status(central?.state)
        let announcement = BluetoothDecision.announcement(power: status(server?.state), advertising: advertising)
        guard search != state || announcement != advertisingState else { return }
        state = search
        advertisingState = announcement
        engine.linksChanged?()
    }

    private func status(_ power: CBManagerState?) -> LinkState {
        guard wanted, let power else { return .off }
        switch CBManager.authorization {
        case .denied, .restricted: return .denied
        default: break
        }
        switch power {
        case .poweredOn: return .on
        case .poweredOff: return .poweredOff
        case .unauthorized: return .denied
        case .unsupported: return .unsupported
        default: return .starting
        }
    }

    // MARK: Time

    private func tickWhileLinked() {
        let needed = call != nil || !guests.isEmpty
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
        if let call {
            if call.end.pending { if let reason = call.end.late(now: now) { closeCall(reason) } }
            else if let driver = call.driver { driver.tick(now: now); pump(call) }
            else if call.setup.timedOut(at: now) { closeCall("no connection") }
        }
        for (id, guest) in guests { guest.driver.tick(now: now); pump(id, guest) }
    }

    // MARK: Looking for neighbours and calling them

    private func scan() {
        guard looking, let central else { return }
        scanTimer?.cancel()
        scanTimer = nil
        let now = engine.elapsed()
        let step = schedule.tick(now: now, linked: call != nil, background: background)
        switch step.action {
        case .start:
            if central.isScanning { central.stopScan() }
            central.scanForPeripherals(withServices: [Self.service], options: nil)
        case .stop: central.stopScan()
        case .none: break
        }
        guard step.next != .max else { return }
        let timer = DispatchSource.makeTimerSource(queue: engine.queue)
        timer.schedule(deadline: .now() + .milliseconds(Int(max(1, step.next - now))))
        timer.setEventHandler { [weak self] in self?.scan() }
        scanTimer = timer
        timer.resume()
    }

    /// A scan reports each neighbour once: only a new scan finds the same one again.
    private func restartScan() {
        guard looking, schedule.scanning else { return }
        central?.stopScan()
        schedule.reset()
    }

    private func found(_ neighbour: CBPeripheral) {
        guard looking, schedule.scanning, call == nil else { return }
        let now = engine.elapsed()
        engine.wake()
        let id = neighbour.identifier
        let until = pauses.until(id.uuidString, revision: engine.revision)
        if now < until || !OneLink.mayCall(id, calling: nil, guests: Set(guests.keys))
            || !engine.slots.take(incoming: false) {
            if background, schedule.retryScan(at: now < until ? until : now + 15_000) { scan() }
            return
        }
        schedule.hurry(now: now)
        call = Call(neighbour, started: now, revision: engine.revision)
        neighbour.delegate = self
        scan()
        tickWhileLinked()
        engine.linksChanged?() // Include connection and discovery in the background task.
        central?.connect(neighbour, options: nil)
    }

    /// An end that this side decides: a write that is under way has to be confirmed first.
    private func endCall(_ reason: String) {
        guard let link = call else { return }
        if let now = link.end.want(reason, writing: link.writing != nil, now: engine.elapsed()) { closeCall(now) }
    }

    /// Ends the call at once.
    private func closeCall(_ reason: String, record: Bool = true) {
        guard let old = call else { return }
        call = nil
        engine.slots.giveBack(incoming: false)
        old.neighbour.delegate = nil
        if central?.state == .poweredOn { central?.cancelPeripheralConnection(old.neighbour) }
        let outcome = old.driver?.end() ?? .failed
        if record {
            pauses.record(old.neighbour.identifier.uuidString, now: engine.elapsed(), revision: old.revision, outcome: outcome,
                          jitter: .random(in: 0...3_000), hidden: engine.hidden)
        }
        over(old.driver, .central, old.limit + 3, outcome, reason, old.setup)
    }

    private func over(_ driver: LinkDriver?, _ role: LinkRole, _ mtu: Int, _ outcome: Outcome, _ reason: String,
                      _ setup: LinkSetup) {
        engine.log.ended(role, driver: driver, outcome: outcome, reason: reason, mtu: mtu, setup: setup)
        tickWhileLinked()
        scan()
        engine.linksChanged?()
    }

    private func current(_ neighbour: CBPeripheral) -> Call? { call?.neighbour === neighbour ? call : nil }

    private func pump(_ link: Call) {
        guard call === link, !link.end.pending, let driver = link.driver, let rx = link.rx else { return }
        if link.writing == nil {
            // For writes with response the system answers 512 whatever the MTU is, and then uses long writes, which
            // the protocol refuses. The other length is what fits in one packet.
            link.limit = min(ValueFraming.maxValue, link.neighbour.maximumWriteValueLength(for: .withoutResponse))
            let request = driver.writeCommands(limit: link.limit, now: engine.elapsed(),
                supported: rx.properties.contains(.writeWithoutResponse),
                ready: { link.neighbour.canSendWriteWithoutResponse },
                write: { link.neighbour.writeValue($0, for: rx, type: .withoutResponse) })
            if let value = request {
                link.writing = value
                link.neighbour.writeValue(value, for: rx, type: .withResponse)
            }
        }
        if let reason = driver.finished { endCall(reason) }
    }

    // MARK: Being called

    private func publish() {
        guard let server else { return }
        // After the system has closed and opened the app again, the service is still there with its subscribers.
        if let old = restoredServices.first(where: { $0.uuid == Self.service }),
           old.characteristics?.contains(where: { $0.uuid == Self.rx && $0.properties.contains([.write, .writeWithoutResponse]) }) == true,
           let tx = old.characteristics?.first(where: { $0.uuid == Self.tx }) as? CBMutableCharacteristic,
           tx.properties.contains(.notify) {
            restoredServices = []
            notify = tx
            for central in tx.subscribedCentrals ?? [] {
                _ = used.subscribed(central.identifier, now: engine.elapsed())
                sayGoodbye(central)
            }
            if server.isAdvertising { advertising = true } else { advertise() }
            return
        }
        restoredServices = []
        if server.isAdvertising { server.stopAdvertising() }
        withdraw()
        let rx = CBMutableCharacteristic(type: Self.rx, properties: [.write, .writeWithoutResponse], value: nil,
                                         permissions: [.writeable])
        let tx = CBMutableCharacteristic(type: Self.tx, properties: [.notify], value: nil, permissions: [.readable])
        let service = CBMutableService(type: Self.service, primary: true)
        service.characteristics = [rx, tx]
        notify = tx
        server.add(service)
    }

    /// Only the service: no name or other data.
    private func advertise() { server?.startAdvertising([CBAdvertisementDataServiceUUIDsKey: [Self.service]]) }

    private func retryPublication(addService: Bool) {
        advertising = false
        updateStates()
        guard let tx = notify else { return }
        engine.after(retryDelay) { [weak self, weak tx] in
            guard let self, let tx, self.notify === tx, self.serving, self.advertising == false else { return }
            if addService { self.publish() } else { self.advertise() }
        }
        retryDelay = min(300_000, retryDelay * 2)
    }

    private func welcome(_ central: CBCentral) {
        let id = central.identifier
        // One link for each connection, also when it is over.
        switch used.subscribed(id, now: engine.elapsed()) {
        case .duplicate: return
        case .refused: sayGoodbye(central); return
        case .new: break
        }
        guard serving, OneLink.mayWelcome(id, calling: call?.neighbour.identifier) else {
            sayGoodbye(central)
            return
        }
        if !engine.slots.take(incoming: true) {
            let waiting = guests.map { (id: $0.key, since: $0.value.started, greeted: $0.value.driver.greeted) }
            guard let silent = silentGuest(waiting, now: engine.elapsed()) else { sayGoodbye(central); return }
            closeGuest(silent, "silent")
            guard engine.slots.take(incoming: true) else { sayGoodbye(central); return }
        }
        guard let driver = engine.open(initiator: false, neighbour: labels.label(for: id.uuidString), link: .bluetooth,
                                       framing: ValueFraming()) else {
            engine.slots.giveBack(incoming: true)
            sayGoodbye(central)
            return
        }
        let guest = Guest(central, driver: driver, started: engine.elapsed())
        guests[id] = guest
        schedule.hurry(now: engine.elapsed())
        server?.setDesiredConnectionLatency(.low, for: central)
        scan()
        tickWhileLinked()
        engine.linksChanged?()
        driver.start()
        pump(id, guest)
    }

    private func pump(_ id: UUID, _ guest: Guest) {
        guard guests[id] === guest, let server, let notify else { return }
        let limit = min(ValueFraming.maxValue, guest.central.maximumUpdateValueLength)
        while let value = guest.driver.next(limit: limit, now: engine.elapsed()) {
            let taken = server.updateValue(value, for: notify, onSubscribedCentrals: [guest.central])
            guest.driver.sent(value, ok: taken)
            // The queue of the system is full: `peripheralManagerIsReady` or the next second goes on.
            if !taken { break }
        }
        if let reason = guest.driver.finished { closeGuest(id, reason) }
    }

    /// Only the neighbour that called can disconnect. It is told to do it, unless it has already left; from here on its
    /// writes are answered with an error.
    private func closeGuest(_ id: UUID, _ reason: String, tell: Bool = true) {
        guard let guest = guests.removeValue(forKey: id) else { return }
        engine.slots.giveBack(incoming: true)
        if tell { sayGoodbye(guest.central) }
        let outcome = guest.driver.end()
        over(guest.driver, .peripheral, guest.central.maximumUpdateValueLength + 3, outcome, reason,
             LinkSetup(started: guest.started, stage: .exchange))
    }

    private func sayGoodbye(_ central: CBCentral) {
        guard let server, let notify, server.state == .poweredOn else { return }
        if !server.updateValue(ValueFraming.close, for: notify, onSubscribedCentrals: [central]), farewells.count < 32 {
            farewells[central.identifier] = central
        }
    }
}

extension BluetoothLinks: CBCentralManagerDelegate, CBPeripheralDelegate {
    func centralManagerDidUpdateState(_ central: CBCentralManager) { refresh() }

    func centralManager(_ central: CBCentralManager, willRestoreState dict: [String: Any]) {
        restoredNeighbours = dict[CBCentralManagerRestoredStatePeripheralsKey] as? [CBPeripheral] ?? []
        let services = dict[CBCentralManagerRestoredStateScanServicesKey] as? [CBUUID]
        restoredScan = services == [Self.service]
        engine.log.add("ble central restored")
    }

    func centralManager(_ central: CBCentralManager, didDiscover peripheral: CBPeripheral,
                        advertisementData: [String: Any], rssi RSSI: NSNumber) {
        if let connectable = advertisementData[CBAdvertisementDataIsConnectable] as? NSNumber, !connectable.boolValue { return }
        found(peripheral)
    }

    func centralManager(_ central: CBCentralManager, didConnect peripheral: CBPeripheral) {
        guard let call = current(peripheral) else { central.cancelPeripheralConnection(peripheral); return }
        call.setup.stage = .services
        peripheral.discoverServices([Self.service])
    }

    func centralManager(_ central: CBCentralManager, didFailToConnect peripheral: CBPeripheral, error: Error?) {
        if current(peripheral) != nil { closeCall("no connection") }
    }

    func centralManager(_ central: CBCentralManager, didDisconnectPeripheral peripheral: CBPeripheral, error: Error?) {
        if current(peripheral) != nil { closeCall("neighbour gone") }
    }

    func peripheral(_ peripheral: CBPeripheral, didDiscoverServices error: Error?) {
        guard let call = current(peripheral) else { return }
        guard error == nil, let service = peripheral.services?.first(where: { $0.uuid == Self.service }) else {
            closeCall("no service"); return
        }
        call.setup.stage = .characteristics
        peripheral.discoverCharacteristics([Self.rx, Self.tx], for: service)
    }

    func peripheral(_ peripheral: CBPeripheral, didDiscoverCharacteristicsFor service: CBService, error: Error?) {
        guard let call = current(peripheral), call.driver == nil else { return }
        guard error == nil, let rx = service.characteristics?.first(where: { $0.uuid == Self.rx }),
              let tx = service.characteristics?.first(where: { $0.uuid == Self.tx }),
              rx.properties.contains(.write), tx.properties.contains(.notify) else {
            closeCall("no service"); return
        }
        call.rx = rx
        call.setup.stage = .subscribe
        peripheral.setNotifyValue(true, for: tx)
    }

    func peripheral(_ peripheral: CBPeripheral, didUpdateNotificationStateFor characteristic: CBCharacteristic, error: Error?) {
        guard let call = current(peripheral), characteristic.uuid == Self.tx else { return }
        guard error == nil, characteristic.isNotifying else { endCall("no notifications"); return }
        guard call.driver == nil else { return }
        call.setup.stage = .session
        guard let driver = engine.open(initiator: true, neighbour: labels.label(for: peripheral.identifier.uuidString),
                                       link: .bluetooth, framing: ValueFraming()) else {
            closeCall("not now"); return
        }
        call.setup.stage = .exchange
        call.driver = driver
        engine.linksChanged?()
        driver.start()
        pump(call)
    }

    func peripheralIsReady(toSendWriteWithoutResponse peripheral: CBPeripheral) {
        if let link = current(peripheral) { pump(link) }
    }

    func peripheral(_ peripheral: CBPeripheral, didWriteValueFor characteristic: CBCharacteristic, error: Error?) {
        guard let call = current(peripheral), let value = call.writing, characteristic.uuid == Self.rx else { return }
        call.writing = nil
        if error == nil { call.driver?.sent(value) } else { call.driver?.fail("write refused") }
        if let reason = call.end.confirmed() { closeCall(reason); return }
        pump(call)
    }

    func peripheral(_ peripheral: CBPeripheral, didUpdateValueFor characteristic: CBCharacteristic, error: Error?) {
        guard let call = current(peripheral), !call.end.pending, characteristic.uuid == Self.tx else { return }
        guard error == nil, let value = characteristic.value else { endCall("notification failed"); return }
        // The neighbour cannot disconnect: this value asks for it.
        // It can come even before the confirmation of the subscription.
        if value == ValueFraming.close { endCall("closed by the neighbour"); return }
        if call.driver?.received(value) == true { pump(call) }
    }

    func peripheral(_ peripheral: CBPeripheral, didModifyServices invalidatedServices: [CBService]) {
        if current(peripheral) != nil, invalidatedServices.contains(where: { $0.uuid == Self.service }) {
            closeCall("service changed")
        }
    }
}

extension BluetoothLinks: CBPeripheralManagerDelegate {
    func peripheralManagerDidUpdateState(_ peripheral: CBPeripheralManager) { refresh() }

    func peripheralManager(_ peripheral: CBPeripheralManager, willRestoreState dict: [String: Any]) {
        restoredServices = dict[CBPeripheralManagerRestoredStateServicesKey] as? [CBMutableService] ?? []
        engine.log.add("ble peripheral restored")
    }

    func peripheralManager(_ peripheral: CBPeripheralManager, didAdd service: CBService, error: Error?) {
        guard serving else { return }
        if error == nil { advertise(); return }
        engine.log.add("ble service not added")
        retryPublication(addService: true)
    }

    func peripheralManagerDidStartAdvertising(_ peripheral: CBPeripheralManager, error: Error?) {
        guard serving else {
            if peripheral.state == .poweredOn { peripheral.stopAdvertising() }
            return
        }
        if error != nil, !peripheral.isAdvertising {
            engine.log.add("ble not announced")
            retryPublication(addService: false)
            return
        }
        retryDelay = 10_000
        advertising = true
        updateStates()
    }

    func peripheralManager(_ peripheral: CBPeripheralManager, central: CBCentral, didSubscribeTo characteristic: CBCharacteristic) {
        engine.wake()
        if characteristic.uuid == Self.tx { welcome(central) }
    }

    func peripheralManager(_ peripheral: CBPeripheralManager, central: CBCentral, didUnsubscribeFrom characteristic: CBCharacteristic) {
        guard characteristic.uuid == Self.tx else { return }
        used.unsubscribed(central.identifier, now: engine.elapsed())
        farewells[central.identifier] = nil
        closeGuest(central.identifier, "neighbour gone", tell: false)
    }

    func peripheralManager(_ peripheral: CBPeripheralManager, didReceiveRead request: CBATTRequest) {
        peripheral.respond(to: request, withResult: .readNotPermitted)
    }

    /// One answer for all requests, always to the first one. A value that no encounter will read must fail, or the
    /// neighbour would believe that it arrived.
    func peripheralManager(_ peripheral: CBPeripheralManager, didReceiveWrite requests: [CBATTRequest]) {
        guard let first = requests.first else { return }
        var values: [(UUID, Data)] = []
        for request in requests {
            let id = request.central.identifier
            guard request.offset == 0, request.characteristic.uuid == Self.rx, let value = request.value,
                  (2...ValueFraming.maxValue).contains(value.count), guests[id] != nil else {
                peripheral.respond(to: first, withResult: .requestNotSupported)
                if request.characteristic.uuid == Self.rx { closeGuest(id, "bad framing") }
                return
            }
            values.append((id, value))
        }
        peripheral.respond(to: first, withResult: .success)
        for (id, value) in values {
            guard let guest = guests[id] else { continue }
            if guest.driver.received(value) { pump(id, guest) }
        }
    }

    func peripheralManagerIsReady(toUpdateSubscribers peripheral: CBPeripheralManager) {
        let late = farewells
        farewells = [:]
        late.values.forEach(sayGoodbye)
        for (id, guest) in guests { pump(id, guest) }
    }
}
