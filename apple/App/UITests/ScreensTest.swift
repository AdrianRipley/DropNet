// SPDX-License-Identifier: GPL-3.0-or-later
import XCTest
#if os(iOS)
import UIKit
#endif

/// Opens every screen with invented content and keeps a picture of each. Elements are found by identifier, so the same
/// steps work in all six languages, with tabs (iPhone) and with a sidebar (iPad, Mac).
@MainActor
final class ScreensTest: XCTestCase {
    private var app: XCUIApplication!

    override func setUp() async throws { continueAfterFailure = false }

    func testEnglish() throws { try everyScreen("en") }
    func testItalian() throws { try everyScreen("it") }

    func testFrench() throws { try everyScreen("fr") }
    func testSpanish() throws { try everyScreen("es") }
    func testGerman() throws { try everyScreen("de") }
    func testPortuguese() throws { try everyScreen("pt") }

    /// The app is told, because the simulator does not always obey.
    func testDark() throws {
        #if os(iOS)
        let previous = XCUIDevice.shared.appearance
        XCUIDevice.shared.appearance = .dark
        defer { XCUIDevice.shared.appearance = previous }
        #endif
        try everyScreen("en", name: "dark", ["-dark", "YES"])
    }

    #if os(iOS)
    /// Check the app window itself. The device can report dark while the app still draws a light list.
    private func darkChats() -> Bool {
        guard let image = app.windows.firstMatch.screenshot().image.cgImage,
              let gray = CGContext(data: nil, width: 32, height: 32, bitsPerComponent: 8, bytesPerRow: 32,
                                   space: CGColorSpaceCreateDeviceGray(), bitmapInfo: CGImageAlphaInfo.none.rawValue),
              let pixels = gray.data else { return false }
        gray.draw(image, in: CGRect(x: 0, y: 0, width: 32, height: 32))
        return withExtendedLifetime(gray) {
            let samples = UnsafeBufferPointer(start: pixels.assumingMemoryBound(to: UInt8.self), count: 32 * 32)
            return samples.filter { $0 < 128 }.count > samples.count / 2
        }
    }

    private func requireDarkChats() {
        let deadline = Date().addingTimeInterval(20)
        repeat {
            if darkChats() { return }
            RunLoop.current.run(until: Date().addingTimeInterval(0.5))
        } while Date() < deadline
        XCTFail("Dark appearance was requested but the visible chats window is still light")
    }

    func testLargeText() throws {
        try everyScreen("it", name: "large", ["-UIPreferredContentSizeCategoryName", "UICTContentSizeCategoryAccessibilityL"])
    }
    #endif

    func testChangedCode() {
        start("en", ["-changed-code", "YES"])
        let chat = any("chat2")
        XCTAssertTrue(chat.waitForExistence(timeout: 20))
        let row = words(chat)
        XCTAssertTrue(row.contains("Code changed"), row)
        XCTAssertFalse(row.contains("Hello! This is my new phone."), row)
        open("chat2", shows: any("stopOutstanding"))
        picture("changed-code")
        // It stays below the messages, not in a list: nothing to scroll.
        press(app.buttons["stopOutstanding"].firstMatch)
        press(button("Cancel sending"))
        XCTAssertTrue(showing("Sending stopped here.").waitForExistence(timeout: 10))
        XCTAssertFalse(any("message").exists)
    }

    func testSeparateMessages() {
        start("en", ["-both-verified", "YES"])
        XCTAssertTrue(any("chat1").waitForExistence(timeout: 20))
        go(to: "contacts", tab: 1)
        open("writeSeveral", shows: any("recipient1"))
        turnOn("recipient1")
        turnOn("recipient2")
        XCTAssertTrue(words(any("sendCount")).contains("2"))
        picture("several")
        let message = field("message")
        write("Two messages", in: message)
        press(app.buttons["send"])
        XCTAssertTrue(any("sendCount").waitForNonExistence(timeout: 20))
        for id in ["chat1", "chat2"] {
            let chat = any(id)
            XCTAssertTrue(chat.waitForExistence(timeout: 20))
            let sent = NSPredicate(format: "label CONTAINS %@ OR title CONTAINS %@ OR value CONTAINS %@",
                                   "Two messages", "Two messages", "Two messages")
            let preview = XCTNSPredicateExpectation(predicate: sent, object: chat)
            XCTAssertEqual(XCTWaiter.wait(for: [preview], timeout: 10), .completed, words(chat))
        }
    }

    func testFirstStart() throws {
        start("it", ["-first-start", "YES", "-camera-denied", "YES"])
        XCTAssertTrue(app.buttons["start"].waitForExistence(timeout: 20))
        picture("first-it")
        press(find("notNow"))
        // Nobody has asked to take part, so nothing does.
        go(to: "network", tab: 2)
        XCTAssertFalse(isOn(find("participate")))
        picture("first-network")
        #if os(macOS)
        let login = find("login")
        XCTAssertFalse(isOn(login))
        press(login)
        XCTAssertTrue(isOn(login))
        XCTAssertFalse(isOn(any("participate")))
        press(login)
        XCTAssertFalse(isOn(login))
        #endif

        // Somebody new, from the code to the first message.
        go(to: "contacts", tab: 1)
        open("myCode", shows: any("safetyNumber"))
        open("scanOther", shows: any("pasteInstead"))
        press(any("pasteInstead"))
        give(code: "dropnet:1:4UMp2bziLommwALk8fE_2RY4ZXtONQBtkGEupXgwcne4wSK066D-QB3HT0cqZGVqKyQQp2pMzOb5FGEAvafNFQ",
             name: "Test")
        press(button("Apri il contatto"))
        press(button("Verifica"))
        let number = any("safetyNumber")
        XCTAssertTrue(number.waitForExistence(timeout: 10))
        XCTAssertTrue(words(number).contains("ZRKG"), words(number))
        press(find("verify"))
        press(button("Sì, verifica questo contatto"))
        XCTAssertTrue(any("verify").waitForNonExistence(timeout: 10))
        picture("first-verified")
        press(app.buttons["close"].firstMatch)
        let message = field("message")
        write("Ciao", in: message)
        press(app.buttons["send"])
        XCTAssertTrue(showing("Ciao").waitForExistence(timeout: 10))
        picture("first-message")
    }

    private func give(code: String, name: String) {
        let place = field("code")
        write(code, in: place)
        press(find("goOn"))
        let title = field("name")
        write(name, in: title)
        press(find("add"))
    }

    /// For questions of the system, whose buttons have no identifier.
    private func button(_ label: String) -> XCUIElement {
        let same = NSPredicate(format: "label == %@ OR title == %@", label, label)
        #if os(iOS)
        return app.buttons.matching(same).firstMatch
        #else
        // Not the copy that a Mac puts on the Touch Bar, which cannot be clicked.
        let inWindow = app.windows.buttons.matching(same).firstMatch
        return inWindow.waitForExistence(timeout: 5) ? inWindow : app.dialogs.buttons.matching(same).firstMatch
        #endif
    }

    /// The Mac gives the words of a button as its title and those of a text as its value, not as its label.
    private func words(_ element: XCUIElement) -> String {
        [element.label, element.title, element.value as? String ?? ""].joined(separator: " ")
    }

    private func showing(_ text: String) -> XCUIElement {
        #if os(iOS)
        app.descendants(matching: .any).matching(NSPredicate(format: "label CONTAINS %@", text)).firstMatch
        #else
        app.staticTexts.matching(NSPredicate(format: "label CONTAINS %@ OR value CONTAINS %@", text, text)).firstMatch
        #endif
    }

    private func everyScreen(_ language: String, name: String? = nil, _ more: [String] = []) throws {
        let name = name ?? language
        start(language, more)

        XCTAssertTrue(any("chat1").waitForExistence(timeout: 20), "the list of chats did not appear")
        #if os(iOS)
        if name == "dark" { requireDarkChats() }
        #endif
        picture("\(name)-1-chats")
        press(any("chat1"))
        var message = field("message")
        // The first tap on a simulator that has just started can be lost.
        if !message.exists {
            press(any("chat1"))
            message = field("message")
        }
        XCTAssertTrue(message.waitForExistence(timeout: 10), "the conversation did not open")
        if language == "en" { XCTAssertTrue(showing("Travels for 3 days").waitForExistence(timeout: 10)) }
        picture("\(name)-2-conversation")
        write("On my way", in: message)
        press(app.buttons["send"])
        XCTAssertTrue(showing("On my way").waitForExistence(timeout: 10), "the sent message is not shown")
        picture("\(name)-3-sent")

        // Nothing can be written to a contact who is not verified.
        back(to: "chat2")
        press(any("chat2"))
        XCTAssertTrue(message.waitForNonExistence(timeout: 10), "a contact who is not verified can be written to")
        picture("\(name)-4-not-verified")

        back(to: "chat2")
        go(to: "contacts", tab: 1)
        let myCodeLabels = ["en": "My code", "it": "Il mio codice", "fr": "Mon code", "es": "Mi código",
                            "de": "Mein Code", "pt": "O meu código"]
        let myCode = find("myCode")
        XCTAssertTrue(words(myCode).contains(try XCTUnwrap(myCodeLabels[language])), words(myCode))
        picture("\(name)-5-contacts")
        open("myCode", shows: any("safetyNumber"))
        XCTAssertTrue(any("scanOther").waitForExistence(timeout: 10))
        picture("\(name)-6-my-code")
        back(leaving: "safetyNumber", to: "myCode")
        open("contact2", shows: any("safetyNumber"))
        XCTAssertTrue(find("verify").exists, "the contact did not open")
        picture("\(name)-7-contact")
        back(leaving: "verify", to: "contact2")

        press(app.buttons["addContact"].firstMatch)
        XCTAssertTrue(field("code").waitForExistence(timeout: 10), "the screen that adds a contact did not open")
        picture("\(name)-8-add")
        give(code: "dropnet:1:wrong", name: "Test")
        XCTAssertTrue(any("invalidCode").waitForExistence(timeout: 10), "a wrong code was not refused")
        #if os(iOS)
        XCTAssertTrue(app.keyboards.firstMatch.waitForNonExistence(timeout: 10), "the keyboard covers the answer")
        #endif
        picture("\(name)-9-wrong-code")
        press(app.buttons["close"].firstMatch)

        go(to: "network", tab: 2)
        XCTAssertTrue(isOn(find("participate")), "taking part is not on")
        picture("\(name)-10-network")
        try audit(name)
        open("report", shows: any("reportText"))
        if name == "en" {
            let preview = words(any("reportText"))
            XCTAssertTrue(preview.contains("bluetooth_advertising="), preview)
            XCTAssertTrue(any("shareReport").wait(for: \.isEnabled, toEqual: true, timeout: 10))
        }
        picture("\(name)-11-report")
        back(leaving: "reportText", to: "report")
        press(find("licences"))
        picture("\(name)-12-licences")
        back(to: "licences")
        // Asks before erasing.
        press(find("erase"))
        picture("\(name)-13-erase")
    }

    // MARK: Steps

    private func start(_ language: String, _ more: [String]) {
        app = XCUIApplication()
        let locales = ["en": "en_GB", "it": "it_IT", "fr": "fr_FR", "es": "es_ES", "de": "de_DE", "pt": "pt_PT"]
        // Every argument has a value: macOS reads them in pairs, takes one left alone for a file to open, and then does
        // not open the usual window.
        app.launchArguments = ["-AppleLanguages", "(\(language))", "-AppleLocale", locales[language] ?? language,
                               "-invented-node", "YES"] + more
        #if os(macOS)
        // A window closed at the end of one test is not remembered in the next one.
        app.launchArguments += ["-ApplePersistenceIgnoreState", "YES"]
        #endif
        #if os(iOS)
        XCUIDevice.shared.orientation = UIDevice.current.userInterfaceIdiom == .pad ? .landscapeLeft : .portrait
        #endif
        app.launch()
    }

    private func any(_ id: String) -> XCUIElement { app.descendants(matching: .any).matching(identifier: id).firstMatch }

    /// The system can see a text field of more lines as a text view.
    private func field(_ id: String) -> XCUIElement {
        let long = app.textViews[id].firstMatch, short = app.textFields[id].firstMatch
        for _ in 0..<20 where !short.exists {
            if long.waitForExistence(timeout: 0.5) { return long }
        }
        return short
    }

    /// Lists make their lower rows only when they are scrolled into view.
    private func find(_ id: String) -> XCUIElement {
        let element = any(id)
        if element.waitForExistence(timeout: 5), element.isHittable { return element }
        for step in 0..<36 {
            #if os(iOS)
            if step == 12 { break }
            app.swipeUp(velocity: .slow)
            #else
            // Which sign goes down depends on how the Mac is set: try one way, then the other.
            // The pointer has to be over the list, which is the last one in the window.
            let lists = app.windows.firstMatch.scrollViews
            let list = lists.element(boundBy: max(lists.count - 1, 0))
            list.hover()
            list.scroll(byDeltaX: 0, deltaY: step < 12 ? -200 : 200)
            #endif
            if element.exists, element.isHittable { return element }
        }
        keep(XCTAttachment(string: app.debugDescription), "missing-\(id)")
        XCTFail("\(id) is not on this screen")
        return element
    }

    /// A tap can be lost while the simulator is still busy, and a slow one opens a screen late:
    /// press once more when nothing has opened, then give the screen more time.
    private func open(_ id: String, shows result: XCUIElement) {
        press(find(id))
        if !result.waitForExistence(timeout: 10) {
            let again = any(id)
            if again.exists, again.isHittable { press(again) }
        }
        XCTAssertTrue(result.waitForExistence(timeout: 20), "\(id) did not open its screen")
    }

    private func press(_ element: XCUIElement) {
        XCTAssertTrue(element.waitForExistence(timeout: 10), "\(element)")
        #if os(iOS)
        element.tap()
        #else
        element.click()
        #endif
    }

    /// The keyboard can come late, and a tap that is lost never calls it.
    private func write(_ text: String, in field: XCUIElement) {
        press(field)
        #if os(iOS)
        if !app.keyboards.firstMatch.waitForExistence(timeout: 10) { press(field) }
        #endif
        field.typeText(text)
    }

    /// On iOS only the switch itself answers, not the words beside it.
    private func turnOn(_ id: String) {
        let row = find(id)
        #if os(iOS)
        row.coordinate(withNormalizedOffset: CGVector(dx: 1, dy: 0.5)).withOffset(CGVector(dx: -30, dy: 0)).tap()
        #else
        press(row)
        #endif
        let deadline = Date().addingTimeInterval(5)
        while !isOn(row), Date() < deadline { RunLoop.current.run(until: Date().addingTimeInterval(0.25)) }
        XCTAssertTrue(isOn(row), "\(id) is not on")
    }

    private func go(to place: String, tab: Int) {
        if app.tabBars.firstMatch.exists { return press(app.tabBars.buttons.element(boundBy: tab)) }
        // In a sidebar the icon of a row has the same identifier as its text and cannot be touched on iPad.
        let text = app.staticTexts.matching(identifier: place).firstMatch
        press(text.waitForExistence(timeout: 5) ? text : any(place))
    }

    /// Do not start scrolling a list until the detail has gone and the list is ready.
    private func back(leaving id: String, to target: String) {
        let detail = any(id), row = any(target)
        back()
        for _ in 0..<3 where !detail.waitForNonExistence(timeout: 10) {
            if detail.exists, !row.exists || !row.isHittable { back() }
        }
        XCTAssertTrue(detail.waitForNonExistence(timeout: 20), "Back did not close \(id) after three retries")
        XCTAssertTrue(row.waitForExistence(timeout: 20) && row.wait(for: \.isHittable, toEqual: true, timeout: 20),
                      "Back closed \(id) but \(target) did not become visible")
    }

    /// The same for a screen without an identifier of its own: the row it was opened from has to come back.
    private func back(to target: String) {
        back()
        if !any(target).waitForExistence(timeout: 10) { back() }
        XCTAssertTrue(any(target).waitForExistence(timeout: 20), "Back did not return to \(target)")
    }

    /// With a sidebar the conversations have no button to go back.
    private func back() {
        #if os(iOS)
        let named = app.navigationBars.buttons["BackButton"].firstMatch
        if named.exists { named.tap() } else if app.tabBars.firstMatch.exists {
            app.navigationBars.buttons.element(boundBy: 0).tap()
        }
        #else
        let button = app.toolbars.buttons.matching(NSPredicate(format: "label IN {'Back', 'Indietro', 'Retour', 'Atrás', 'Zurück', 'Anterior', 'Voltar'}")).firstMatch
        if button.exists, button.isEnabled { button.click() }
        #endif
    }

    private func isOn(_ element: XCUIElement) -> Bool {
        let value = element.value
        return (value as? String) == "1" || (value as? Int) == 1
    }

    private func picture(_ name: String) {
        #if os(iOS)
        let system = UIDevice.current.userInterfaceIdiom == .pad ? "ipad" : "iphone"
        #else
        let system = "mac"
        #endif
        keep(XCTAttachment(screenshot: app.windows.firstMatch.screenshot()), "\(system)-\(name)")
    }

    /// What the system says about contrast, sizes and labels is kept to be read. It does not fail the test, because it
    /// also complains about the parts of the system.
    private func audit(_ name: String) throws {
        var notes: [String] = []
        do {
            try app.performAccessibilityAudit { issue in
                notes.append("\(issue.compactDescription): \(issue.element?.debugDescription.prefix(200) ?? "")")
                return true
            }
        } catch where "\(error)".contains("failed to complete in time") || error.localizedDescription.contains("failed to complete in time") {
            notes.append("The system did not finish in time: this list is not complete.") // on slow Macs
        }
        keep(XCTAttachment(string: notes.joined(separator: "\n\n")), "accessibility-\(name)")
    }

    private func keep(_ attachment: XCTAttachment, _ name: String) {
        attachment.name = name
        attachment.lifetime = .keepAlways
        add(attachment)
    }
}
