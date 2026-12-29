// SPDX-License-Identifier: GPL-3.0-or-later
import DropNetCore
import DropNetLinks
import Foundation
import SwiftUI

struct ConversationView: View {
    let contact: Int64
    let overview: Overview?

    @EnvironmentObject private var node: Participation
    @EnvironmentObject private var router: Router
    @Environment(\.scenePhase) private var scene
    @State private var person: Contact?
    @State private var messages: [ChatMessage] = []
    @State private var limit = 100
    @State private var loaded = false
    @State private var text = ""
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
            thread
        }
        .rainPage()
        .defaultScrollAnchor(.bottom)
        .overlay {
            if loaded, messages.isEmpty {
                Notice("No messages", .conversation, "Verify their code to see their messages. They must verify yours to see what you send.")
            }
        }
        .safeAreaInset(edge: .bottom, spacing: 0) { bottom.background(Color("RainCanvas")) }
        .navigationTitle(Text(verbatim: person?.name ?? ""))
        #if os(iOS)
        .navigationBarTitleDisplayMode(.inline)
        #endif
        .toolbar {
            #if os(iOS)
            ToolbarItem(placement: .principal) {
                if let person {
                    HStack(spacing: 10) {
                        Avatar(name: person.name)
                        Text(verbatim: person.name).rainFont(.name).lineLimit(1)
                            .foregroundStyle(Color("RainText")).accessibilityAddTraits(.isHeader)
                    }
                }
            }
            #endif
            ToolbarItem {
                Button { showsContact = true } label: {
                    #if os(macOS)
                    if let person { Avatar(name: person.name, small: true) } else { Image(systemName: "info.circle") }
                    #else
                    Image(systemName: "info.circle")
                    #endif
                }
                .accessibilityLabel("Contact details")
                .disabled(person == nil)
            }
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

    private var thread: some View {
        let rows = messages
        return LazyVStack(spacing: 16) {
            if rows.count == limit {
                Button("Show earlier messages") { limit += 200 }.padding(8)
            }
            ForEach(Array(rows.enumerated()), id: \.element.id) { index, message in
                if index == 0 || !Calendar.current.isDate(rows[index - 1].shownTime, inSameDayAs: message.shownTime) {
                    DayLine(date: message.shownTime)
                }
                MessageBubble(message: message, name: person?.name ?? "")
                    .contextMenu { actions(message) }
                    .accessibilityActions { actions(message) }
            }
        }
        .padding(.horizontal, 20).padding(.vertical, 16)
        .frame(maxWidth: 720)
        .frame(maxWidth: .infinity)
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
            Color("RainDivider").frame(height: 1).accessibilityHidden(true)
            ChatLink(overview: overview, waiting: messages.contains { $0.state == .waiting }).rainFont(.detail)
            if let problem {
                HStack(alignment: .firstTextBaseline) {
                    Label(problem, systemImage: "exclamationmark.triangle").rainFont(.detail)
                    Spacer()
                    Button { self.problem = nil } label: { Label("Close", systemImage: "xmark").labelStyle(.iconOnly) }
                }
            }
            switch person?.state {
            case .verified:
                if let person {
                    MessageComposer(recipients: [person], text: $text, sending: $sending, problem: $problem) { sent in
                        if router.drafts[contact] == sent { router.drafts[contact] = nil }
                    }
                }
            case .pending: blocked("Verify this contact before writing.", changed: false)
            case .keyChanged: blocked("New messages are blocked. Copies already passed on may still reach the old phone.", changed: true)
            case nil: EmptyView()
            }
        }
        .padding(.horizontal)
        .padding(.vertical, 8)
        .frame(maxWidth: 720)
        .frame(maxWidth: .infinity)
        .foregroundStyle(Color("RainText"))
    }

    private func blocked(_ why: LocalizedStringKey, changed: Bool) -> some View {
        let notice = VStack(spacing: 12) {
            HStack(alignment: .top, spacing: 12) {
                RainSign(image: changed ? "RainChanged" : "RainPending")
                Text(why).rainFont(.label).fixedSize(horizontal: false, vertical: true)
            }
            .padding(16).frame(maxWidth: .infinity, alignment: .leading)
            .foregroundStyle(changed ? Color("RainOnEmber") : Color("RainOnSecondary"))
            .background(changed ? Color("RainEmber") : Color("RainSecondary"), in: RoundedRectangle(cornerRadius: 20))
            Button { showsContact = true } label: { Text("Verify").frame(maxWidth: .infinity) }
                .buttonStyle(RainAction())
            if changed, let person { StopOutstanding(person: person) }
        }
        return ViewThatFits(in: .vertical) {
            notice.fixedSize(horizontal: false, vertical: true)
            ScrollView { notice }.frame(maxHeight: 320)
        }
    }
}

struct MessageComposer: View {
    let recipients: [Contact]
    @Binding var text: String
    @Binding var sending: Bool
    @Binding var problem: LocalizedStringKey?
    let saved: (String) -> Void

    @EnvironmentObject private var node: Participation
    @Environment(\.dynamicTypeSize) private var size
    @State private var days = 3

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            if size.isAccessibilitySize {
                entry
                HStack { duration; Spacer(); sendButton }
            } else {
                HStack(alignment: .bottom, spacing: 8) {
                    duration
                    entry
                    sendButton
                }
            }
            ViewThatFits(in: .horizontal) {
                HStack { lifetime; Spacer(); remaining }
                VStack(alignment: .leading, spacing: 4) { lifetime; remaining }
            }
            .foregroundStyle(RainDetail())
        }
    }

    private var duration: some View {
        Menu {
            Picker("The message travels for", selection: $days) {
                Text("1 day").tag(1)
                Text("3 days").tag(3)
                Text("7 days").tag(7)
            }
            .pickerStyle(.inline)
        } label: {
            Image("RainDuration").foregroundStyle(Color("RainLink")).frame(width: 48, height: 56)
        }
        #if os(macOS)
        .menuStyle(.button).buttonStyle(.plain).menuIndicator(.hidden)
        #endif
        .accessibilityLabel("Travels for \(days) days")
        .fixedSize()
    }

    private var entry: some View {
        TextField("Message", text: $text, prompt: Text("Message").foregroundColor(Color("RainDetail")), axis: .vertical)
            .lineLimit(1...(size.isAccessibilitySize ? 2 : 6))
            .rainField()
            .accessibilityIdentifier("message")
            #if os(macOS)
            .onSubmit(send)
            #endif
    }

    private var sendButton: some View {
        Button(action: send) { Text("Send").frame(minWidth: 56) }
            .buttonStyle(RainAction())
            .keyboardShortcut(.return, modifiers: .command)
            .disabled(recipients.isEmpty || sending || text.allSatisfy(\.isWhitespace) || (room ?? 0) < 0)
            .accessibilityIdentifier("send")
    }

    private var lifetime: some View {
        Text("Travels for \(days) days").rainFont(.detail)
    }

    @ViewBuilder private var remaining: some View {
        if let room {
            if room < 0 {
                Label("Too long", systemImage: "exclamationmark.circle").rainFont(.label)
            } else {
                Text("Space left: \(room)").rainFont(.state)
            }
        }
    }

    private var room: Int? { MessageRoom.left(text) }

    private func send() {
        guard !sending, !recipients.isEmpty, !text.allSatisfy(\.isWhitespace) else { return }
        sending = true
        problem = nil
        let text = text, days = days, recipients = recipients
        Task {
            let result = try? await node.ask { try $0.send(to: recipients, text: text, days: days) }
            sending = false
            node.notices.afterSending(result)
            switch result {
            case .saved:
                if self.text == text { self.text = "" }
                saved(text)
            case .notVerified: problem = "Check your contacts again before writing."
            case .noIdentity: problem = "The keys of this device cannot be used now. See Network."
            case .empty: problem = "Write something first."
            case .tooLong: problem = "The message is too long."
            case .full: problem = "No room for more messages. Cancel a send or wait."
            case nil: problem = "The message could not be saved. It has not been sent."
            }
        }
    }
}

private struct DayLine: View {
    let date: Date

    private static let formatter: DateFormatter = {
        let formatter = DateFormatter()
        formatter.dateStyle = .medium
        formatter.doesRelativeDateFormatting = true
        return formatter
    }()

    var body: some View {
        HStack(spacing: 16) {
            Color("RainDivider").frame(height: 1)
            Text(verbatim: Self.formatter.string(from: date))
                .rainFont(.state).foregroundStyle(RainDetail()).layoutPriority(1)
                .multilineTextAlignment(.center).accessibilityAddTraits(.isHeader)
            Color("RainDivider").frame(height: 1)
        }
    }
}

private struct MessageBubble: View {
    @State private var explains = false
    let message: ChatMessage
    let name: String
    @Environment(\.dynamicTypeSize) private var size

    private var shape: UnevenRoundedRectangle {
        UnevenRoundedRectangle(topLeadingRadius: 20, bottomLeadingRadius: message.own ? 20 : 6,
                               bottomTrailingRadius: message.own ? 6 : 20, topTrailingRadius: 20)
    }

    var body: some View {
        let own = message.own
        let time = message.shownTime.formatted(date: .omitted, time: .shortened)
        let sender = own ? String(localized: "From you") : String(localized: "From \(name)")
        let text = message.contentText
        VStack(alignment: own ? .trailing : .leading, spacing: 6) {
            Text(verbatim: text)
                .rainFont(.body)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.horizontal, 16).padding(.vertical, 12)
                .frame(minHeight: 48)
                .foregroundStyle(own ? Color("RainOnOutgoing") : Color("RainOnIncoming"))
                .background(own ? Color("RainOutgoing") : Color("RainIncoming"), in: shape)
                .padding(own ? .leading : .trailing, size.isAccessibilitySize ? 0 : 44)
            MessageStatus(message: message, time: time)
                .onTapGesture { if own { explains = true } }
                .alert(Text(verbatim: message.stateText), isPresented: $explains) {
                    Button("OK") {}.accessibilityIdentifier("statusDetails")
                } message: { message.stateExplanation }
        }
        .frame(maxWidth: 500, alignment: own ? .trailing : .leading)
        .frame(maxWidth: .infinity, alignment: own ? .trailing : .leading)
        .accessibilityElement(children: .ignore)
        .accessibilityAddTraits(.isStaticText)
        .accessibilityLabel(Text(verbatim: [sender, text, time, message.stateText].joined(separator: ", ")))
        .accessibilityHint(message.stateExplanation ?? Text(verbatim: ""))
        #if os(macOS)
        .help(message.stateExplanation ?? Text(verbatim: ""))
        #endif
    }
}
