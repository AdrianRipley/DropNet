// SPDX-License-Identifier: GPL-3.0-or-later
import Foundation

extension Core {
    func open(initiator: Bool, neighbour: String, link: LinkKind) throws -> Session? {
        guard neighbour.utf8.count <= 512, budget.links < 3 else { return nil }
        guard let room = budget.reserve(elapsed(),via: neighbour,initiator: initiator) else { return nil }
        let hour: Int64, entries: [Entry]
        do {
            hour = now()/hourMS
            entries = try inventory(hour)
        } catch {
            budget.end(unused: room,via: neighbour,initiator: initiator)
            throw error
        }
        let relay = Connection(self)
        let machine = Encounter(relay,inventory: entries,initiator: initiator,hour: hour,room: room,
                                via: neighbour,nonce: random(8),limit: link == .network ? 100000 : 10240,
                                duration: link == .network ? 300000 : 90000)
        return NodeSession(relay,machine)
    }
}

private final class Connection: Relay {
    let core: Core
    private(set) var attempts = 0
    init(_ core: Core) { self.core = core }

    func item(_ id: Data) -> Item? {
        guard let item = try? core.lookup(id), live(item.expires,core.now()/hourMS)
        else { return nil }
        return item
    }

    func choose(_ ids: [Data], _ count: Int) -> [Data] { (try? core.choose(ids,count)) ?? [] }

    func admit(_ item: Item, via: String) -> UInt8 {
        var pending: [Arrival] = []
        let stamp = core.elapsed()
        let status = core.accept(item,via: via,file: false,pending: &pending)
        core.budget.consume(stamp,via: via,attempt: status != 2)
        if status != 2 { attempts += 1 }
        core.enqueue(pending)
        return status
    }

    func learn(_ items: [Item]) -> Bool {
        core.learn(items)
    }

    func taken(_ id: Data) {
        core.statistics.count("envelopes_taken")
        _ = try? core.write("""
                UPDATE message SET state='travelling',taken=taken+1
                WHERE eid=? AND expires>? AND state IN ('waiting','travelling')
                """, [id,core.now()])
        core.onChange?(.other)
    }
}

private final class NodeSession: Session {
    let connection: Connection
    let machine: Encounter
    var core: Core { connection.core }
    private var outcome: Outcome?
    var closed: String? { machine.closed }
    init(_ connection: Connection, _ machine: Encounter) {
        self.connection = connection
        self.machine = machine
    }

    func start() { if outcome == nil { machine.start(core.elapsed()) } }
    func received(_ frame: Data) { if outcome == nil { machine.receive(frame,core.elapsed()) } }
    func tick() { if outcome == nil { machine.tick(core.elapsed()) } }
    func poll() -> Data? { outcome == nil ? machine.poll(core.elapsed()) : nil }

    func end() -> Outcome {
        if let outcome { return outcome }
        let complete = machine.complete && (closed == nil || closed == "done")
        let result: Outcome = machine.moved ? .moved : complete ? .idle : .failed
        outcome = result
        core.budget.end(unused: machine.hello.room-connection.attempts,via: machine.via,initiator: machine.initiator)
        core.statistics.count(complete ? "encounters_done" : "encounters_broken")
        let time = core.now()
        if complete, let peer = machine.peer {
            core.statistics.record(Meeting(via:machine.via,time:time,skew:abs(peer.hour-machine.hello.hour) >= 2))
        }
        // Wait for simultaneous links too, but bound the queue if links keep overlapping.
        if let request = core.requestMaintenance {
            if !core.deferred.isEmpty { request() }
        } else if core.budget.links == 0 || core.deferred.count >= 512 {
            while (try? core.drain(time:time, all:true)) == true {}
        }
        core.onChange?(.other)
        return result
    }
}
