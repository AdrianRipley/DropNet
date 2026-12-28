// SPDX-License-Identifier: GPL-3.0-or-later
import DropNetCore
import DropNetLinks
import SwiftUI
import UniformTypeIdentifiers
#if os(iOS)
import UIKit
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
            Section {
                Toggle("Take part in the network", isOn: Binding { node.participating } set: { node.participate($0) })
                    .accessibilityIdentifier("participate")
                if node.participating {
                    LabeledContent("Bluetooth") { node.bluetooth.label }
                    LabeledContent("Local network") { networkLabel }
                    #if os(iOS)
                    if node.bluetooth == .denied || node.network == .denied {
                        Button("Open Settings") { if let url = URL(string: UIApplication.openSettingsURLString) { openURL(url) } }
                    }
                    #endif
                }
            } footer: { footer }
            if let numbers {
                Section("Now") {
                    LabeledContent("Encounters in the last hour") { Text(numbers.encounters, format: .number) }
                    LabeledContent("Last encounter") {
                        if let last = numbers.lastEncounter {
                            Text(Date(timeIntervalSince1970: Double(last) / 1000).shortStamp)
                        } else { Text("None yet") }
                    }
                    LabeledContent("Carried for others") { Text(numbers.carried, format: .number) }
                    LabeledContent("Your messages travelling") { Text(numbers.travelling, format: .number) }
                    LabeledContent("Space used") { Text(numbers.bytes, format: .byteCount(style: .file)) }
                }
            }
            #if LIVE_ACTIVITY && os(iOS)
            Section {
                Toggle("Stay active in the background", isOn: Binding { node.keepsActive } set: { node.keepsActive = $0 })
            } footer: { Text("Shows a Live Activity. From iOS 26 it lets DropNet use Bluetooth in the background as on screen. It uses more battery.") }
            #endif
            Section {
                Toggle("Delivery confirmations", isOn: receiptsBinding)
            } footer: { Text("Your contacts learn that their message has reached your device, not whether you have read it. Without confirmations, copies travel until they expire.") }
            Section {
                Button("Import a file") { imports = true }.disabled(node.importing)
                Button("Export a file", action: export)
                if node.importing { ProgressView("Reading the file") }
            } header: { Text("File") } footer: {
                Text("A .dropnet file holds the locked messages carried by this device. Move it to another device with a USB stick or in any other way.")
            }
            Section {
                NavigationLink("Test report") { ReportView() }.accessibilityIdentifier("report")
                NavigationLink("Licences") { LicencesView() }.accessibilityIdentifier("licences")
                LabeledContent("Version") { Text(verbatim: Participation.version) }
            }
            Section { EraseButton() }
        }
        .formStyle(.grouped)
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

    // MARK: Texts

    @ViewBuilder private var warnings: some View {
        switch node.identityProblem {
        case .lost:
            Section {
                Label("The keys of this device are gone", systemImage: "lock.slash").font(.headline)
                Text("You can still carry other people's messages. To write and receive, new keys are needed.")
                Button("Make new keys…") { replaces = true }
            }
        case .unreadable:
            Section {
                Label("The keys of this device cannot be read now", systemImage: "lock.slash").font(.headline)
                Text("Nothing has been replaced. Unlock the device or start it again, then open DropNet.")
            }
        case nil: EmptyView()
        }
        if numbers?.clockSuspect == true {
            Section {
                Label("Some devices nearby have a different time. If the time of this device is right, change nothing.",
                      systemImage: "clock.badge.exclamationmark")
            }
        }
        if let held = numbers?.heldBack, held > 0 {
            Section {
                Label("Messages held back: \(held)", systemImage: "tray.full")
                Text("They are for you, but their sender is not one of your verified contacts.").font(.footnote)
            }
        }
    }

    @ViewBuilder private var networkLabel: some View {
        #if os(iOS)
        if node.network == .off { Sign("Only while the app is open", systemImage: "moon") } else { node.network.label }
        #else
        node.network.label
        #endif
    }

    private var footer: Text {
        #if os(iOS)
        return Text("When DropNet is not on the screen, an iPhone or iPad takes part less: iOS slows Bluetooth down, stops the local network, and only Apple devices that are looking for it can find it. If you close the app by swiping it away, it stops until you open it again. For a good exchange, keep DropNet open near other people.")
        #else
        return Text("This Mac takes part while DropNet is running, also with the window closed, but not while the Mac sleeps.")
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
            Text(words).multilineTextAlignment(.trailing)
        }
    }
}

extension LinkState {
    @ViewBuilder var label: some View {
        switch self {
        case .off: Sign("Off", systemImage: "circle")
        case .starting: Sign("Starting", systemImage: "circle.dotted")
        case .on: Sign("Working", systemImage: "checkmark.circle")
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

private struct ReportView: View {
    @EnvironmentObject private var node: Participation
    @State private var report = ""

    var body: some View {
        ScrollView {
            Text(verbatim: report).font(.caption.monospaced()).textSelection(.enabled).padding()
                .frame(maxWidth: .infinity, alignment: .leading)
        }
        .safeAreaInset(edge: .top) {
            Text("Model, versions, counters and recent events. No names, texts, keys, addresses or places. Nothing is sent unless you share it.")
                .font(.footnote).padding().frame(maxWidth: .infinity, alignment: .leading).background(.bar)
        }
        .navigationTitle("Test report")
        .toolbar { ShareLink(item: report).disabled(report.isEmpty) }
        .task { report = await node.report() }
    }
}

private struct LicencesView: View {
    @State private var text = ""

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                Text("DropNet is free software under the GNU General Public License, version 3 or later. It comes without any warranty.")
                Text("This app uses only its own code and the libraries of the system.")
                Text(verbatim: text).font(.caption.monospaced())
            }
            .padding()
        }
        .navigationTitle("Licences")
        .task {
            if let file = Bundle.main.url(forResource: "LICENSE", withExtension: nil) {
                text = (try? String(contentsOf: file, encoding: .utf8)) ?? ""
            }
        }
    }
}
