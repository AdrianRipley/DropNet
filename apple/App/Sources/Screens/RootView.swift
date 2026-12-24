// SPDX-License-Identifier: GPL-3.0-or-later
import DropNetCore
import SwiftUI

/// Tabs on an iPhone and in narrow windows, a sidebar on a Mac and an iPad.
struct RootView: View {
    @EnvironmentObject private var node: Participation
    @EnvironmentObject private var router: Router
    @Environment(\.horizontalSizeClass) private var width

    var body: some View {
        content
            .sheet(item: $router.adding) { AddContactView(start: $0) }
            .alert("This link is not a DropNet code.", isPresented: $router.badLink) { Button("OK") {} }
    }

    @ViewBuilder private var content: some View {
        switch node.phase {
        case .starting: ProgressView().accessibilityLabel("Starting")
        case .locked:
            ContentUnavailableView {
                Label("Not available yet", systemImage: "lock")
            } description: {
                Text("Unlock this device, then try again.")
            } actions: {
                Button("Try again") { node.tryAgain() }.buttonStyle(.borderedProminent)
            }
        case .failed: BrokenView()
        case .open:
            if !node.welcomed { WelcomeView() } else if wide { WideLayout() } else { NarrowLayout() }
        }
    }

    private var wide: Bool {
        #if os(macOS)
        return true
        #else
        return width == .regular
        #endif
    }
}

/// An empty place with an explanation.
struct Notice: View {
    private let title: LocalizedStringKey, image: String, text: LocalizedStringKey

    init(_ title: LocalizedStringKey, _ image: String, _ text: LocalizedStringKey) {
        self.title = title; self.image = image; self.text = text
    }

    var body: some View {
        ContentUnavailableView { Label(title, systemImage: image) } description: { Text(text) }
    }
}

/// The database cannot be opened. It is kept: only the user may erase it.
private struct BrokenView: View {
    @EnvironmentObject private var node: Participation

    var body: some View {
        ContentUnavailableView {
            Label("DropNet cannot open its data", systemImage: "exclamationmark.triangle")
        } description: {
            Text("Nothing has been deleted. Check that there is free space on this device, then try again.")
        } actions: {
            Button("Try again") { node.tryAgain() }.buttonStyle(.borderedProminent)
            EraseButton()
        }
    }
}

private struct NarrowLayout: View {
    @EnvironmentObject private var node: Participation
    @EnvironmentObject private var router: Router
    @State private var unread = 0

    var body: some View {
        TabView(selection: $router.place) {
            NavigationStack(path: path) {
                ChatsView().navigationDestination(for: Int64.self) { ConversationView(contact: $0).id($0) }
            }
            .tabItem { Label("Chats", systemImage: "bubble.left.and.bubble.right") }
            .badge(unread)
            .tag(Router.Place.chats)
            NavigationStack { ContactsView() }
                .tabItem { Label("Contacts", systemImage: "person.2") }
                .tag(Router.Place.contacts)
            NavigationStack { NetworkView() }
                .tabItem { Label("Network", systemImage: "point.3.connected.trianglepath.dotted") }
                .tag(Router.Place.network)
        }
        .task(id: node.revision) { unread = (try? await node.ask { try $0.overview().unread }) ?? unread }
    }

    private var path: Binding<[Int64]> {
        Binding { router.chat.map { [$0] } ?? [] } set: { router.chat = $0.last }
    }
}

private struct WideLayout: View {
    private enum Spot: Hashable { case chat(Int64), contacts, network }

    @EnvironmentObject private var node: Participation
    @EnvironmentObject private var router: Router
    @State private var chats: [Chat] = []
    /// Shown also on an iPad held upright, where the system would hide it.
    @State private var columns = NavigationSplitViewVisibility.all

    var body: some View {
        NavigationSplitView(columnVisibility: $columns) {
            List(selection: selection) {
                Section {
                    Label("Contacts", systemImage: "person.2").tag(Spot.contacts)
                        .accessibilityIdentifier("contacts")
                    Label("Network", systemImage: "point.3.connected.trianglepath.dotted").tag(Spot.network)
                        .accessibilityIdentifier("network")
                }
                Section("Chats") {
                    ForEach(chats) { ChatRow(chat: $0).tag(Spot.chat($0.id)) }
                    if chats.isEmpty { Text("No conversations yet").foregroundStyle(.secondary) }
                }
            }
            .navigationTitle("DropNet")
            .navigationSplitViewColumnWidth(min: 220, ideal: 280)
            .toolbar { AddContactButton() }
        } detail: {
            switch router.place {
            case .contacts: NavigationStack { ContactsView() }
            case .network: NavigationStack { NetworkView() }
            case .chats:
                if let chat = router.chat { NavigationStack { ConversationView(contact: chat).id(chat) } } else {
                    Notice("No conversation selected", "bubble.left.and.bubble.right",
                           "Choose one from the list, or add a contact.")
                }
            }
        }
        .navigationSplitViewStyle(.balanced)
        .task(id: node.revision) { chats = (try? await node.ask { try $0.chats() }) ?? chats }
    }

    private var selection: Binding<Spot?> {
        Binding {
            switch router.place {
            case .contacts: return .contacts
            case .network: return .network
            case .chats: return router.chat.map { .chat($0) }
            }
        } set: { spot in
            switch spot {
            case .contacts: router.place = .contacts
            case .network: router.place = .network
            case .chat(let id): router.show(chat: id)
            case nil: break
            }
        }
    }
}
