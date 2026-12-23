// SPDX-License-Identifier: GPL-3.0-or-later
import Foundation

// Validation of public input only. Variable-time, as in node/dropnet_node/ed25519_check.py.
func canonical(_ bytes: [UInt8]) -> Bool {
    let p: [UInt8] = [237] + Array(repeating: 255, count: 30) + [127]
    return bytes.count == 32 && bytes.reversed().lexicographicallyPrecedes(p.reversed())
}

// 17 limbs of 15 bits. Products folded by 2^255 = 19 mod p fit in 39 bits.
private struct Field: Equatable {
    private var limbs: [Int64]
    static let one = Field([1])
    static let zero = Field([])
    static let d = Field([163,120,89,19,202,77,235,117,171,216,65,65,77,10,112,0,
                          152,232,121,119,121,64,199,140,115,254,111,43,238,108,3,82])
    static let sqrtMinusOne = Field([176,160,14,74,39,27,238,196,120,228,47,173,6,24,67,47,
                                     167,215,251,61,153,0,77,43,11,223,193,79,128,36,131,43])

    init(_ bytes: [UInt8]) {
        limbs = [Int64](repeating: 0, count: 17)
        for i in 0..<min(255, bytes.count * 8) where bytes[i/8] & (1 << (i%8)) != 0 {
            limbs[i/15] |= 1 << (i%15)
        }
    }

    private init(reducing a: [Int64]) {
        limbs = a
        repeat {
            for i in 0..<16 {
                limbs[i+1] += limbs[i] >> 15
                limbs[i] &= 32767
            }
            limbs[0] += 19 * (limbs[16] >> 15)
            limbs[16] &= 32767
        } while limbs[0] > 32767
        if limbs[0] >= 32749 && limbs.dropFirst().allSatisfy({ $0 == 32767 }) {
            self = Field([UInt8(limbs[0] - 32749)])
        }
    }

    static func + (a: Field, b: Field) -> Field {
        Field(reducing: zip(a.limbs, b.limbs).map(+))
    }

    static func - (a: Field, b: Field) -> Field {
        var c = zip(a.limbs, b.limbs).map { $0 - $1 + 65534 }
        c[0] -= 36 // add 2p before subtracting
        return Field(reducing: c)
    }

    static func * (a: Field, b: Field) -> Field {
        var c = [Int64](repeating: 0, count: 17)
        for i in 0..<17 {
            for j in 0..<17 {
                c[(i+j)%17] += a.limbs[i] * b.limbs[j] * (i+j >= 17 ? 19 : 1)
            }
        }
        return Field(reducing: c)
    }
}

private struct Point {
    let x, y, z, t: Field
    var neutral: Bool { x == .zero && y == z }

    // RFC 8032 §5.1.4
    static func + (p: Point, q: Point) -> Point {
        let a = (p.y - p.x) * (q.y - q.x)
        let b = (p.y + p.x) * (q.y + q.x)
        let c = p.t * q.t * (Field.d + Field.d), d = (p.z + p.z) * q.z
        let e = b - a, f = d - c, g = d + c, h = b + a
        return Point(x: e*f, y: g*h, z: f*g, t: e*h)
    }
}

private let edOrder: [UInt8] = [237,211,245,92,26,99,18,88,214,156,247,162,222,249,222,20,
                          0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,16]

func canonicalSignature(_ signature: Data) -> Bool {
    signature.count == 64 && signature.suffix(32).reversed().lexicographicallyPrecedes(edOrder.reversed())
        && validEd(signature.prefix(32))
}

func validEd(_ data: Data) -> Bool {
    guard data.count == 32 else { return false }
    var bytes = Array(data)
    bytes[31] &= 127
    guard canonical(bytes) else { return false }
    let y = Field(bytes), u = y*y - .one, v = Field.d*y*y + .one
    let v3 = v*v*v, base = u*v3*v3*v
    var power = Field.one
    for bit in (0..<252).reversed() { // (p-5)/8 = 2^252 - 3
        power = power * power
        if bit != 1 { power = power * base }
    }
    var x = u * v3 * power
    if v*x*x != u { x = x * Field.sqrtMinusOne }
    // Both signs have the same order. Both encodings with x=0 must be rejected.
    guard x != .zero, v*x*x == u else { return false }
    var point = Point(x: x, y: y, z: .one, t: x*y)
    var result = Point(x: .zero, y: .one, z: .one, t: .zero)
    for i in 0...252 {
        if edOrder[i/8] & (1 << (i%8)) != 0 { result = result + point }
        point = point + point
    }
    return result.neutral
}
