// SPDX-License-Identifier: GPL-3.0-or-later
import DropNetCore
import DropNetLinks
import SwiftUI

struct ConversationView: View {
    let contact: Int64

    @EnvironmentObject private var node: Participation
    @EnvironmentObject private var router: Router
    @Environment(\.scenePhase) private var scene
    @State private var person: Contact?
    @State private var messages: [ChatMessage] = []
    @State private var limit = 100
    @State private var loaded = false
    @State private var text = ""
    @State private var days = 7
    @State private var sending = false
    @State private var problem: LocalizedStringKey?
    @State private var showsContact = false
    @State private var asked: Asked?

    private enum Asked: Identifiable {
        case cancel(Int64), delete(Int64)
        var id: Int64 { switch self { case .cancel(let id): return id; case .delete(let id): return -id } }
    }

    var body: some View {
        ScrollView {
            LazyVStack(spacing: 8) {
                if messages.count == limit {
                    Button("Show earlier messages") { limit += 200 }.padding(8)
                }
                ForEach(messages) { message in
                    MessageBubble(message: message).contextMenu { actions(message) }
                        .accessibilityActions { actions(message) }
                }
            }
            .padding()
        }
        .defaultScrollAnchor(.bottom)
        .overlay {
            if loaded, messages.isEmpty {
                Notice("No messages", "envelope", "What you write here is locked for your contact and carried by nearby devices.")
            }
        }
        .safeAreaInset(edge: .bottom, spacing: 0) { bottom.background(.bar) }
        .navigationTitle(Text(verbatim: person?.name ?? ""))
        #if os(iOS)
        .navigationBarTitleDisplayMode(.inline)
        #endif
        .toolbar {
            Button { showsContact = true } label: { Label("Contact details", systemImage: "person.crop.circle") }
                .disabled(person == nil)
        }
        .sheet(isPresented: $showsContact) { SheetFrame { ContactView(contact: contact) } }
        .confirmationDialog(askedTitle, isPresented: isAsking, titleVisibility: .visible, presenting: asked) { asked in
            switch asked {
            case .cancel(let id): Button("Cancel sending", role: .destructive) { change { try $0.cancel(message: id) } }
            case .delete(let id): Button("Delete from this device", role: .destructive) { change { try $0.delete(message: id) } }
            }
            Button("Keep it", role: .cancel) {}
        } message: { asked in
            switch asked {
            case .cancel: Text("Asks the devices that carry it to discard it. It may have arrived already.")
            case .delete: Text("The message is removed only here, not from the device of your contact.")
            }
        }
        .task(id: Key(revision: node.revision, limit: limit, visible: visible)) { await load() }
        .onAppear { text = router.drafts[contact] ?? "" }
        .onChange(of: text) { _, new in router.drafts[contact] = new.isEmpty ? nil : new }
    }

    private struct Key: Equatable { let revision, limit: Int; let visible: Bool }

    /// Somebody can be reading: the app is in use and nothing is above the conversation.
    private var visible: Bool {
        scene == .active && router.place == .chats && router.chat == contact && router.adding == nil && !showsContact
    }

    private var isAsking: Binding<Bool> { Binding { asked != nil } set: { if !$0 { asked = nil } } }

    private var askedTitle: LocalizedStringKey {
        if case .cancel = asked { return "Cancel sending?" }
        return "Delete this message?"
    }

    private func load() async {
        let contact = contact, limit = limit, visible = visible
        guard let (person, messages) = try? await node.ask({ node -> (Contact?, [ChatMessage]) in
            let person = try node.contacts().first { $0.id == contact }
            if visible { try node.markRead(contact: contact) }
            return (person, try node.messages(contact: contact, limit: limit))
        }) else { return }
        // Removed meanwhile.
        guard let person else { if router.chat == contact { router.chat = nil }; return }
        self.person = person
        if self.messages != messages { self.messages = messages }
        loaded = true
    }

    private func change(_ work: @escaping (NodeAPI) throws -> Bool) {
        Task { if (try? await node.ask(work)) != true { problem = "This message can no longer be changed." } }
    }

    @ViewBuilder private func actions(_ message: ChatMessage) -> some View {
        if !message.unsupported {
            Button { Clipboard.copyPrivate(message.text) } label: { Label("Copy", systemImage: "doc.on.doc") }
        }
        if message.state == .waiting || message.state == .travelling {
            Button(role: .destructive) { asked = .cancel(message.id) } label: {
                Label("Cancel sending", systemImage: "xmark.circle")
            }
        } else {
            Button(role: .destructive) { asked = .delete(message.id) } label: { Label("Delete", systemImage: "trash") }
        }
    }

    // MARK: Writing

    @ViewBuilder private var bottom: some View {
        VStack(alignment: .leading, spacing: 8) {
            if let problem {
                HStack(alignment: .firstTextBaseline) {
                    Label(problem, systemImage: "exclamationmark.triangle").font(.footnote)
                    Spacer()
                    Button { self.problem = nil } label: { Label("Close", systemImage: "xmark").labelStyle(.iconOnly) }
                }
            }
            switch person?.state {
            case .verified: composer
            case .pending: blocked("Nothing is sent until you have verified this contact.")
            case .keyChanged: blocked("The code of this contact has changed. Nothing is sent until you verify it again.")
            case nil: EmptyView()
            }
        }
        .padding(.horizontal)
        .padding(.vertical, 8)
    }

    private func blocked(_ why: LocalizedStringKey) -> some View {
        HStack {
            Label(why, systemImage: "person.fill.questionmark").font(.callout)
            Spacer()
            Button("Verify") { showsContact = true }.buttonStyle(.bordered)
        }
    }

    private var composer: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(alignment: .bottom, spacing: 8) {
                Menu {
                    Picker("The message travels for", selection: $days) {
                        Text("1 day").tag(1)
                        Text("3 days").tag(3)
                        Text("7 days").tag(7)
                    }
                    .pickerStyle(.inline)
                } label: { Label("Travels for \(days) days", systemImage: "timer").labelStyle(.iconOnly) }
                .fixedSize()
                .padding(.bottom, 4)
                TextField("Message", text: $text, axis: .vertical)
                    .lineLimit(1...6)
                    .textFieldStyle(.roundedBorder)
                    .accessibilityIdentifier("message")
                    #if os(macOS)
                    .onSubmit(send)
                    #endif
                Button(action: send) { Label("Send", systemImage: "arrow.up.circle.fill").labelStyle(.iconOnly).font(.title2) }
                    .buttonStyle(.borderless)
                    .keyboardShortcut(.return, modifiers: .command)
                    .disabled(sending || text.allSatisfy(\.isWhitespace) || (room ?? 0) < 0)
                    .accessibilityIdentifier("send")
            }
            HStack {
                Text("Travels for \(days) days")
                Spacer()
                if let room {
                    if room < 0 { Text("Too long").foregroundStyle(.red) } else { Text("Space left: \(room)") }
                }
            }
            .font(.caption).foregroundStyle(.secondary)
        }
    }

    private var room: Int? { MessageRoom.left(text) }

    private func send() {
        guard !sending, !text.allSatisfy(\.isWhitespace) else { return }
        sending = true
        problem = nil
        let text = text, days = days, contact = contact
        Task {
            let result = try? await node.ask { try $0.send(contact: contact, text: text, days: days) }
            sending = false
            switch result {
            case .saved:
                // Also when this view is gone: the text must not come back as if it had not been sent.
                if router.drafts[contact] == text { router.drafts[contact] = nil }
                if self.text == text { self.text = "" }
            case .notVerified: problem = "Nothing is sent until you have verified this contact."
            case .noIdentity: problem = "The keys of this device cannot be used now. See Network."
            case .empty: problem = "Write something first."
            case .tooLong: problem = "The message is too long."
            case .full: problem = "Too many of your messages are still travelling. Cancel one or wait."
            case nil: problem = "The message could not be saved. It has not been sent."
            }
        }
    }
}

private struct MessageBubble: View {
    let message: ChatMessage

    var body: some View {
        HStack {
            if message.own { Spacer(minLength: 48) }
            VStack(alignment: message.own ? .trailing : .leading, spacing: 4) {
                if message.unsupported {
                    Text("Message of a kind that this version cannot show").italic()
                } else {
                    Text(verbatim: message.text)
                }
                HStack(spacing: 4) {
                    Text(message.shownTime.shortStamp)
                    if let state = message.stateText {
                        Image(systemName: message.stateImage).accessibilityHidden(true)
                        state
                    }
                }
                .font(.caption2).foregroundStyle(.secondary)
            }
            .padding(.horizontal, 12).padding(.vertical, 8)
            .background(message.own ? Color.accentColor.opacity(0.18) : Color.gray.opacity(0.18),
                        in: RoundedRectangle(cornerRadius: 16))
            .accessibilityElement(children: .combine)
            .accessibilityHint(message.stateExplanation ?? Text(verbatim: ""))
            #if os(macOS)
            .help(message.stateExplanation ?? Text(verbatim: ""))
            #endif
            if !message.own { Spacer(minLength: 48) }
        }
    }
}
