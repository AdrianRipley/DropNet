// SPDX-License-Identifier: GPL-3.0-or-later
import Foundation
import XCTest
#if canImport(AppKit)
import AppKit
#endif

/// The app cannot be built without a Mac, but its texts can be compared with their translations anywhere.
final class AppTextTests: XCTestCase {
    private let apple = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
        .deletingLastPathComponent().deletingLastPathComponent()

    private struct Catalog: Decodable {
        struct Entry: Decodable { var shouldTranslate: Bool?; var localizations: [String: Words]? }
        struct Words: Decodable { var stringUnit: Unit?; var variations: Variations? }
        struct Variations: Decodable { var plural: [String: Words] }
        struct Unit: Decodable { var value: String }
        var sourceLanguage: String
        var strings: [String: Entry]
    }

    private func catalog(_ name: String) throws -> Catalog {
        try JSONDecoder().decode(Catalog.self, from: Data(contentsOf: apple.appending(path: "App/Resources/\(name).xcstrings")))
    }

    /// Without the files that show nothing: their words are for the test report, which is in English.
    private func sources() throws -> [String] {
        var texts: [String] = []
        for folder in ["App/Sources", "App/LiveActivity"] {
            let files = try XCTUnwrap(FileManager.default.enumerator(at: apple.appending(path: folder), includingPropertiesForKeys: nil))
            for case let file as URL in files where file.pathExtension == "swift"
                && !["FakeNode.swift", "BluetoothLinks.swift", "NetworkLinks.swift"].contains(file.lastPathComponent) {
                texts.append(try String(contentsOf: file, encoding: .utf8))
            }
        }
        XCTAssertGreaterThan(texts.count, 15)
        return texts
    }

    /// The string literals of a file, with "%" in place of each value.
    private func literals(_ source: String) -> [(before: String, text: String)] {
        var found: [(String, String)] = []
        for line in source.split(separator: "\n") where !line.drop(while: { $0 == " " }).hasPrefix("//") {
            let line = Array(line)
            var at = 0, before = ""
            while at < line.count {
                guard line[at] == "\"" else { before.append(line[at]); at += 1; continue }
                var text = ""
                at += 1
                while at < line.count, line[at] != "\"" {
                    guard line[at] == "\\", at + 1 < line.count else { text.append(line[at]); at += 1; continue }
                    at += 2
                    guard line[at - 1] == "(" else { continue }
                    var depth = 1
                    while at < line.count, depth > 0 {
                        if line[at] == "(" { depth += 1 } else if line[at] == ")" { depth -= 1 }
                        at += 1
                    }
                    text.append("%")
                }
                at += 1
                found.append((before, text))
                before = ""
            }
        }
        return found
    }

    /// The names of the app's own colours and drawings, and of its typefaces.
    private func assets() throws -> Set<String> {
        var names: Set = ["RethinkSans-Regular", "Rethink Sans", "SplineSansMono-Regular", "Spline Sans Mono"]
        let files = try XCTUnwrap(FileManager.default.enumerator(at: apple.appending(path: "App"), includingPropertiesForKeys: nil))
        for case let file as URL in files where ["colorset", "imageset"].contains(file.pathExtension) {
            names.insert(file.deletingPathExtension().lastPathComponent)
        }
        return names
    }

    private func plain(_ key: String) -> String {
        key.replacingOccurrences(of: "%lld", with: "%").replacingOccurrences(of: "%@", with: "%")
    }

    func testEveryTextOfTheAppIsTranslated() throws {
        let keys = Set(try catalog("Localizable").strings.keys.map(plain))
        let named = try assets()
        var used: Set<String> = []
        for (before, text) in try sources().flatMap(literals) {
            if keys.contains(text) { used.insert(text); continue }
            if named.contains(text) { continue }
            // The rest is not shown, or shown as it is.
            let words = text.first.map { $0.isUppercase || $0.isNumber } == true || text.contains { $0.isLetter } && text.contains(" ")
            let technical = ["verbatim: ", "log.add(", "reason: ", "forResource: ", "= read(", "correctionLevel = ",
                             ".lastPathComponent == ", "appending(path: ", "?? "].contains { before.hasSuffix($0) }
            XCTAssertTrue(!words || technical, "not in the catalog: \(before)\"\(text)\"")
        }
        XCTAssertEqual(keys.subtracting(used), [], "no longer used")
    }

    func testChatAndScanInstructions() throws {
        let texts = try catalog("Localizable").strings
        let english = Set(texts.map { $0.value.localizations?["en"]?.stringUnit?.value ?? $0.key })
        XCTAssertTrue(english.contains("Turn this on to verify a live scan. Otherwise compare safety numbers. Confirm any code change separately."))
        XCTAssertTrue(english.contains("Travelling · carried %lld times"))
        XCTAssertTrue(english.contains("Messages held back: %lld. Verify the sender in Contacts."))
        XCTAssertTrue(english.contains("How it works"))
        XCTAssertFalse(english.contains { $0.lowercased().contains("storage report") })
    }

    func testTranslationsAreCompleteAndTakeTheSameValues() throws {
        func values(_ text: String) -> [String] {
            text.split(separator: "%").dropFirst().map { $0.hasPrefix("lld") ? "lld" : String($0.prefix(1)) }
        }
        let table = try catalog("Localizable")
        XCTAssertEqual(table.sourceLanguage, "en")
        for (key, entry) in table.strings where entry.shouldTranslate != false {
            for language in ["en", "it", "fr", "es", "de", "pt"] {
                let context = "\(language): \(key)"
                let words = entry.localizations?[language]
                let texts: [String]
                if let sourcePlural = entry.localizations?["en"]?.variations?.plural {
                    let plural = try XCTUnwrap(words?.variations?.plural, context)
                    var categories = Set(sourcePlural.keys)
                    if ["fr", "es", "pt"].contains(language) { categories.insert("many") }
                    XCTAssertEqual(Set(plural.keys), categories, context)
                    texts = try plural.values.map { try XCTUnwrap($0.stringUnit?.value, context) }
                } else if language == "en" {
                    texts = [words?.stringUnit?.value ?? key]
                } else {
                    texts = [try XCTUnwrap(words?.stringUnit?.value, context)]
                }
                for text in texts {
                    XCTAssertFalse(text.isEmpty, context)
                    XCTAssertEqual(values("." + text), values("." + key), context)
                }
            }
        }
    }

    func testPermissionsAndDocumentTypeAreLocalized() throws {
        let project = try String(contentsOf: apple.appending(path: "project.yml"), encoding: .utf8)
        let table = try catalog("InfoPlist")
        XCTAssertEqual(table.sourceLanguage, "en")
        for key in ["NSBluetoothAlwaysUsageDescription", "NSLocalNetworkUsageDescription",
                    "NSCameraUsageDescription", "DropNet messages"] {
            let words = try XCTUnwrap(table.strings[key]?.localizations)
            let english = try XCTUnwrap(words["en"]?.stringUnit?.value)
            if key.hasPrefix("NS") { XCTAssertTrue(project.contains("\(key): \(english)\n"), key) }
            for language in ["it", "fr", "es", "de", "pt"] {
                let text = try XCTUnwrap(words[language]?.stringUnit?.value)
                XCTAssertFalse(text.isEmpty, key)
                XCTAssertNotEqual(text, english, key)
            }
        }
    }

    /// Names of symbols of the system: written after a label, or chosen by a property. File names look the same.
    private func symbols(_ source: String) -> Set<String> {
        Set(literals(source).filter { before, text in
            if before.hasSuffix("systemImage: ") || before.hasSuffix("systemName: ") { return true }
            return text.contains(".") && !text.hasSuffix(".") && !text.contains("dropnet") && !before.hasSuffix("appendingPathComponent(")
                && !before.hasSuffix("appending(path: ") && text.allSatisfy { $0.isLowercase || $0.isNumber || $0 == "." }
        }.map(\.text))
    }

    func testFileNamesAreNotSymbols() throws {
        XCTAssertEqual(symbols(#"folder.appendingPathComponent("identity.txt"); Label("Off", systemImage: "circle"); return "lock.slash""#),
                       ["circle", "lock.slash"])
        let found = try sources().map(symbols).reduce(into: Set()) { $0.formUnion($1) }
        XCTAssertTrue(found.isSuperset(of: ["checkmark.circle", "point.3.connected.trianglepath.dotted", "exclamationmark.shield", "person.2"]))
        for name in found { XCTAssertFalse([".txt", ".sqlite", ".swift"].contains { name.hasSuffix($0) }, name) }
    }

    #if canImport(AppKit)
    func testSymbolsExist() throws {
        for name in try sources().map(symbols).reduce(into: Set(), { $0.formUnion($1) }) {
            XCTAssertNotNil(NSImage(systemSymbolName: name, accessibilityDescription: nil), name)
        }
    }
    #endif
}
