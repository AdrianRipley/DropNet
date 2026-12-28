// SPDX-License-Identifier: GPL-3.0-or-later
import XCTest
@testable import DropNetLinks

final class ValueCodecTests: XCTestCase {
    func testSharedVectors() throws {
        let file = root.appendingPathComponent("protocol/vectors/values.txt")
        var limit = 0, frames: [Data] = [], values: [Data] = [], groups = 0
        func check() throws {
            guard limit > 0 else { return }
            groups += 1
            var out = ValueFraming(), back = ValueFraming()
            XCTAssertEqual(frames.flatMap { out.cut($0, limit: limit) }, values, "values of \(limit) bytes")
            XCTAssertEqual(try values.flatMap { try back.join($0) }, frames)
        }
        for line in try String(contentsOf: file, encoding: .utf8).split(separator: "\n") {
            if line.hasPrefix("[") {
                try check()
                limit = Int(line.split(separator: " ")[2])!
                frames = []; values = []
            } else if line.hasPrefix("frame_") {
                frames.append(hex(line.split(separator: "=")[1]))
            } else if line.hasPrefix("value=") {
                values.append(hex(line.dropFirst(6)))
            }
        }
        try check()
        XCTAssertGreaterThanOrEqual(groups, 3)
    }

    func testCounterGoesAroundAndEveryLengthComesBack() throws {
        var out = ValueFraming(), back = ValueFraming()
        for length in 1...maxFrame {
            let frame = Data((0..<length).map { UInt8(truncatingIfNeeded: $0 &* 7) })
            let values = out.cut(frame, limit: 20)
            XCTAssertTrue(values.allSatisfy { (2...20).contains($0.count) })
            XCTAssertEqual(try values.flatMap { try back.join($0) }, [frame])
        }
        XCTAssertEqual(out.cut(Data(count: 1013), limit: 9999).map(\.count), [512, 503])
    }

    func testBadValuesAreRefused() throws {
        func refused(_ values: [Data], _ message: String) {
            var back = ValueFraming()
            XCTAssertThrowsError(try values.forEach { _ = try back.join($0) }, message)
        }
        refused([Data()], "empty")
        refused([Data([0x80])], "without content")
        refused([Data([0x81, 9])], "counter that does not start at 0")
        refused([Data([0x80, 9]), Data([0x80, 9])], "repeated")
        refused([Data([0x80, 9]), Data([0x82, 9])], "lost")
        refused([Data([0x80]) + Data(count: 512)], "too long")
        refused([Data([0]) + Data(count: 511), Data([1]) + Data(count: 511), Data([0x82, 1, 2, 3])], "frame of 1025 bytes")
        refused([Data([0]) + Data(count: 511), Data([1]) + Data(count: 511), Data([2, 1, 2])], "no room for a final byte")
        var back = ValueFraming()
        XCTAssertEqual(try [Data([0]) + Data(count: 511), Data([1]) + Data(count: 511), Data([0x82, 1, 2])]
            .flatMap { try back.join($0) }.map(\.count), [1024])
    }

    func testSharedVectorsOfBadValues() throws {
        let file = root.appendingPathComponent("protocol/vectors/invalid_values.txt")
        let groups = try String(contentsOf: file, encoding: .utf8).components(separatedBy: "\n[").dropFirst()
        XCTAssertGreaterThanOrEqual(groups.count, 6)
        for group in groups {
            let values = group.split(separator: "\n").filter { $0.hasPrefix("value=") }.map { hex($0.dropFirst(6)) }
            var back = ValueFraming()
            XCTAssertThrowsError(try values.forEach { _ = try back.join($0) }, String(group.prefix(40)))
        }
    }

    func testStreamCutAnywhere() throws {
        var out = StreamFraming()
        let frames = [1, 501, 1013, 1024, 2].map { Data(repeating: UInt8($0 & 0xFF), count: $0) }
        let stream = frames.reduce(Data()) { $0 + out.cut($1, limit: 0)[0] }
        for step in [1, 2, 3, 700, stream.count] {
            var back = StreamFraming(), got: [Data] = [], rest = stream
            while !rest.isEmpty { got += try back.join(rest.prefix(step)); rest = rest.dropFirst(step) }
            XCTAssertEqual(got, frames, "pieces of \(step) bytes")
        }
        for bad in [Data([0, 0]), Data([4, 1]), Data([0xFF, 0xFF])] {
            var back = StreamFraming()
            XCTAssertThrowsError(try back.join(bad))
        }
    }
}

let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
    .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()

func hex(_ text: Substring) -> Data {
    let digits = Array(text.utf8).map { UInt8($0 > 57 ? $0 - 87 : $0 - 48) }
    return Data(stride(from: 0, to: digits.count - 1, by: 2).map { digits[$0] << 4 | digits[$0 + 1] })
}
