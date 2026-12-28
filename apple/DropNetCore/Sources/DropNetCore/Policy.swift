// SPDX-License-Identifier: GPL-3.0-or-later
import Foundation

// Among relayed envelopes that meet both thresholds take the oldest.
func eviction(mine: Int64, largest: Int64, now: Int64) -> (minimum: Int64, latest: Int64) {
    largest > mine + 1 ? (largest, Int64.max) : (mine, now - 2*hourMS)
}

struct Budget {
    private var stores: [(Int64, String)] = []
    private var attempts: [(Int64, String)] = []
    private var receipts: [Int64] = []
    private var reserved: [String:Int] = [:]
    private var incoming = 0
    private(set) var links = 0

    mutating func reserve(_ elapsed: Int64, via: String, initiator: Bool) -> Int? {
        guard links < 3, initiator || incoming < 2 else { return nil }
        prune(elapsed)
        links += 1
        if !initiator { incoming += 1 }
        let total = 512 - attempts.count - reserved.values.reduce(0,+)
        let local = 256 - attempts.filter { $0.1 == via }.count - reserved[via,default:0]
        let room = [64,32,16,8,4,0].first { $0 <= min(total,local) } ?? 0
        reserved[via,default:0] += room
        return room
    }

    mutating func end(unused: Int, via: String, initiator: Bool) {
        links -= 1
        if !initiator { incoming -= 1 }
        reserved[via,default:0] -= unused
        if reserved[via] == 0 { reserved[via] = nil }
    }

    mutating func consume(_ elapsed: Int64, via: String, attempt: Bool) {
        guard attempt else { return } // A known id leaves this slot reserved until the link ends.
        reserved[via,default:0] -= 1
        attempts.append((elapsed,via))
    }

    mutating func canStore(_ elapsed: Int64, via: String) -> Bool {
        prune(elapsed)
        return stores.count < 256 || (stores.count < 512 && stores.filter { $0.1 == via }.count < 8)
    }

    mutating func stored(_ elapsed: Int64, via: String) { stores.append((elapsed,via)) }

    mutating func receiptRoom(_ elapsed: Int64) -> Int {
        receipts.removeAll { $0 <= elapsed - 600000 }
        return 1024 - receipts.count
    }

    mutating func learned(_ count: Int, at elapsed: Int64) {
        receipts.append(contentsOf: repeatElement(elapsed, count: count))
    }

    private mutating func prune(_ elapsed: Int64) {
        attempts.removeAll { $0.0 <= elapsed - 600000 }
        stores.removeAll { $0.0 <= elapsed - 600000 }
    }
}

func laterKey(_ old: Data?, _ new: Data) -> Bool {
    guard let old, old.count == 36 else { return true }
    let previous = number(old.suffix(4)), next = number(new.suffix(4))
    return next > previous || (next == previous && old.lexicographicallyPrecedes(new))
}
