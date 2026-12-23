// SPDX-License-Identifier: GPL-3.0-or-later
import DropNetCore
import SwiftUI

struct ContactsView: View {
    @EnvironmentObject private var node: Participation
    @State private var contacts: [Contact] = []

    var body: some View {
        List {
            Section {
                NavigationLink { MyCodeView() } label: { Label("My code", systemImage: "qrcode") }
                    .disabled(node.me == nil)
                    .accessibilityIdentifier("myCode")
            } footer: {
                if node.me == nil { Text("The keys of this device cannot be used now. See Network.") }
            }
            Section("Contacts") {
                ForEach(contacts) { contact in
                    NavigationLink { ContactView(contact: contact.id) } label: {
                        VStack(alignment: .leading, spacing: 2) {
                            Text(verbatim: contact.name)
                            contact.stateLabel.font(.caption).foregroundStyle(.secondary)
                        }
                        .accessibilityElement(children: .combine)
                        .accessibilityIdentifier("contact\(contact.id)")
                    }
                }
                if contacts.isEmpty { Text("No contacts yet").foregroundStyle(.secondary) }
            }
        }
        .navigationTitle("Contacts")
        .toolbar { AddContactButton() }
        .task(id: node.revision) { contacts = (try? await node.ask { try $0.contacts() }) ?? contacts }
    }
}

extension Contact {
    var stateLabel: some View {
        switch state {
        case .verified: return Label("Verified", systemImage: "checkmark.seal")
        case .pending: return Label("To be verified", systemImage: "questionmark.circle")
        case .keyChanged: return Label("Code changed", systemImage: "exclamationmark.triangle")
        }
    }
}

struct MyCodeView: View {
    @EnvironmentObject private var node: Participation

    var body: some View {
        ScrollView {
            if let me = node.me {
                VStack(spacing: 20) {
                    QRCode(text: me.code).frame(maxWidth: 320)
                    Text("Let the other person scan this code with DropNet, or send it to them. It holds no name.")
                        .multilineTextAlignment(.center)
                    HStack {
                        Button { Clipboard.copy(me.code) } label: { Label("Copy", systemImage: "doc.on.doc") }
                        ShareLink(item: me.code) { Label("Share", systemImage: "square.and.arrow.up") }
                    }
                    .buttonStyle(.bordered)
                    Divider()
                    Text("My safety number").font(.headline)
                    SafetyNumber(number: me.safetyNumber)
                    Text("Read it to a contact who received your code in another way.")
                        .font(.footnote).foregroundStyle(.secondary).multilineTextAlignment(.center)
                }
                .padding()
                .frame(maxWidth: 480)
                .frame(maxWidth: .infinity)
            }
        }
        .navigationTitle("My code")
    }
}

/// 13 groups of 4 letters and digits; VoiceOver reads them one character at a time.
struct SafetyNumber: View {
    let number: String
    /// Room for four characters, also with large text.
    @ScaledMetric(relativeTo: .title3) private var cell: CGFloat = 76

    var body: some View {
        let groups = number.split(separator: " ").map(String.init)
        LazyVGrid(columns: [GridItem(.adaptive(minimum: cell))], spacing: 8) {
            ForEach(Array(groups.enumerated()), id: \.offset) { _, group in
                Text(verbatim: group).font(.title3.monospaced()).speechSpellsOutCharacters().fixedSize()
            }
        }
        .frame(maxWidth: 360)
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier("safetyNumber")
    }
}

struct ContactView: View {
    let contact: Int64

    @EnvironmentObject private var node: Participation
    @EnvironmentObject private var router: Router
    @Environment(\.dismiss) private var dismiss
    @State private var person: Contact?
    @State private var name = ""
    @State private var problem: LocalizedStringKey?
    @State private var renames = false
    @State private var removes = false
    /// The contact as it was when the user pressed the button: the confirmation is about the key shown then.
    @State private var confirming: Contact?

    var body: some View {
        Form {
            if let person {
                Section { person.stateLabel } footer: {
                    switch person.state {
                    case .verified: Text("Messages are locked for the key that you verified.")
                    case .pending: Text("This code arrived in a way that others could have changed. Compare the safety number before writing.")
                    case .keyChanged: Text("A different code came with this name. It can be a new installation of your contact, or somebody else.")
                    }
                }
                Section {
                    SafetyNumber(number: person.shownKey.safetyNumber).frame(maxWidth: .infinity)
                    if person.state != .verified {
                        Button("The numbers are the same") { confirming = person }
                            .accessibilityIdentifier("verify")
                    }
                } header: { Text("Safety number of this contact") } footer: {
                    Text("Your contact finds it in “My code”. Compare it in person or on a call in which you recognise the voice.")
                }
                Section {
                    if router.chat != contact {
                        Button("Write a message") { router.show(chat: contact) }
                    }
                    Button("Change the name") { name = person.name; renames = true }
                    Button("Remove this contact", role: .destructive) { removes = true }
                }
                if let problem { Label(problem, systemImage: "exclamationmark.triangle") }
            }
        }
        .formStyle(.grouped)
        .navigationTitle(Text(verbatim: person?.name ?? ""))
        .task(id: node.revision) { await load() }
        .confirmationDialog("Are all 13 groups the same?", isPresented: isConfirming, titleVisibility: .visible,
                            presenting: confirming) { shown in
            Button("Yes, verify this contact") { verify(shown) }
            Button("No", role: .cancel) {}
        } message: { shown in
            Text("From now on you can exchange messages with \(shown.name).")
        }
        .alert("Change the name", isPresented: $renames) {
            TextField("Name", text: $name)
            Button("Save") { rename() }
            Button("Do not change", role: .cancel) {}
        }
        .confirmationDialog("Remove this contact?", isPresented: $removes, titleVisibility: .visible) {
            Button("Remove", role: .destructive) { remove() }
            Button("Keep", role: .cancel) {}
        } message: {
            Text("The conversation is deleted too. Messages still on their way to \(person?.name ?? "") are cancelled, but some may still arrive.")
        }
    }

    private var isConfirming: Binding<Bool> { Binding { confirming != nil } set: { if !$0 { confirming = nil } } }

    private func load() async {
        let contact = contact
        guard let contacts = try? await node.ask({ try $0.contacts() }) else { return }
        person = contacts.first { $0.id == contact }
    }

    private func verify(_ shown: Contact) {
        Task {
            let done = try? await node.ask { try $0.verify(contact: shown.id, shown: shown.shownKey) }
            problem = done == true ? nil : "The contact changed meanwhile. Compare the number shown now."
            await load()
        }
    }

    private func rename() {
        let contact = contact, name = name
        Task {
            switch try? await node.ask({ try $0.rename(contact: contact, name: name) }) {
            case .added, .unchanged, .replaced: problem = nil
            case .nameTaken: problem = "Another contact has this name. Choose a different one."
            case .invalidName: problem = "This name cannot be used."
            default: problem = "The name could not be changed."
            }
            await load()
        }
    }

    private func remove() {
        let contact = contact
        Task {
            guard (try? await node.ask { try $0.removeContact(contact) }) != nil else {
                problem = "The contact could not be removed."
                return
            }
            router.drafts[contact] = nil
            if router.chat == contact { router.chat = nil }
            dismiss()
        }
    }
}
