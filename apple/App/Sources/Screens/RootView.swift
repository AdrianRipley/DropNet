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
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .background(Color("RainCanvas").ignoresSafeArea())
            .sheet(item: $router.adding) { AddContactView(start: $0) }
            .alert("This link is not a DropNet code.", isPresented: $router.badLink) { Button("OK") {} }
            .tint(Color("RainLink"))
    }

    @ViewBuilder private var content: some View {
        switch node.phase {
        case .starting: ProgressView().accessibilityLabel("Starting")
        case .locked:
            ContentUnavailableView {
                Label("Not available yet", systemImage: "lock").rainFont(.title)
            } description: {
                Text("Unlock this device, then try again.").rainFont(.body).foregroundStyle(RainDetail())
            } actions: {
                Button("Try again") { node.tryAgain() }.buttonStyle(RainAction())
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
    private let title: LocalizedStringKey, scene: RainArt.Scene, text: LocalizedStringKey

    init(_ title: LocalizedStringKey, _ scene: RainArt.Scene, _ text: LocalizedStringKey) {
        self.title = title; self.scene = scene; self.text = text
    }

    var body: some View {
        ContentUnavailableView {
            VStack(spacing: 24) {
                RainArt(scene: scene)
                Text(title).rainFont(.title).foregroundStyle(Color("RainText"))
            }
        } description: {
            Text(text).rainFont(.body).foregroundStyle(RainDetail())
        }
    }
}

/// The database cannot be opened. It is kept: only the user may erase it.
private struct BrokenView: View {
    @EnvironmentObject private var node: Participation

    var body: some View {
        ContentUnavailableView {
            Label("DropNet cannot open its data", systemImage: "exclamationmark.triangle")
                .rainFont(.title)
        } description: {
            Text("Nothing has been deleted. Check that there is free space on this device, then try again.")
                .rainFont(.body).foregroundStyle(RainDetail())
        } actions: {
            Button("Try again") { node.tryAgain() }.buttonStyle(RainAction())
            EraseButton()
        }
    }
}

private struct NarrowLayout: View {
    @EnvironmentObject private var node: Participation
    @EnvironmentObject private var router: Router
    @State private var overview: Overview?

    var body: some View {
        TabView(selection: $router.place) {
            NavigationStack(path: path) {
                ChatsView(overview: overview).navigationDestination(for: Int64.self) {
                    ConversationView(contact: $0, overview: overview).id($0)
                }
            }
            .tabItem { Label("Chats", systemImage: "bubble.left.and.bubble.right") }
            .badge(overview?.unread ?? 0)
            .tag(Router.Place.chats)
            NavigationStack { ContactsView() }
                .tabItem { Label("Contacts", systemImage: "person.2") }
                .tag(Router.Place.contacts)
            NavigationStack { NetworkView() }
                .tabItem { Label("Network", systemImage: "point.3.connected.trianglepath.dotted") }
                .tag(Router.Place.network)
        }
        .task(id: node.revision) { overview = (try? await node.ask { try $0.overview() }) ?? overview }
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
    @State private var overview: Overview?
    /// Shown also on an iPad held upright, where the system would hide it.
    @State private var columns = NavigationSplitViewVisibility.all

    var body: some View {
        NavigationSplitView(columnVisibility: $columns) {
            List(selection: selection) {
                Section {
                    Label("Contacts", systemImage: "person.2").tag(Spot.contacts)
                        .rainFont(.label).frame(minHeight: 44)
                        .modifier(SidebarRow(selected: selection.wrappedValue == .contacts))
                        .accessibilityIdentifier("contacts")
                    Label("Network", systemImage: "point.3.connected.trianglepath.dotted").tag(Spot.network)
                        .rainFont(.label).frame(minHeight: 44)
                        .modifier(SidebarRow(selected: selection.wrappedValue == .network))
                        .accessibilityIdentifier("network")
                }
                Section {
                    ForEach(chats) { chat in
                        ChatRow(chat: chat, sidebar: true, selected: selection.wrappedValue == .chat(chat.id))
                            .modifier(SidebarRow(selected: selection.wrappedValue == .chat(chat.id)))
                            .tag(Spot.chat(chat.id))
                    }
                    if chats.isEmpty { Text("No conversations yet").rainFont(.detail).foregroundStyle(RainDetail()) }
                } header: {
                    Text("Chats").rainFont(.title).foregroundStyle(Color("RainText")).textCase(nil)
                }
            }
            #if os(macOS)
            .tint(Color("AccentColor")) // the chosen row: the system darkens it and writes on it in white
            #endif
            .scrollContentBackground(.hidden)
            .background(Color("RainSheet").ignoresSafeArea())
            .safeAreaInset(edge: .bottom) {
                ChatNotices(overview: overview, showLink: router.place == .chats && router.chat == nil)
            }
            .navigationTitle("DropNet")
            .navigationSplitViewColumnWidth(min: 240, ideal: 328)
            #if os(iOS)
            .navigationBarTitleDisplayMode(.inline)
            #endif
            .toolbar {
                #if os(iOS)
                ToolbarItem(placement: .principal) {
                    Image("RainSignature").resizable().scaledToFit().frame(maxWidth: 169, maxHeight: 32)
                        .foregroundStyle(Color("RainLink")).accessibilityLabel("DropNet")
                }
                #endif
                ToolbarItem { ChatHelp() }
                ToolbarItem { AddContactButton() }
            }
        } detail: {
            switch router.place {
            case .contacts: NavigationStack { ContactsView() }
            case .network: NavigationStack { NetworkView() }
            case .chats:
                if let chat = router.chat { NavigationStack { ConversationView(contact: chat, overview: overview).id(chat) } } else {
                    Notice("No conversation selected", .conversation,
                           "Choose one from the list, or add a contact.")
                        .rainPage()
                }
            }
        }
        .navigationSplitViewStyle(.balanced)
        .task(id: node.revision) {
            if let result = try? await node.ask({ (try $0.chats(), try $0.overview()) }) {
                chats = result.0
                overview = result.1
            }
        }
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

/// The Mac draws the chosen row by itself and changes its ink; on iPad it would be grey.
private struct SidebarRow: ViewModifier {
    let selected: Bool

    func body(content: Content) -> some View {
        #if os(iOS)
        content
            .foregroundStyle(Color(selected ? "RainOnSecondary" : "RainText"))
            .listRowBackground(RoundedRectangle(cornerRadius: 20).fill(selected ? Color("RainSecondary") : Color.clear))
        #else
        if selected { content } else { content.foregroundStyle(Color("RainText")) }
        #endif
    }
}
