// SPDX-License-Identifier: GPL-3.0-or-later
import Foundation

/// Largest frame of protocol 4 on every link.
public let maxFrame = 1024

public enum FramingError: Error { case counter, size }

/// Turns the frames of one link into the pieces that the link carries, and back. One object per link.
public protocol Framing {
    /// `limit` is the largest piece that the link takes now.
    mutating func cut(_ frame: Data, limit: Int) -> [Data]
    /// Frames completed by a piece that has arrived. After an error the link must be closed.
    mutating func join(_ piece: Data) throws -> [Data]
}

/// Values of a GATT characteristic: one byte, 0x80 on the last value of a frame plus a counter modulo 128, then up to
/// 511 bytes of the frame.
public struct ValueFraming: Framing {
    public static let maxValue = 512
    /// Notified by a peripheral that ends or refuses the link: only the central can disconnect.
    public static let close = Data([0x80])
    private var sent: UInt8 = 0
    private var expected: UInt8 = 0
    private var partial = Data()

    public init() {}

    public mutating func cut(_ frame: Data, limit: Int) -> [Data] {
        guard (1...maxFrame).contains(frame.count), limit >= 2 else { return [] }
        let step = min(limit, Self.maxValue) - 1
        var values: [Data] = []
        var rest = Data(frame)
        while !rest.isEmpty {
            let part = rest.prefix(step)
            rest = Data(rest.dropFirst(step))
            var value = Data([sent | (rest.isEmpty ? 0x80 : 0)])
            value.append(part)
            values.append(value)
            sent = (sent + 1) & 0x7F
        }
        return values
    }

    public mutating func join(_ piece: Data) throws -> [Data] {
        guard let head = piece.first, piece.count >= 2, piece.count <= Self.maxValue else { throw FramingError.size }
        guard head & 0x7F == expected else { throw FramingError.counter }
        let length = partial.count + piece.count - 1
        let last = head & 0x80 != 0
        guard length < maxFrame || (length == maxFrame && last) else { throw FramingError.size }
        expected = (expected + 1) & 0x7F
        partial.append(piece.dropFirst())
        guard last else { return [] }
        defer { partial = Data() }
        return [partial]
    }
}

/// Frames on a byte stream: length u16, then the frame. Pieces that arrive can be cut anywhere.
public struct StreamFraming: Framing {
    private var buffer = Data()

    public init() {}

    public mutating func cut(_ frame: Data, limit: Int) -> [Data] {
        precondition((1...maxFrame).contains(frame.count))
        return [Data([UInt8(frame.count >> 8), UInt8(frame.count & 0xFF)]) + frame]
    }

    public mutating func join(_ piece: Data) throws -> [Data] {
        buffer.append(piece)
        var frames: [Data] = []
        var at = buffer.startIndex
        while buffer.endIndex - at >= 2 {
            let length = Int(buffer[at]) << 8 | Int(buffer[at + 1])
            guard (1...maxFrame).contains(length) else { throw FramingError.size }
            guard buffer.endIndex - at >= 2 + length else { break }
            frames.append(Data(buffer[(at + 2)..<(at + 2 + length)]))
            at += 2 + length
        }
        buffer = Data(buffer[at...])
        return frames
    }
}
