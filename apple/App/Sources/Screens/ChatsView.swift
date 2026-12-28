// SPDX-License-Identifier: GPL-3.0-or-later
import DropNetCore
import SwiftUI

struct ChatsView: View {
    @EnvironmentObject private var node: Participation
    @State private var chats: [Chat]?

    var body: some View {
        List(chats ?? []) { chat in NavigationLink(value: chat.id) { ChatRow(chat: chat) } }
            .overlay {
                if chats?.isEmpty == true {
                    ContentUnavailableView {
                        Label("No conversations yet", systemImage: "bubble.left.and.bubble.right")
                    } description: {
                        Text("Add a contact, then write the first message.")
                    }
                }
            }
            .navigationTitle("Chats")
            .toolbar { AddContactButton() }
            .task(id: node.revision) { chats = (try? await node.ask { try $0.chats() }) ?? chats }
    }
}

struct ChatRow: View {
    let chat: Chat

    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            HStack(alignment: .firstTextBaseline) {
                Text(verbatim: chat.contact.name).font(.headline).lineLimit(1)
                Spacer()
                Text(chat.last.shownTime.shortStamp).font(.caption).foregroundStyle(.secondary)
            }
            HStack {
                preview.font(.subheadline).foregroundStyle(.secondary).lineLimit(2)
                Spacer()
                if chat.unread > 0 {
                    Text(chat.unread, format: .number)
                        .font(.caption.bold()).foregroundStyle(.white)
                        .padding(.horizontal, 7).padding(.vertical, 2)
                        .background(Color.accentColor, in: Capsule())
                        .accessibilityLabel("\(chat.unread) unread messages")
                }
            }
        }
        .padding(.vertical, 4)
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier("chat\(chat.id)")
    }

    @ViewBuilder private var preview: some View {
        if chat.contact.state == .keyChanged {
            chat.contact.stateLabel.labelStyle(.titleAndIcon)
        } else if chat.last.unsupported {
            Text("Message of a kind that this version cannot show")
        } else {
            Text(verbatim: chat.last.text)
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

    /// Words of docs/ARCHITECTURE.md, section 4.
    var stateText: Text? {
        switch state {
        case .received: return nil
        case .waiting: return Text("Waiting")
        case .travelling: return Text("Travelling · taken by \(takenBy)")
        case .delivered: return Text("Delivered")
        case .expired: return Text("Expired")
        case .cancelled: return Text("Cancelled")
        }
    }

    var stateImage: String {
        switch state {
        case .received: return "envelope"
        case .waiting: return "clock"
        case .travelling: return "arrow.triangle.branch"
        case .delivered: return "checkmark.circle"
        case .expired: return "hourglass.bottomhalf.filled"
        case .cancelled: return "xmark.circle"
        }
    }

    /// What the state does and does not say.
    var stateExplanation: Text? {
        switch state {
        case .received: return nil
        case .waiting: return Text("No nearby device has taken it yet.")
        case .travelling: return Text("Other devices carry it. This does not mean that it has arrived.")
        case .delivered: return Text("It reached the other person's device. That does not mean it has been read.")
        case .expired: return Text("The time is over without a confirmation. It may have arrived all the same.")
        case .cancelled: return Text("Asks the devices that carry it to discard it. It may have arrived already.")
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
