// SPDX-License-Identifier: GPL-3.0-or-later
import Foundation

struct Entry {
    let id: Data
    let tag: UInt8
    let expires: Int64
}

protocol Relay: AnyObject {
    func item(_ id: Data) -> Item?
    func choose(_ ids: [Data], _ count: Int) -> [Data]
    func admit(_ item: Item, via: String) -> UInt8
    func learn(_ items: [Item]) -> Bool
    func taken(_ id: Data)
}

private struct Token {
    let value: Int64
    let entry: Entry
    func place(_ b: Int) -> Int { Int(value >> (32-b)) }
}

private func digest(_ nonce: Data, _ inventory: [Entry]) -> Data {
    var data = Data("DropNet/inv/4".utf8) + nonce
    for entry in inventory {
        data.append(entry.tag)
        data += entry.id
    }
    return sha256(data).prefix(8)
}

final class Encounter {
    let relay: Relay
    let initiator: Bool
    let via: String
    let hello: Hello
    let limit, duration: Int
    private let inventory: [Entry]
    private(set) var closed: String?
    private(set) var peer: Hello?
    private(set) var moved = false
    private(set) var received = 0
    var complete: Bool { completed != nil }
    private var started, completed: Int64?
    private var active: Int64 = 0
    private enum Phase { case hello, sketch, diff, list, listing, missing, transfer }
    private var phase = Phase.hello
    private var outbox: [Frame] = []
    private var salt = Data(), missing = Data()
    private var b = 0
    private var tokens: [Token] = [], listed: [Int64] = [], differs: [Bool] = []
    private var toList: ArraySlice<Int64> = []
    private var receipts: ArraySlice<Data> = []
    private var offers: ArraySlice<Data> = []
    private var unanswered = Set<Data>(), queued = Set<Data>()
    private var receiptsIn = 0, refusals = 0
    private var sentDone = false, gotDone = false

    init(_ relay: Relay, inventory: [Entry], initiator: Bool, hour: Int64, room: Int,
         via: String = "", nonce: Data = randomBytes(8), limit: Int = 10240, duration: Int = 90000) {
        self.relay = relay
        self.initiator = initiator
        self.via = via
        self.limit = limit
        self.duration = duration
        self.inventory = inventory.filter { live($0.expires, hour) }.sorted { $0.id.lexicographicallyPrecedes($1.id) }
        hello = Hello(nonce: nonce, hour: hour, size: Int.bitWidth - self.inventory.count.leadingZeroBitCount,
                      room: room, digest: digest(nonce, self.inventory))
    }

    func start(_ now: Int64) {
        guard started == nil else { return }
        started = now
        active = now
        if initiator { outbox.append(.hello(hello)) }
    }

    func tick(_ now: Int64) {
        guard closed == nil, let start = started else { return }
        if let end = completed {
            if now - end >= 5000 { closed = "done" }
        } else if now - start >= duration { abandon("time over") }
        else if (peer == nil && now - start >= 8000) || now - active >= 20000 { abandon("silence") }
    }

    private func abandon(_ reason: String) {
        closed = reason
        outbox.removeAll()
    }

    func receive(_ data: Data, _ now: Int64) {
        tick(now)
        guard started != nil, closed == nil else { return }
        active = now
        do {
            switch (phase, try Frame.decode(data)) {
            case (.hello, .hello(let remote)): greet(remote)
            case (.sketch, .sketch(let values)):
                b = values.count.trailingZeroBitCount
                differs = zip(values, sketch()).map(!=)
                outbox.append(.diff(bitmap(differs)))
                phase = .list
            case (.diff, .diff(let bytes)): try sendList(bytes)
            case (.list, .list(let end, let values)): try checkList(end, values)
            case (.missing, .missing(let end, let bytes)): try checkMissing(end, bytes)
            case (.transfer, .envelope(let item)) where !gotDone && received < hello.room:
                received += 1
                let status = relay.admit(item, via: via)
                if status == 1 { moved = true }
                outbox.append(.ack(item.id, status))
            case (.transfer, .ack(let id, let status)) where unanswered.remove(id) != nil:
                refusals = status == 0 ? refusals+1 : 0
                // The four-frame window can already contain earlier offers.
                if refusals >= 4 { offers = [] }
                if status == 1 {
                    moved = true
                    relay.taken(id)
                }
            case (.transfer, .receipts(let items)) where !gotDone && receiptsIn + items.count <= 256:
                receiptsIn += items.count
                if relay.learn(items) { moved = true }
            case (.transfer, .done) where !gotDone: gotDone = true
            default: throw Rejection.MALFORMED
            }
            pump(now)
        } catch { abandon("error") }
    }

    func poll(_ now: Int64) -> Data? {
        if phase == .listing && closed == nil && outbox.isEmpty { listFrame(now) }
        while !outbox.isEmpty {
            let frame = outbox.removeFirst()
            switch frame {
            case .envelope(let envelope):
                queued.remove(envelope.id)
                guard relay.item(envelope.id)?.isReceipt == false else { pump(now); continue }
                unanswered.insert(envelope.id)
            case .receipts:
                var batch: [Item] = []
                while batch.count < 19, let id = receipts.popFirst() {
                    if let item = relay.item(id), item.isReceipt { batch.append(item) }
                }
                if !receipts.isEmpty { outbox.insert(.receipts([]),at: 0) }
                guard !batch.isEmpty else { continue }
                moved = true
                active = now
                return Frame.receipts(batch).encode()
            default: break
            }
            active = now
            return frame.encode()
        }
        return nil
    }

    private func token(_ tag: UInt8, _ id: Data) -> Int64 {
        number(sha256(salt + Data([tag]) + id).prefix(4))
    }

    private func greet(_ remote: Hello) {
        peer = remote
        if !initiator { outbox.append(.hello(hello)) }
        if digest(remote.nonce, inventory) == remote.digest { phase = .transfer; return }
        let nonces = initiator ? hello.nonce + remote.nonce : remote.nonce + hello.nonce
        salt = sha256(Data("DropNet/link/4".utf8) + nonces).prefix(16)
        for e in inventory where live(e.expires, remote.hour) && live(e.expires, hello.hour) {
            tokens.append(Token(value: token(e.tag, e.id), entry: e))
        }
        tokens.sort {
            if $0.value != $1.value { return $0.value < $1.value }
            if $0.entry.tag != $1.entry.tag { return $0.entry.tag < $1.entry.tag }
            return $0.entry.id.lexicographicallyPrecedes($1.entry.id)
        }
        if hello.size < remote.size || (initiator && hello.size == remote.size) {
            while b < 7 && tokens.count > 16 << b { b += 1 }
            outbox.append(.sketch(sketch()))
            phase = .diff
        } else { phase = .sketch }
    }

    private func sketch() -> [Int64] {
        var values = [Int64](repeating: 0, count: 1 << b)
        for t in tokens { values[t.place(b)] ^= t.value }
        return values
    }

    private func sendList(_ bytes: Data) throws {
        differs = try bits(bytes, 1 << b)
        for t in tokens where differs[t.place(b)] && toList.last != t.value { toList.append(t.value) }
        phase = .listing
    }

    private func listFrame(_ now: Int64) {
        let batch = toList.prefix(min(255,limit-listed.count))
        listed += batch
        toList.removeFirst(batch.count)
        let late = now - (started ?? now) >= 30000
        let end: UInt8 = toList.isEmpty ? 1 : (late || listed.count == limit ? 2 : 0)
        outbox.append(.list(end,Array(batch)))
        if end != 0 { phase = .missing }
    }

    private func checkList(_ end: UInt8, _ values: [Int64]) throws {
        guard listed.count + values.count <= 100000,
              listed.isEmpty || (values.first ?? -1) > (listed.last ?? -1) else { throw Rejection.MALFORMED }
        listed += values
        if end == 0 { return }
        let ceiling = end == 2 ? (listed.last ?? -1) : Int64.max
        let sent = Set(listed)
        var known = Set<Int64>(), wanted: [Entry] = []
        for t in tokens {
            known.insert(t.value)
            let receipt = t.entry.tag == 0xa4
            let other = token(receipt ? 0xd4 : 0xa4, t.entry.id)
            if receipt { known.insert(other) }
            if t.value <= ceiling && differs[t.place(b)] && !sent.contains(t.value)
                && (receipt || !sent.contains(other)) { wanted.append(t.entry) }
        }
        let bytes = bitmap(listed.map { !known.contains($0) })
        for at in stride(from: 0, to: max(1, bytes.count), by: 1022) {
            outbox.append(.missing(at+1022 < bytes.count ? 0 : 1, Data(bytes[at...].prefix(1022))))
        }
        transfer(wanted)
    }

    private func checkMissing(_ end: UInt8, _ bytes: Data) throws {
        missing += bytes
        let needed = (listed.count+7)/8
        guard listed.isEmpty || !bytes.isEmpty, missing.count <= needed,
              end != 0 || missing.count < needed else { throw Rejection.MALFORMED }
        if end == 0 { return }
        let flags = try bits(missing, listed.count)
        let wanted = Set(listed.indices.filter { flags[$0] }.map { listed[$0] })
        transfer(tokens.filter { wanted.contains($0.value) }.map { $0.entry })
    }

    private func transfer(_ wanted: [Entry]) {
        phase = .transfer
        receipts = Array(wanted.lazy.filter { $0.tag == 0xa4 }.prefix(256).map { $0.id })[...]
        // Keep only the position in the queue. Read and recheck each batch when it can leave.
        if !receipts.isEmpty { outbox.append(.receipts([])) }
        offers = relay.choose(wanted.filter { $0.tag == 0xd4 }.map { $0.id }, min(256, peer?.room ?? 0))[...]
    }

    private func pump(_ now: Int64) {
        guard phase == .transfer else { return }
        while unanswered.count + queued.count < 4, let id = offers.popFirst() {
            if let item = relay.item(id), !item.isReceipt {
                queued.insert(id)
                outbox.append(.envelope(item))
            }
        }
        if !sentDone && queued.isEmpty && unanswered.isEmpty && offers.isEmpty {
            sentDone = true
            outbox.append(.done)
        }
        if sentDone && gotDone && completed == nil {
            completed = now
            if initiator { closed = "done" }
        }
    }
}
