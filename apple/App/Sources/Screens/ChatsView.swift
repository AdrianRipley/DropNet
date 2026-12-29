// SPDX-License-Identifier: GPL-3.0-or-later
import DropNetCore
import SwiftUI

struct ChatsView: View {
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
        .navigationTitle("Chats")
        .toolbar { AddContactButton() }
        .task(id: node.revision) { chats = (try? await node.ask { try $0.chats() }) ?? chats }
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
        case .travelling: return String(localized: "Travelling · storage reports: \(takenBy)")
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
    var stateExplanation: Text? {
        switch state {
        case .received: return nil
        case .waiting: return Text("No storage report yet. A copy may already be on its way.")
        case .travelling: return Text("Storage reported. The same device can report more than once.")
        case .delivered: return Text("A matching receipt came back. Reading is unknown.")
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
