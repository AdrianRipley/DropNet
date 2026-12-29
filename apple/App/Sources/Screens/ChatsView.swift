// SPDX-License-Identifier: GPL-3.0-or-later
import DropNetCore
import DropNetLinks
import SwiftUI

struct ChatsView: View {
    let overview: Overview?
    @EnvironmentObject private var node: Participation
    @State private var chats: [Chat]?

    var body: some View {
        List(chats ?? []) { chat in
            NavigationLink(value: chat.id) { ChatRow(chat: chat) }.rainRow()
        }
        .listStyle(.plain)
        .rainList()
        .overlay {
            if chats?.isEmpty == true {
                Notice("No conversations yet", .chats, "Add a contact, then write the first message.")
            }
        }
        .safeAreaInset(edge: .bottom) { ChatNotices(overview: overview) }
        .navigationTitle("Chats")
        .toolbar {
            ToolbarItem(placement: .navigation) { ChatHelp() }
            ToolbarItem { AddContactButton() }
        }
        .task(id: node.revision) { chats = (try? await node.ask { try $0.chats() }) ?? chats }
    }
}

struct ChatNotices: View {
    let overview: Overview?
    var showLink = true
    @EnvironmentObject private var router: Router

    var body: some View {
        VStack {
            if showLink { ChatLink(overview: overview, waiting: (overview?.waiting ?? 0) > 0) }
            if let held = overview?.heldBack, held > 0 {
                Button { router.place = .contacts } label: {
                    Label("Messages held back: \(held). Verify the sender in Contacts.", systemImage: "tray.full")
                }
                .accessibilityIdentifier("heldMessages")
            }
        }
        .rainFont(.detail).padding(.horizontal)
    }
}

struct ChatLink: View {
    let overview: Overview?
    let waiting: Bool
    @EnvironmentObject private var node: Participation
    @EnvironmentObject private var router: Router

    @ViewBuilder var body: some View {
        switch node.links.chatIssue(participating: node.participating, waiting: waiting,
                                    recent: overview?.encounters != 0) {
        case .paused:
            Button("Paused. Resume in Network.") { router.place = .network }
                .accessibilityIdentifier("chatPaused")
        case .denied:
            Text("Bluetooth permission denied. Check Settings.").accessibilityIdentifier("chatBluetoothDenied")
        case .poweredOff:
            Text("Bluetooth is off. Turn it on in Settings.").accessibilityIdentifier("chatBluetoothOff")
        case .unavailable:
            Button("No connection available. Check Network.") { router.place = .network }
                .accessibilityIdentifier("chatUnavailable")
        case .quiet:
            Text("No recent exchanges nearby. Keep DropNet open.").accessibilityIdentifier("chatQuiet")
        case nil: EmptyView()
        }
    }
}

struct ChatHelp: View {
    @State private var showing = false

    var body: some View {
        Button { showing = true } label: { Label("How it works", systemImage: "questionmark.circle") }
            .accessibilityIdentifier("chatHelp")
            .sheet(isPresented: $showing) {
                SheetFrame {
                    List {
                        Section {
                            Text("Messages pass from one nearby device to the next, without Internet, until they meet the person they are for. They may arrive late or not at all.")
                                .accessibilityIdentifier("chatGuide")
                            Text("Verify their code to see their messages. They must verify yours to see what you send.")
                            Text("Tap a message status for details.")
                        }.rainRow()
                        explanation("Waiting", .waiting)
                        explanation("Carried by others", .travelling)
                        explanation("Delivered", .delivered)
                        explanation("Expired", .expired)
                        explanation("Cancelled", .cancelled)
                    }
                    .rainList()
                    .navigationTitle("How it works")
                }
            }
    }

    private func explanation(_ label: LocalizedStringKey, _ state: MessageState) -> some View {
        Section { state.explanation } header: { Text(label) }.rainRow()
    }
}

struct ChatRow: View {
    let chat: Chat
    var sidebar = false
    var selected = false
    @Environment(\.dynamicTypeSize) private var size

    var body: some View {
        HStack(alignment: .top, spacing: 12) {
            Avatar(name: chat.contact.name)
            #if os(iOS)
            if selected { summary.foregroundStyle(Color("RainOnSecondary"), Color("RainOnSecondary")) }
            else { summary.foregroundStyle(Color("RainText"), RainDetail()) }
            #else
            if selected { summary }
            else { summary.foregroundStyle(Color("RainText"), RainDetail()) }
            #endif
        }
        .padding(.vertical, 8)
        .frame(minHeight: sidebar ? 76 : 88)
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier("chat\(chat.id)")
    }

    private var summary: some View {
        VStack(alignment: .leading, spacing: 5) {
            HStack(alignment: .firstTextBaseline, spacing: 6) {
                Text(verbatim: chat.contact.name).rainFont(.name).lineLimit(size.isAccessibilitySize ? nil : 1)
                Spacer(minLength: 0)
                if !size.isAccessibilitySize { time }
            }
            if size.isAccessibilitySize {
                time
                preview
                unread
            } else {
                HStack { preview; Spacer(minLength: 0); unread }
            }
            if !sidebar && chat.last.own && chat.contact.state != .keyChanged {
                MessageStatus(message: chat.last)
            }
        }
    }

    @ViewBuilder private var unread: some View {
        if chat.unread > 0 {
            Text(chat.unread, format: .number)
                .rainFont(.state).foregroundStyle(Color("RainOnPrimary"))
                .padding(.horizontal, 8).padding(.vertical, 3)
                .background(Color("RainPrimary"), in: Capsule())
                .accessibilityLabel("\(chat.unread) unread messages")
        }
    }

    private var time: some View {
        Text(verbatim: chat.last.shownTime.shortStamp)
            .rainFont(.time).foregroundStyle(.secondary)
            .fixedSize(horizontal: !size.isAccessibilitySize, vertical: true)
    }

    @ViewBuilder private var preview: some View {
        if chat.contact.state == .keyChanged {
            if selected { chat.contact.stateWords.rainFont(.state) }
            else { chat.contact.stateLabel }
        } else {
            let text = chat.last.contentText
            Group {
                if chat.last.own && !sidebar { Text("You: \(text)") }
                else { Text(verbatim: text) }
            }
            .rainFont(.preview).foregroundStyle(.secondary)
            .lineLimit(size.isAccessibilitySize ? 4 : 2)
        }
    }
}

/// Used by the lists and by the sidebar.
struct AddContactButton: View {
    @EnvironmentObject private var node: Participation
    @EnvironmentObject private var router: Router

    var body: some View {
        Button { router.adding = .choose } label: { Label("Add a contact", systemImage: "person.badge.plus") }
            .disabled(node.me == nil)
            .accessibilityIdentifier("addContact")
    }
}

extension ChatMessage {
    var own: Bool { state != .received }
    /// The clock of who wrote it may be ahead.
    var shownTime: Date { Date(timeIntervalSince1970: Double(min(created, received)) / 1000) }

    var contentText: String {
        unsupported ? String(localized: "Message of a kind that this version cannot show") : text
    }

    var stateText: String {
        switch code {
        case .current: return status
        case .earlier: return String(localized: "Earlier code") + " · " + status
        case .unknown: return String(localized: "Code unknown") + " · " + status
        }
    }

    private var status: String {
        switch state {
        case .received: return String(localized: "Received")
        case .waiting: return String(localized: "Waiting")
        case .travelling: return String(localized: "Travelling · carried \(takenBy) times")
        case .delivered: return String(localized: "Delivered")
        case .expired: return String(localized: "Expired")
        case .cancelled: return String(localized: "Cancelled")
        }
    }

    var stateImage: String {
        switch state {
        case .received: return "RainReceived"
        case .waiting: return "RainWaiting"
        case .travelling: return "RainTravelling"
        case .delivered: return "RainDelivered"
        case .expired: return "RainExpired"
        case .cancelled: return "RainCancelled"
        }
    }

    /// What the state does and does not say.
    var stateExplanation: Text? { state.explanation }
}

extension MessageState {
    var explanation: Text? {
        switch self {
        case .received: return nil
        case .waiting: return Text("No device has confirmed saving a copy yet. One may already be on its way.")
        case .travelling: return Text("A device saved a copy. The same device can count more than once.")
        case .delivered: return Text("Your contact’s device confirmed delivery. This does not mean they read it.")
        case .expired: return Text("The time is over without a confirmation. It may have arrived all the same.")
        case .cancelled: return Text("Asks the devices that carry it to discard it. It may have arrived already.")
        }
    }
}

struct MessageStatus: View {
    let message: ChatMessage
    var time: String? = nil

    var body: some View {
        let words = message.stateText
        let alignment: HorizontalAlignment = time != nil && message.own ? .trailing : .leading
        ViewThatFits(in: .horizontal) {
            line(words)
            VStack(alignment: alignment, spacing: 4) {
                if let split = words.range(of: " · ") {
                    let state = String(words[..<split.lowerBound]) + "\u{a0}·"
                    ViewThatFits(in: .horizontal) {
                        line(state)
                        stacked(state, alignment: alignment)
                    }
                    Text(verbatim: String(words[split.upperBound...]))
                        .lineLimit(1).minimumScaleFactor(0.35)
                } else {
                    stacked(words, alignment: alignment)
                }
            }
        }
        .rainFont(.state)
        .foregroundStyle(Color("RainState"))
    }

    private func line(_ words: String) -> some View {
        HStack(spacing: 8) {
            if let time { Text(verbatim: time + " ·").rainFont(.time).foregroundStyle(RainDetail()) }
            signAndWords(words)
        }
        .fixedSize()
    }

    private func stacked(_ words: String, alignment: HorizontalAlignment) -> some View {
        VStack(alignment: alignment, spacing: 4) {
            if let time { Text(verbatim: time).rainFont(.time).foregroundStyle(RainDetail()) }
            signAndWords(words)
        }
    }

    private func signAndWords(_ words: String) -> some View {
        HStack(alignment: .top, spacing: 6) {
            RainSign(image: message.stateImage)
            Text(verbatim: words).fixedSize(horizontal: false, vertical: true)
        }
    }
}

extension Date {
    /// The time today, otherwise the day.
    var shortStamp: String {
        Calendar.current.isDateInToday(self) ? formatted(date: .omitted, time: .shortened)
            : formatted(date: .numeric, time: .omitted)
    }
}
