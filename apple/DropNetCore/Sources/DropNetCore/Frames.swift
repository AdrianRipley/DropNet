// SPDX-License-Identifier: GPL-3.0-or-later
import Foundation

struct Hello {
    let nonce: Data
    let hour: Int64
    let size, room: Int
    let digest: Data
}

enum Frame {
    case hello(Hello), sketch([Int64]), diff(Data), list(UInt8, [Int64]), missing(UInt8, Data)
    case envelope(Item), ack(Data, UInt8), receipts([Item]), done

    func encode() -> Data {
        switch self {
        case .hello(let h):
            var data = Data([1,4,0]) + h.nonce + be(h.hour)
            data.append(UInt8(h.size))
            return data + be(Int64(h.room), 2) + h.digest
        case .sketch(let values):
            return values.reduce(into: Data([2, UInt8(values.count.trailingZeroBitCount)])) { $0 += be($1) }
        case .diff(let bits): return Data([3]) + bits
        case .list(let end, let values): return values.reduce(into: Data([4,end])) { $0 += be($1) }
        case .missing(let end, let bits): return Data([5,end]) + bits
        case .envelope(let item): return Data([6]) + item.raw
        case .ack(let id, let status): return Data([7]) + id + Data([status])
        case .receipts(let items): return items.reduce(into: Data([8])) { $0 += $1.raw }
        case .done: return Data([9])
        }
    }

    static func decode(_ raw: Data) throws -> Frame {
        guard (1...1024).contains(raw.count) else { throw Rejection.MALFORMED }
        var r = Reader(data: raw)
        switch try r.byte() {
        case 1:
            guard (26...64).contains(raw.count), try r.byte() == 4 else { break }
            _ = try r.byte()
            let nonce = try r.take(8), hour = try r.int(4), size = try r.byte()
            guard size <= 32 else { break }
            return try .hello(Hello(nonce: nonce, hour: hour, size: Int(size), room: Int(r.int(2)), digest: r.take(8)))
        case 2:
            let b = try r.byte()
            guard b <= 7, r.data.count == 4 << b else { break }
            return try .sketch((0..<(1 << b)).map { _ in try r.int(4) })
        case 3 where (1...16).contains(r.data.count): return .diff(Data(r.data))
        case 4:
            let end = try r.byte()
            guard end <= 2, end != 0 || r.data.count == 1020, end != 2 || !r.data.isEmpty else { break }
            var tokens: [Int64] = []
            while !r.data.isEmpty {
                let t = try r.int(4)
                guard t > (tokens.last ?? -1) else { throw Rejection.MALFORMED }
                tokens.append(t)
            }
            return .list(end, tokens)
        case 5:
            let end = try r.byte()
            guard end == 1 || (end == 0 && r.data.count == 1022) else { break }
            return .missing(end, Data(r.data))
        case 6 where r.data.first == 0xd4: return try .envelope(Item(r.data))
        case 7 where r.data.count == 17:
            let id = try r.take(16), status = try r.byte()
            guard status <= 2 else { break }
            return .ack(id, status)
        case 8 where !r.data.isEmpty:
            var items: [Item] = []
            while !r.data.isEmpty { items.append(try Item(r.take(53))) }
            return .receipts(items)
        case 9 where r.data.isEmpty: return .done
        default: break
        }
        throw Rejection.MALFORMED
    }
}

func bitmap(_ flags: [Bool]) -> Data {
    var bytes = Data(repeating: 0, count: (flags.count+7)/8)
    for i in flags.indices where flags[i] { bytes[i/8] |= 128 >> (i%8) }
    return bytes
}

func bits(_ data: Data, _ count: Int) throws -> [Bool] {
    guard data.count == (count+7)/8, count%8 == 0 || (data.last ?? 0) & (255 >> (count%8)) == 0
    else { throw Rejection.MALFORMED }
    let bytes = Array(data)
    return (0..<count).map { bytes[$0/8] & (128 >> ($0%8)) != 0 }
}

let magic = Data("DropNet4".utf8)
struct FileReader {
    private var reader: Reader
    private(set) var damaged: Bool
    var finished: Bool { damaged || reader.data.isEmpty }

    init(_ data: Data) {
        damaged = !data.starts(with: magic)
        reader = Reader(data: data.dropFirst(magic.count))
    }

    // Unknown sizes are skipped, but still take one step.
    mutating func next() -> Data? {
        guard !finished else { return nil }
        guard let size = try? reader.int(2), (1...1024).contains(size),
              let raw = try? reader.take(Int(size)) else { damaged = true; return nil }
        guard [53,501,1013].contains(size) else { return nil }
        guard raw.first == (size == 53 ? 0xa4 : 0xd4) else { damaged = true; return nil }
        return raw
    }
}

func writeFile(_ items: [Item]) -> Data {
    items.reduce(into: magic) { $0 += be(Int64($1.raw.count), 2) + $1.raw }
}
