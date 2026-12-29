// SPDX-License-Identifier: GPL-3.0-or-later
import DropNetCore
import DropNetLinks
import SwiftUI

/// Scan or paste a code, give it a name. Only a code scanned from the screen of a person who is present makes a
/// verified contact.
struct AddContactView: View {
    enum Start: Identifiable, Equatable {
        case choose, scan, code(String)
        var id: String {
            switch self {
            case .choose: return "choose"
            case .scan: return "scan"
            case .code(let code): return code
            }
        }
    }

    private enum Step: Equatable {
        case choose, scan, name(code: String, scanned: Bool)
        case done(title: String, text: String, contact: Int64?)
    }

    private enum Problem: String {
        case invalidCode, duplicateKey, isSelf, invalidName, nameTaken, notSaved

        var text: LocalizedStringKey {
            switch self {
            case .invalidCode: return "This is not a DropNet code."
            case .duplicateKey: return "Another contact already has this code."
            case .isSelf: return "This is your own code."
            case .invalidName: return "This name cannot be used."
            case .nameTaken: return "Another contact has this name. Choose a different one."
            case .notSaved: return "The contact could not be saved."
            }
        }
    }

    @EnvironmentObject private var node: Participation
    @EnvironmentObject private var router: Router
    @Environment(\.dismiss) private var dismiss
    @State private var step: Step
    @State private var name = ""
    @State private var pasted = ""
    @State private var present = false
    @State private var problem: Problem?
    @State private var saving = false
    /// The contact with this name and another code: is it the same person?
    @State private var known: Contact?
    @State private var scannedChange: Contact?
    /// The keyboard goes away with a button, or it would cover what the app answers.
    @FocusState private var typing: Bool

    init(start: Start) {
        if case .code(let code) = start { _step = State(initialValue: .name(code: code, scanned: false)) }
        else { _step = State(initialValue: start == .scan ? .scan : .choose) }
    }

    var body: some View {
        SheetFrame(closes: "Cancel") {
            content.navigationTitle("Add a contact")
                #if os(iOS)
                .navigationBarTitleDisplayMode(.inline)
                #endif
        }
    }

    @ViewBuilder private var content: some View {
        switch step {
        case .choose: choose
        case .scan:
            ScannerView { text in
                guard let code = contactCode(text) else { return false }
                step = .name(code: code, scanned: true)
                return true
            }
            .toolbar {
                ToolbarItem(placement: .primaryAction) {
                    Button("Paste") { step = .choose }.accessibilityIdentifier("pasteInstead")
                }
            }
        case .name(let code, let scanned): nameForm(code, scanned)
        case .done(let title, let text, let contact):
            ContentUnavailableView {
                Text(verbatim: title).rainFont(.title)
            } description: {
                Text(verbatim: text).rainFont(.body).foregroundStyle(RainDetail())
            } actions: {
                if let scannedChange {
                    StopOutstanding(person: scannedChange)
                    Button("Verify scanned code") { verifyScan(scannedChange) }
                        .buttonStyle(RainAction()).disabled(saving)
                    if let problem { Text(problem.text).rainFont(.detail) }
                }
                if let contact {
                    Button("Open the contact") { dismiss(); router.show(chat: contact) }.buttonStyle(RainAction())
                }
                Button("Close") { dismiss() }.rainFont(.label)
            }
            .rainPage()
        }
    }

    private var choose: some View {
        Form {
            Section {
                Button { problem = nil; step = .scan } label: {
                    Label("Scan with the camera", image: "RainScan").frame(maxWidth: .infinity)
                }
                .buttonStyle(RainAction())
                .accessibilityIdentifier("scan")
            } footer: {
                Text("Best when you are together: open “My code” on the other device.")
                    .rainFont(.detail).foregroundStyle(RainDetail())
            }
            .rainRow()
            Section {
                TextField("dropnet:1:…", text: $pasted, prompt: Text("dropnet:1:…").foregroundColor(Color("RainDetail")),
                          axis: .vertical)
                    .lineLimit(2...5)
                    .rainField()
                    .focused($typing)
                    .autocorrectionDisabled()
                    #if os(iOS)
                    .textInputAutocapitalization(.never)
                    #endif
                    .accessibilityLabel("Contact code")
                    .accessibilityIdentifier("code")
                Button("Paste") { if let text = Clipboard.text { pasted = text } }.rainFont(.label)
                Button("Go on") {
                    typing = false
                    if let code = contactCode(pasted) { problem = nil; step = .name(code: code, scanned: false) }
                    else { problem = .invalidCode }
                }
                .buttonStyle(RainAction())
                .disabled(pasted.isEmpty)
                .accessibilityIdentifier("goOn")
            } header: {
                Text("Or paste a code").textCase(nil).rainFont(.title).foregroundStyle(Color("RainText"))
            }
            .rainRow()
            problemLabel
        }
        .formStyle(.grouped)
        .rainList()
    }

    @ViewBuilder private var problemLabel: some View {
        if let problem {
            Label(problem.text, systemImage: "exclamationmark.triangle")
                .rainFont(.label).rainNotice()
                .accessibilityIdentifier(problem.rawValue)
        }
    }

    private func nameForm(_ code: String, _ scanned: Bool) -> some View {
        Form {
            Section {
                TextField("Name", text: $name, prompt: Text("Name").foregroundColor(Color("RainDetail")))
                    .rainField().focused($typing).accessibilityIdentifier("name")
            } footer: {
                Text("Only you see this name. It never leaves this device.").rainFont(.detail).foregroundStyle(RainDetail())
            }
            .rainRow()
            if scanned {
                Section {
                    Toggle("The code was on the screen of this person, who is here with me", isOn: $present)
                        .tint(Color("RainSwitchOn")).rainFont(.label)
                } footer: {
                    Text("If the code has changed, confirm it separately. Otherwise a live scan verifies the contact.")
                        .rainFont(.detail).foregroundStyle(RainDetail())
                }
                .rainRow()
            } else {
                Text("A code received in this way has to be verified: you will compare the safety number with your contact.")
                    .rainFont(.body).rainRow()
            }
            Section {
                Button("Add") { add(code, inPerson: scanned && present) }
                    .buttonStyle(RainAction())
                    .disabled(saving || name.allSatisfy(\.isWhitespace))
                    .accessibilityIdentifier("add")
                problemLabel
            }
            .rainRow()
        }
        .formStyle(.grouped)
        .rainList()
        .alert("Is it the same person?", isPresented: Binding { known != nil } set: { if !$0 { known = nil } }, presenting: known) { _ in
            Button("Same person, new device") { add(code, inPerson: scanned && present, samePerson: true) }
            Button("Somebody else", role: .cancel) { problem = .nameTaken }
        } message: { known in
            Text("You already have a contact named \(known.name), with another code. The same person has a new code after changing device or installing DropNet again. Somebody else needs another name.")
        }
    }

    private func verifyScan(_ shown: Contact) {
        saving = true
        Task {
            defer { saving = false }
            guard (try? await node.ask({ try $0.verify(contact: shown.id, shown: shown.shownKey) })) == true else {
                problem = .notSaved
                return
            }
            scannedChange = nil
            step = .done(title: String(localized: "Verified"),
                         text: String(localized: "You can write now. They need to verify your code to see your messages."),
                         contact: shown.id)
        }
    }

    private func add(_ code: String, inPerson: Bool, samePerson: Bool = false) {
        typing = false
        saving = true
        problem = nil
        let name = name
        Task {
            let answer = try? await node.ask { node -> (known: Contact?, result: (AddResult, Contact?)?) in
                if !samePerson, let known = contactToReplace(name: name, code: code, in: try node.contacts()) { return (known, nil) }
                return (nil, try node.addContact(name: name, code: code, inPerson: inPerson))
            }
            saving = false
            if let same = answer?.known { known = same; return }
            let result = answer?.result
            let contact = result?.1
            switch result?.0 {
            case .added, .replaced, .unchanged:
                let title = result?.0 == .unchanged ? String(localized: "Already in your contacts") : String(localized: "Contact added")
                let text = contact?.state == .verified
                    ? String(localized: "You can write now. They need to verify your code to see your messages.")
                    : String(localized: "Compare the safety number before writing.")
                step = .done(title: title, text: text, contact: contact?.id)
            case .keyChanged:
                if inPerson, contact?.shownKey.code == code { scannedChange = contact }
                step = .done(title: String(localized: "Code changed"),
                             text: String(localized: "Verify the code shown now, even if it is the one you had before."),
                             contact: contact?.id)
            case .duplicateKey: problem = .duplicateKey
            case .isSelf: problem = .isSelf
            case .invalidCode: problem = .invalidCode
            case .invalidName: problem = .invalidName
            case .nameTaken: problem = .nameTaken
            case nil: problem = .notSaved
            }
        }
    }
}

/// A sheet with its own title bar and a button to close it.
struct SheetFrame<Content: View>: View {
    @Environment(\.dismiss) private var dismiss
    private let closes: LocalizedStringKey
    private let content: Content

    init(closes: LocalizedStringKey = "Close", @ViewBuilder content: () -> Content) {
        self.closes = closes
        self.content = content()
    }

    var body: some View {
        NavigationStack {
            content.toolbar { ToolbarItem(placement: .cancellationAction) { Button(closes) { dismiss() }.accessibilityIdentifier("close") } }
        }
        .tint(Color("RainLink"))
        #if os(macOS)
        .frame(width: 480, height: 540)
        #endif
    }
}
