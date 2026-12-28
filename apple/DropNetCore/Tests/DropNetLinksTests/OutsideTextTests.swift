// SPDX-License-Identifier: GPL-3.0-or-later
import DropNetCore
import DropNetLinks
import Foundation
import XCTest

final class OutsideTextTests: XCTestCase {
    func testOnlySpacesTabsAndLineEndsAroundACodeAreRemoved() {
        XCTAssertEqual(contactCode(" \r\n\tdropnet:1:abcd \r\n"), "dropnet:1:abcd")
        XCTAssertEqual(contactCode("dropnet:1:ab cd"), "dropnet:1:ab cd", "for the node to refuse")
        for bad in ["", "dropnet:", "DROPNET:1:aB", "https://example.org", "x dropnet:1:ab", "\u{A0}dropnet:1:ab",
                    "dropnet:" + String(repeating: "a", count: 200), "dropnet:1:a" + String(repeating: " ", count: 1_000)] {
            XCTAssertNil(contactCode(bad), bad)
        }
    }

    func testANameAlreadyUsedIsAskedAbout() throws {
        let keys = try (0..<3).map { _ in try LocalIdentity().publicIdentity }
        let people = [Contact(id: 1, name: "Bruno", key: keys[0], state: .keyChanged, pendingKey: keys[1]),
                      Contact(id: 2, name: "Carla", key: keys[2], state: .verified)]
        let new = try LocalIdentity().publicIdentity.code
        XCTAssertEqual(contactToReplace(name: " bruno", code: new, in: people)?.id, 1)
        XCTAssertNil(contactToReplace(name: "Dario", code: new, in: people))
        for known in keys { XCTAssertNil(contactToReplace(name: "Bruno", code: known.code, in: people), "nothing is replaced") }
        XCTAssertNil(contactToReplace(name: "Bruno", code: "dropnet:1:wrong", in: people))
    }

    func testAFileIsReadUpToTheLimit() throws {
        let file = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: file) }
        let content = Data((0..<200_000).map { UInt8(truncatingIfNeeded: $0) })
        try content.write(to: file)
        XCTAssertEqual(try readBundle(file), content)
        XCTAssertEqual(try readBundle(file, limit: 70_001), content.prefix(70_001))
        XCTAssertTrue(try readBundlePrefix(file, limit: content.count-1).truncated)
        XCTAssertFalse(try readBundlePrefix(file, limit: content.count).truncated)
        XCTAssertFalse(try readBundlePrefix(file, limit: content.count+1).truncated)
        XCTAssertThrowsError(try readBundle(file.appendingPathExtension("missing")))
    }
}
