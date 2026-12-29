// SPDX-License-Identifier: GPL-3.0-or-later
import SwiftUI
#if os(iOS)
import UIKit

/// The system can start the app without a window, to give it back its Bluetooth links: the node must start then too.
final class AppDelegate: NSObject, UIApplicationDelegate {
    private let cover = Cover()

    func application(_ application: UIApplication,
                     didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]? = nil) -> Bool {
        cover.watch()
        titles()
        _ = Participation.shared
        return true
    }

    /// The system draws the titles of the pages and takes their look from here.
    private func titles() {
        let bar = UINavigationBar.appearance(), ink = UIColor(named: "RainText") ?? .label
        var large: [NSAttributedString.Key: Any] = [.foregroundColor: ink], small = large
        if let font = RainType.page.own(at: RainType.page.size) {
            large[.font] = UIFontMetrics(forTextStyle: .largeTitle).scaledFont(for: font as UIFont)
        }
        if let font = RainType.name.own(at: RainType.name.size) { small[.font] = font as UIFont }
        bar.largeTitleTextAttributes = large
        bar.titleTextAttributes = small
    }
}
#else
import AppKit

/// The node also works while no window is open.
final class AppDelegate: NSObject, NSApplicationDelegate {
    func applicationDidFinishLaunching(_ notification: Notification) { _ = Participation.shared }
    func applicationWillTerminate(_ notification: Notification) { Clipboard.forgetPrivate() }
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }
}
#endif

@main
struct DropNetApp: App {
    #if os(iOS)
    @UIApplicationDelegateAdaptor(AppDelegate.self) private var delegate
    #else
    @NSApplicationDelegateAdaptor(AppDelegate.self) private var delegate
    #endif
    @StateObject private var router = Router()
    @Environment(\.scenePhase) private var scene

    var body: some Scene {
        WindowGroup {
            RootView()
                .environmentObject(Participation.shared)
                .environmentObject(router)
                .onOpenURL { router.open($0) }
                .handlesExternalEvents(preferring: ["*"], allowing: ["*"])
                #if DEBUG
                .preferredColorScheme(Participation.isDark ? .dark : nil)
                #endif
                #if os(macOS)
                .frame(minWidth: 640, minHeight: 440)
                #endif
        }
        .onChange(of: scene, initial: true) { _, phase in
            // On iOS "inactive" also comes for a moment while a system question is shown.
            if phase != .inactive { Participation.shared.foreground(phase == .active) }
        }
        #if os(macOS)
        .defaultSize(width: 900, height: 640)
        .commands { CommandGroup(replacing: .newItem) {} }
        #endif
    }
}
