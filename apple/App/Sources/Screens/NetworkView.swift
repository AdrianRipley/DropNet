// SPDX-License-Identifier: GPL-3.0-or-later
import DropNetCore
import DropNetLinks
import SwiftUI
import UniformTypeIdentifiers
#if os(iOS)
import UIKit
#elseif os(macOS)
import ServiceManagement
#endif

struct NetworkView: View {
    @EnvironmentObject private var node: Participation
    @EnvironmentObject private var router: Router
    @Environment(\.openURL) private var openURL
    @State private var numbers: Overview?
    @State private var receipts = true
    @State private var receiptsFailed = false
    @State private var imports = false
    @State private var exports = false
    @State private var bundle = BundleFile(data: Data())
    @State private var message: Text?
    @State private var replaces = false

    var body: some View {
        Form {
            warnings
            participation
            #if os(macOS)
            LoginSetting()
            #endif
            if let numbers { overview(numbers) }
            settings
            Section { EraseButton() }.rainRow()
        }
        .formStyle(.grouped)
        .rainList()
        .navigationTitle("Network")
        .task(id: node.revision) { await load() }
        .fileImporter(isPresented: $imports, allowedContentTypes: [.dropnet]) { result in
            if case .success(let url) = result { read(url) }
        }
        .fileExporter(isPresented: $exports, document: bundle, contentType: .dropnet, defaultFilename: "messages") { result in
            if case .failure = result { message = Text("The file could not be saved.") }
        }
        .onChange(of: router.file, initial: true) { _, url in
            if let url { router.file = nil; read(url) }
        }
        .alert("File", isPresented: Binding { message != nil } set: { if !$0 { message = nil } }, presenting: message) { _ in
            Button("OK") {}
        } message: { $0 }
        .alert("Delivery confirmations", isPresented: $receiptsFailed) {
            Button("OK") {}
        } message: {
            Text("Nothing has been deleted. Check that there is free space on this device, then try again.")
        }
        .confirmationDialog("Make new keys?", isPresented: $replaces, titleVisibility: .visible) {
            Button("Make new keys", role: .destructive) { node.replaceIdentity() }
            Button("Not now", role: .cancel) {}
        } message: { Text("Your contacts will have to scan and verify your new code. Messages locked for the old keys can no longer be opened.") }
    }

    private var participation: some View {
        Section {
            Toggle("Take part in the network", isOn: Binding { node.participating } set: { node.participate($0) })
                .rainFont(.label).tint(Color("RainSwitchOn"))
                .accessibilityIdentifier("participate")
            LabeledContent("Links opening or open") { Text(node.links.connections, format: .number).rainFont(.state) }
            LabeledContent("Bluetooth search") { node.links.search.label }
            LabeledContent("Bluetooth visibility") { node.links.advertising.label }
            LabeledContent("Local network") { networkLabel }
            #if os(iOS)
            if node.links.search == .denied || node.links.advertising == .denied || node.links.network == .denied {
                Button("Open Settings") { if let url = URL(string: UIApplication.openSettingsURLString) { openURL(url) } }
            }
            #endif
        } footer: { footer.rainFont(.detail).foregroundStyle(RainDetail()) }
        .rainRow()
    }

    private func overview(_ numbers: Overview) -> some View {
        Section {
            LabeledContent {
                Text(numbers.encounters, format: .number).rainFont(.state)
            } label: { Label("Encounters in the last hour", image: "RainEncounter") }
            LabeledContent("Last encounter") {
                if let last = numbers.lastEncounter {
                    Text(Date(timeIntervalSince1970: Double(last) / 1000).shortStamp).rainFont(.time)
                } else { Text("None yet").rainFont(.detail) }
            }
            LabeledContent {
                Text(numbers.carried, format: .number).rainFont(.state)
            } label: { Label("Carried for others", image: "RainCarried") }
            LabeledContent {
                Text(numbers.waiting, format: .number).rainFont(.state)
            } label: { Label("Waiting", image: "RainWaiting") }
            LabeledContent {
                Text(numbers.travelling, format: .number).rainFont(.state)
            } label: { Label("Travelling", image: "RainTravelling") }
            LabeledContent {
                Text(numbers.bytes, format: .byteCount(style: .file)).rainFont(.state)
            } label: { Label("Space used", image: "RainStorage") }
        } header: {
            Text("Now").textCase(nil).rainFont(.title).foregroundStyle(Color("RainText"))
        } footer: {
            Text("Your message waits until a device reports saving it. A receipt confirms delivery. It says nothing about reading.")
                .rainFont(.detail).foregroundStyle(RainDetail())
        }
        .rainRow()
    }

    @ViewBuilder private var settings: some View {
        #if LIVE_ACTIVITY && os(iOS)
        Section {
            Toggle("Show Live Activity", isOn: Binding { node.keepsActive } set: { node.keepsActive = $0 })
                .rainFont(.label).tint(Color("RainSwitchOn"))
            if node.activityUnavailable { Text("Live Activity unavailable").rainFont(.detail) }
        } footer: {
            Text("Shows the last Bluetooth check for five minutes. May use more battery.")
                .rainFont(.detail).foregroundStyle(RainDetail())
        }
        .rainRow()
        #endif
        Section {
            Toggle("Delivery confirmations", isOn: receiptsBinding)
                .rainFont(.label).tint(Color("RainSwitchOn"))
        } footer: {
            Text("Send a receipt when a message arrives here. Without a receipt, copies may travel until they expire.")
                .rainFont(.detail).foregroundStyle(RainDetail())
        }
        .rainRow()
        Section {
            Button("Import a file") { imports = true }.disabled(node.importing)
            Button("Export a file", action: export)
            if node.importing { ProgressView("Reading the file") }
        } header: { Text("File").textCase(nil).rainFont(.title).foregroundStyle(Color("RainText")) } footer: {
            Text("A .dropnet file holds the locked messages carried by this device. Move it to another device with a USB stick or in any other way.")
                .rainFont(.detail).foregroundStyle(RainDetail())
        }
        .rainRow()
        Section {
            NavigationLink("Test report") { ReportView() }.accessibilityIdentifier("report")
            NavigationLink { LicencesView() } label: { Label("Licences", image: "RainMark") }
                .accessibilityIdentifier("licences")
            LabeledContent("Version") { Text(verbatim: Participation.version).rainFont(.state) }
        }
        .rainRow()
    }

    // MARK: Texts

    @ViewBuilder private var warnings: some View {
        switch node.identityProblem {
        case .lost:
            Section {
                Label("The keys of this device are gone", systemImage: "lock.slash").rainFont(.label)
                Text("You can still carry other people's messages. To write and receive, new keys are needed.")
                Button("Make new keys…") { replaces = true }
            }
            .foregroundStyle(Color("RainOnNotice")).tint(Color("RainOnNotice"))
            .listRowBackground(Color("RainNotice"))
        case .unreadable:
            Section {
                Label("The keys of this device cannot be read now", systemImage: "lock.slash").rainFont(.label)
                Text("Nothing has been replaced. Unlock the device or start it again, then open DropNet.")
            }
            .foregroundStyle(Color("RainOnNotice")).tint(Color("RainOnNotice"))
            .listRowBackground(Color("RainNotice"))
        case nil: EmptyView()
        }
        if numbers?.clockSuspect == true {
            Section {
                Label("Some devices nearby have a different time. If the time of this device is right, change nothing.",
                      systemImage: "clock.badge.exclamationmark")
            }
            .foregroundStyle(Color("RainOnNotice")).tint(Color("RainOnNotice"))
            .listRowBackground(Color("RainNotice"))
        }
        if let held = numbers?.heldBack, held > 0 {
            Section {
                Label("Messages held back: \(held)", systemImage: "tray.full")
                Text("They are for you, but their sender is not one of your verified contacts.").rainFont(.detail)
            }
            .foregroundStyle(Color("RainOnNotice")).tint(Color("RainOnNotice"))
            .listRowBackground(Color("RainNotice"))
        }
    }

    @ViewBuilder private var networkLabel: some View {
        #if os(iOS)
        if node.participating && node.links.network == .off { Sign("Only while the app is open", systemImage: "moon") } else { node.links.network.label }
        #else
        node.links.network.label
        #endif
    }

    private var footer: Text {
        #if os(iOS)
        return Text("The switch saves your choice. In the background, the local network stops and Bluetooth is limited. If you swipe DropNet away, reopen it to resume.")
        #else
        return Text("The switch saves your choice. DropNet can work with the window closed, while the app is running and the Mac is awake.")
        #endif
    }

    // MARK: Work

    private var receiptsBinding: Binding<Bool> {
        Binding { receipts } set: { new in
            receipts = new
            Task {
                do { try await node.ask { try $0.saveReceipts(new) } }
                catch { receiptsFailed = true; await load() }
            }
        }
    }

    private func load() async {
        guard let (numbers, receipts) = try? await node.ask({ (try $0.overview(), $0.receipts) }) else { return }
        self.numbers = numbers
        self.receipts = receipts
    }

    private func export() {
        Task {
            guard let (data, count) = try? await node.ask({ try $0.export() }) else {
                message = Text("The file could not be made.")
                return
            }
            if count == 0 { message = Text("There is nothing to export yet."); return }
            bundle = BundleFile(data: data)
            exports = true
        }
    }

    private func read(_ url: URL) {
        Task {
            switch await node.importFile(url) {
            case .read(let result, let whole):
                var lines = [String(localized: "New: \(result.stored). Already here: \(result.known). Left out: \(result.refused).")]
                if !whole { lines.append(String(localized: "The import stopped before the end. To go on, import the same file again.")) }
                else if result.refused > 0 { lines.append(String(localized: "What was left out had expired or found no space. To go on with it, import the same file again.")) }
                if result.damaged { lines.append(String(localized: "The end of the file is damaged.")) }
                message = Text(verbatim: lines.joined(separator: "\n"))
            case .unreadable: message = Text("This file could not be read.")
            case .busy: message = Text("Another file is being read. Try again when it has finished.")
            case .erased: break
            }
        }
    }
}

/// A picture and a few words at the end of a row. A `Label` there makes the row as high as if every letter had its line.
private struct Sign: View {
    private let words: LocalizedStringKey
    private let image: String

    init(_ words: LocalizedStringKey, systemImage: String) { self.words = words; image = systemImage }

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 6) {
            Image(systemName: image).foregroundStyle(.tint).accessibilityHidden(true)
            Text(words).rainFont(.state).multilineTextAlignment(.trailing).foregroundStyle(Color("RainState"))
        }
    }
}

extension LinkState {
    @ViewBuilder var label: some View {
        switch self {
        case .off: Sign("Off", systemImage: "circle")
        case .starting: Sign("Starting", systemImage: "circle.dotted")
        case .on: Sign("Available", systemImage: "checkmark.circle")
        case .lookingOnly: Sign("Finds others, but cannot be found", systemImage: "circle.lefthalf.filled")
        case .poweredOff: Sign("Bluetooth is switched off", systemImage: "xmark.circle")
        case .denied: Sign("Not allowed in the settings of the system", systemImage: "hand.raised")
        case .unsupported: Sign("Not available on this device", systemImage: "xmark.circle")
        case .failed: Sign("Not working now, trying again", systemImage: "exclamationmark.triangle")
        }
    }
}

/// Asks first, wherever it is shown.
struct EraseButton: View {
    @EnvironmentObject private var node: Participation
    @EnvironmentObject private var router: Router
    @State private var asks = false
    @State private var failed = false

    var body: some View {
        Button("Erase everything…", role: .destructive) { asks = true }
            .tint(Color("RainAlertInk")).rainFont(.label)
            .accessibilityIdentifier("erase")
            .confirmationDialog("Erase everything?", isPresented: $asks, titleVisibility: .visible) {
                Button("Erase everything", role: .destructive) {
                    Task {
                        router.forgetEverything()
                        failed = !(await node.eraseEverything())
                    }
                }
                Button("Keep", role: .cancel) {}
            } message: { Text("Messages, contacts, carried messages and keys are deleted from this device. This cannot be undone.") }
            .alert("Not everything could be erased. DropNet will try again at the next start.", isPresented: $failed) {
                Button("OK") {}
            }
    }
}

#if os(macOS)
/// The system owns this preference. Opening the app at login never changes participation.
private struct LoginSetting: View {
    @Environment(\.scenePhase) private var phase
    @State private var status: SMAppService.Status = .notRegistered
    @State private var failed = false

    var body: some View {
        Section {
            Toggle("Open DropNet at login", isOn: Binding(get: {
                status == .enabled || status == .requiresApproval
            }, set: change))
            .rainFont(.label).tint(Color("RainSwitchOn"))
            .accessibilityIdentifier("login")
            if status == .requiresApproval {
                Button("Approve in System Settings") { SMAppService.openSystemSettingsLoginItems() }
            }
            if failed { Text("Could not change the login setting.").rainFont(.detail) }
            else if status == .notFound { Text("Not available on this device").rainFont(.detail) }
        }
        .rainRow()
        .onAppear { refresh() }
        .onChange(of: phase) { _, phase in if phase == .active { refresh() } }
    }

    private func refresh() {
        #if DEBUG
        if Participation.isInvented { return }
        #endif
        status = SMAppService.mainApp.status
    }

    private func change(_ on: Bool) {
        #if DEBUG
        if Participation.isInvented { status = on ? .enabled : .notRegistered; return }
        #endif
        failed = false
        do {
            if on { try SMAppService.mainApp.register() }
            else { try SMAppService.mainApp.unregister() }
        } catch { failed = true }
        refresh()
    }
}
#endif

private struct ReportView: View {
    @EnvironmentObject private var node: Participation
    @State private var report = ""

    var body: some View {
        ScrollView {
            if report.isEmpty { ProgressView() }
            else {
                Text(verbatim: report).rainFont(.time).textSelection(.enabled).padding()
                    .accessibilityIdentifier("reportText")
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
        }
        .safeAreaInset(edge: .top) {
            Text("Review the versions, role, links, counts and times since startup before sharing.")
                .rainFont(.detail).padding().frame(maxWidth: .infinity, alignment: .leading)
                .background(Color("RainSheet"))
        }
        .rainPage()
        .navigationTitle("Test report")
        .toolbar { ShareLink(item: report).disabled(report.isEmpty).accessibilityIdentifier("shareReport") }
        .task { report = await node.report() }
    }
}

private struct LicencesView: View {
    @State private var licence = ""
    @State private var rethink = ""
    @State private var spline = ""

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                Text("DropNet is free software under the GNU General Public License, version 3 or later. It comes without any warranty.")
                Text("This app uses only its own code and the libraries of the system.")
                DisclosureGroup {
                    Text(verbatim: rethink).rainFont(.detail)
                } label: { Text(verbatim: "Rethink Sans · SIL OFL 1.1").rainFont(.label) }
                DisclosureGroup {
                    Text(verbatim: spline).rainFont(.detail)
                } label: { Text(verbatim: "Spline Sans Mono · SIL OFL 1.1").rainFont(.label) }
                Text(verbatim: licence).rainFont(.time)
            }
            .padding()
        }
        .rainPage()
        .navigationTitle("Licences")
        .task {
            licence = read("LICENSE", nil)
            rethink = read("OFL-RethinkSans", "txt")
            spline = read("OFL-SplineSansMono", "txt")
        }
    }

    private func read(_ name: String, _ ext: String?) -> String {
        guard let file = Bundle.main.url(forResource: name, withExtension: ext) else { return "" }
        return (try? String(contentsOf: file, encoding: .utf8)) ?? ""
    }
}
