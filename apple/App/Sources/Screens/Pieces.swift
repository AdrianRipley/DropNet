// SPDX-License-Identifier: GPL-3.0-or-later
import CoreImage
import CoreImage.CIFilterBuiltins
import SwiftUI
import UniformTypeIdentifiers
#if os(iOS)
import UIKit
#else
import AppKit
#endif

struct RainDetail: ShapeStyle {
    func resolve(in environment: EnvironmentValues) -> Color {
        environment.colorSchemeContrast == .increased ? Color("RainText") : Color("RainDetail")
    }
}

extension View {
    func rainPage() -> some View {
        rainFont(.body)
            .foregroundStyle(Color("RainText"), RainDetail())
            .background(Color("RainCanvas").ignoresSafeArea())
            #if os(macOS)
            .toolbarBackground(Color("RainCanvas"), for: .windowToolbar)
            #endif
    }

    func rainList() -> some View {
        #if os(macOS)
        // Without the ink of the page: the forms of the Mac would draw their dividers with it.
        rainFont(.body)
            .scrollContentBackground(.hidden)
            .background(Color("RainCanvas").ignoresSafeArea())
            .toolbarBackground(Color("RainCanvas"), for: .windowToolbar)
        #else
        scrollContentBackground(.hidden).rainPage()
        #endif
    }

    func rainRow() -> some View {
        self
            #if os(macOS)
            .foregroundStyle(Color("RainText"), RainDetail())
            #endif
            .listRowBackground(Color("RainSheet"))
            .listRowSeparatorTint(Color("RainDivider"))
    }

    /// A row that asks for attention. The forms of the Mac ignore the background of a row, so there it is part of it.
    func rainNotice() -> some View {
        self
            #if os(macOS)
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(12)
            .background(Color("RainNotice"), in: RoundedRectangle(cornerRadius: 16))
            #else
            .listRowBackground(Color("RainNotice"))
            #endif
            .foregroundStyle(Color("RainOnNotice")).tint(Color("RainOnNotice"))
    }

    func rainField() -> some View { modifier(RainField()) }
}

struct NoticeSection<Content: View>: View {
    @ViewBuilder let content: Content

    var body: some View {
        #if os(macOS)
        Section { VStack(alignment: .leading, spacing: 8) { content }.rainNotice() }
        #else
        Section { content }.rainNotice()
        #endif
    }
}

private struct RainField: ViewModifier {
    @Environment(\.colorSchemeContrast) private var contrast
    @FocusState private var focused: Bool

    func body(content: Content) -> some View {
        content
            .textFieldStyle(.plain)
            .labelsHidden() // the forms of the Mac would write the example twice
            .focused($focused)
            .rainFont(.body)
            .foregroundStyle(Color("RainText"))
            .padding(.horizontal, 16).padding(.vertical, 10)
            .frame(minHeight: 56)
            .background(focused ? Color("RainSecondary") : Color("RainCanvas"), in: RoundedRectangle(cornerRadius: 27))
            .overlay {
                RoundedRectangle(cornerRadius: 27)
                    .strokeBorder(focused ? Color("RainFocus") : Color("RainEdge"),
                                  lineWidth: focused || contrast == .increased ? 2 : 1)
                    .allowsHitTesting(false)
                if focused {
                    RoundedRectangle(cornerRadius: 33).strokeBorder(Color("RainFocus"), lineWidth: 3)
                        .padding(-6).allowsHitTesting(false)
                }
            }
    }
}

struct RainAction: ButtonStyle {
    /// For what can be done beside the main thing.
    var quiet = false
    @Environment(\.isEnabled) private var enabled
    @Environment(\.isFocused) private var focused

    func makeBody(configuration: Configuration) -> some View {
        let down = configuration.isPressed
        let ink = quiet ? Color("RainOnSecondary") : down ? Color("RainOnPrimaryDown") : Color("RainOnPrimary")
        let fill = quiet ? Color("RainSecondary").opacity(down ? 0.7 : 1) : down ? Color("RainPrimaryDown") : Color("RainPrimary")
        return configuration.label
            .rainFont(.label)
            .multilineTextAlignment(.center)
            .fixedSize(horizontal: false, vertical: true)
            .padding(.horizontal, 16).padding(.vertical, 10)
            .frame(minHeight: 56)
            .foregroundStyle(enabled ? ink : Color("RainOnInactive"))
            .background(enabled ? fill : Color("RainInactive"), in: RoundedRectangle(cornerRadius: 28))
            .contentShape(RoundedRectangle(cornerRadius: 28))
            .overlay {
                if focused {
                    RoundedRectangle(cornerRadius: 34).strokeBorder(Color("RainFocus"), lineWidth: 3)
                        .padding(-6).allowsHitTesting(false)
                }
            }
    }
}

struct Avatar: View {
    let name: String
    var small = false

    var body: some View {
        Text(verbatim: String(name.prefix(1)).localizedUppercase)
            .rainFont(small ? .preview : .initial)
            .lineLimit(1).minimumScaleFactor(0.3)
            .frame(width: small ? 22 : 36, height: small ? 22 : 36)
            .foregroundStyle(Color("RainOnAvatar"))
            .frame(width: small ? 28 : 44, height: small ? 28 : 44)
            .background(Color("RainAvatar"), in: Circle())
            .accessibilityHidden(true)
    }
}

struct RainSign: View {
    let image: String
    @ScaledMetric(relativeTo: .footnote) private var size: CGFloat = 18

    var body: some View {
        Image(decorative: image).resizable().frame(width: size, height: size)
            .accessibilityHidden(true)
    }
}

@MainActor
enum Clipboard {
    static func copy(_ text: String) {
        #if os(iOS)
        UIPasteboard.general.string = text
        #else
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(text, forType: .string)
        #endif
    }

    /// For the text of a message: it stays on this device and leaves the clipboard after a minute.
    static func copyPrivate(_ text: String) {
        #if os(iOS)
        UIPasteboard.general.setItems([[UTType.utf8PlainText.identifier: text]],
                                      options: [.localOnly: true, .expirationDate: Date().addingTimeInterval(60)])
        copied = UIPasteboard.general.changeCount
        #else
        let board = NSPasteboard.general
        _ = board.prepareForNewContents(with: [.currentHostOnly])
        board.setString(text, forType: .string)
        let mine = board.changeCount
        copied = mine
        DispatchQueue.main.asyncAfter(deadline: .now() + 60) {
            MainActor.assumeIsolated { if copied == mine { forgetPrivate() } }
        }
        #endif
    }

    /// The state of the clipboard after the last private text.
    private static var copied: Int?

    /// Only if nothing else has been copied meanwhile.
    static func forgetPrivate() {
        #if os(iOS)
        if let copied, UIPasteboard.general.changeCount == copied { UIPasteboard.general.items = [] }
        #else
        if let copied, NSPasteboard.general.changeCount == copied { NSPasteboard.general.clearContents() }
        #endif
        copied = nil
    }

    /// On iOS the system asks the user first.
    static var text: String? {
        #if os(iOS)
        return UIPasteboard.general.string
        #else
        return NSPasteboard.general.string(forType: .string)
        #endif
    }
}

/// Always dark on white, also in dark mode, or some cameras do not read it.
struct QRCode: View {
    let text: String

    var body: some View {
        if let image = Self.draw(text) {
            Image(image, scale: 1, label: Text("QR code of my contact code"))
                .interpolation(.none)
                .resizable()
                .scaledToFit()
                .padding(16)
                .background(Color.white, in: RoundedRectangle(cornerRadius: 12))
        }
    }

    private static func draw(_ text: String) -> CGImage? {
        let filter = CIFilter.qrCodeGenerator()
        filter.message = Data(text.utf8)
        filter.correctionLevel = "M"
        guard let image = filter.outputImage?.transformed(by: CGAffineTransform(scaleX: 8, y: 8)) else { return nil }
        return CIContext().createCGImage(image, from: image.extent)
    }
}

extension UTType {
    /// Declared in Info.plist.
    static let dropnet = UTType(exportedAs: "org.dropnet.bundle")
}

/// A `.dropnet` file to save.
struct BundleFile: FileDocument {
    static let readableContentTypes: [UTType] = [.dropnet]
    let data: Data

    init(data: Data) { self.data = data }
    init(configuration: ReadConfiguration) throws { data = configuration.file.regularFileContents ?? Data() }
    func fileWrapper(configuration: WriteConfiguration) throws -> FileWrapper { FileWrapper(regularFileWithContents: data) }
}
