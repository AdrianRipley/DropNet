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
