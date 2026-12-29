// SPDX-License-Identifier: GPL-3.0-or-later
import DropNetCore
import SwiftUI

struct ContactsView: View {
    @EnvironmentObject private var node: Participation
    @State private var contacts: [Contact] = []

    var body: some View {
        List {
            Section {
                NavigationLink { MyCodeView() } label: {
                    Label { Text("My code") } icon: {
                        Image("RainQr")
                            #if os(macOS)
                            .padding(.trailing, 12)
                            #endif
                    }
                    .rainFont(.name)
                        .foregroundStyle(Color("RainOnSecondary")).frame(minHeight: 56)
                        #if os(macOS)
                        .padding(.horizontal, 12)
                        #endif
                }
                #if os(macOS)
                .listRowBackground(RoundedRectangle(cornerRadius: 20).fill(Color("RainSecondary")).padding(.horizontal, 10))
                .listRowSeparator(.hidden)
                #else
                .listRowBackground(Color("RainSecondary"))
                #endif
                .disabled(node.me == nil)
                .accessibilityIdentifier("myCode")
            } footer: {
                if node.me == nil { Text("The keys of this device cannot be used now. See Network.").rainFont(.detail) }
            }
            Section {
                ForEach(contacts) { contact in
                    NavigationLink { ContactView(contact: contact.id) } label: {
                        HStack(spacing: 16) {
                            Avatar(name: contact.name)
                            VStack(alignment: .leading, spacing: 6) {
                                Text(verbatim: contact.name).rainFont(.name)
                                contact.stateLabel
                            }
                        }
                        .frame(minHeight: 64)
                        .accessibilityElement(children: .combine)
                        .accessibilityIdentifier("contact\(contact.id)")
                    }
                }
                if contacts.isEmpty {
                    VStack(spacing: 20) {
                        RainArt(scene: .contacts)
                        Text("No contacts yet").rainFont(.body).foregroundStyle(RainDetail())
                    }
                    .frame(maxWidth: .infinity)
                }
            } header: {
                Text("Contacts").textCase(nil).rainFont(.title).foregroundStyle(Color("RainText"))
            }
            .rainRow()
        }
        .rainList()
        .navigationTitle("Contacts")
        .toolbar { AddContactButton() }
        .task(id: node.revision) { contacts = (try? await node.ask { try $0.contacts() }) ?? contacts }
    }
}

@MainActor
extension Contact {
    var stateLabel: some View {
        stateWords.rainFont(.state).foregroundStyle(state == .keyChanged ? Color("RainAlertInk") : Color("RainState"))
    }

    @ViewBuilder var stateWords: some View {
        switch state {
        case .verified: HStack(spacing: 6) { RainSign(image: "RainVerified"); Text("Verified") }
        case .pending: HStack(spacing: 6) { RainSign(image: "RainPending"); Text("To be verified") }
        case .keyChanged: HStack(spacing: 6) { RainSign(image: "RainChanged"); Text("Code changed") }
        }
    }
}

struct MyCodeView: View {
    @EnvironmentObject private var node: Participation
    @Environment(\.dynamicTypeSize) private var size

    var body: some View {
        ScrollView {
            if let me = node.me {
                VStack(spacing: 20) {
                    QRCode(text: me.code).frame(maxWidth: 320)
                    Text("Let the other person scan this code with DropNet, or send it to them. It holds no name.")
                        .multilineTextAlignment(.center)
                    let actions = size.isAccessibilitySize ? AnyLayout(VStackLayout()) : AnyLayout(HStackLayout())
                    actions {
                        Button { Clipboard.copy(me.code) } label: { Label("Copy", systemImage: "doc.on.doc") }
                        ShareLink(item: me.code) { Label("Share", systemImage: "square.and.arrow.up") }
                    }
                    .buttonStyle(RainAction(quiet: true))
                    Color("RainDivider").frame(height: 1)
                    Text("My safety number").rainFont(.title).accessibilityAddTraits(.isHeader)
                    SafetyNumber(number: me.safetyNumber)
                    Text("Read it to a contact who received your code in another way.")
                        .rainFont(.detail).foregroundStyle(RainDetail()).multilineTextAlignment(.center)
                }
                .padding()
                .frame(maxWidth: 480)
                .frame(maxWidth: .infinity)
            }
        }
        .rainPage()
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
        LazyVGrid(columns: [GridItem(.adaptive(minimum: max(76, cell)))], spacing: 8) {
            ForEach(Array(groups.enumerated()), id: \.offset) { _, group in
                Text(verbatim: group).speechSpellsOutCharacters().rainFont(.number).fixedSize()
            }
        }
        .frame(maxWidth: 320)
        .padding(12)
        .foregroundStyle(Color("RainOnSecondary"))
        .background(Color("RainSecondary"), in: RoundedRectangle(cornerRadius: 20))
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
                Section {
                    HStack(spacing: 12) {
                        Avatar(name: person.name)
                        person.stateWords.rainFont(.state)
                            .foregroundStyle(person.state == .keyChanged ? Color("RainOnEmber") : Color("RainState"))
                    }
                    .padding(.vertical, 6)
                    #if os(macOS)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.horizontal, person.state == .keyChanged ? 12 : 0)
                    .background(person.state == .keyChanged ? Color("RainEmber") : Color.clear, in: RoundedRectangle(cornerRadius: 16))
                    #endif
                } footer: {
                    Group {
                        switch person.state {
                        case .verified: Text("Messages are locked for the key that you verified.")
                        case .pending: Text("This code arrived in a way that others could have changed. Compare the safety number before writing.")
                        case .keyChanged: Text("A different code came with this name. It can be a new installation of your contact, or somebody else.")
                        }
                    }
                    .foregroundStyle(Color("RainText"))
                }
                .listRowBackground(person.state == .keyChanged ? Color("RainEmber") : Color("RainSheet"))
                Section {
                    SafetyNumber(number: person.shownKey.safetyNumber).frame(maxWidth: .infinity)
                    if person.state != .verified {
                        Button("The numbers are the same") { confirming = person }
                            .buttonStyle(RainAction())
                            .accessibilityIdentifier("verify")
                    }
                } header: { Text("Safety number of this contact") } footer: {
                    Text("Your contact finds it in “My code”. Compare it in person or on a call in which you recognise the voice.")
                }
                .rainRow()
                Section {
                    if router.chat != contact {
                        Button("Write a message") { router.show(chat: contact) }
                    }
                    Button("Change the name") { name = person.name; renames = true }
                    Button("Remove this contact", role: .destructive) { removes = true }.tint(Color("RainAlertInk"))
                }
                .rainFont(.label).rainRow()
                if let problem { Label(problem, systemImage: "exclamationmark.triangle").rainRow() }
            }
        }
        .formStyle(.grouped)
        .rainList()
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
