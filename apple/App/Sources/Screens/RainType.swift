// SPDX-License-Identifier: GPL-3.0-or-later
import CoreText
import Foundation
import SwiftUI

struct RainType {
    let size: CGFloat
    let weight: CGFloat
    let relativeTo: Font.TextStyle
    let mono: Bool

    private init(_ size: CGFloat, _ weight: CGFloat, _ relativeTo: Font.TextStyle, mono: Bool = false) {
        self.size = size
        self.weight = weight
        self.relativeTo = relativeTo
        self.mono = mono
    }

    static let body = RainType(17, 480, .body)
    static let preview = RainType(16, 480, .callout)
    static let detail = RainType(15, 480, .subheadline)
    static let page = RainType(30, 590, .largeTitle)
    static let title = RainType(24, 590, .title2)
    static let name = RainType(19, 645, .headline)
    static let initial = RainType(20, 645, .title3)
    static let label = RainType(17, 645, .headline)
    static let state = RainType(14, 540, .footnote, mono: true)
    static let time = RainType(13, 540, .caption, mono: true)
    static let number = RainType(22, 540, .title3, mono: true)

    func font(at size: CGFloat) -> Font {
        if let own = own(at: size) { return Font(own) }
        return .system(size: size, weight: weight >= 590 ? .semibold : .regular, design: mono ? .monospaced : .default)
    }

    /// Nothing when the typeface is not there.
    func own(at size: CGFloat) -> CTFont? {
        let name = mono ? "SplineSansMono-Regular" : "RethinkSans-Regular"
        let base = CTFontCreateWithName(name as CFString, size, nil)
        guard (CTFontCopyFamilyName(base) as String) == (mono ? "Spline Sans Mono" : "Rethink Sans") else { return nil }
        // Keep the system's cascade for scripts outside the two fonts.
        let axis = NSNumber(value: 0x77676874) // wght
        let descriptor = CTFontDescriptorCreateCopyWithVariation(CTFontCopyFontDescriptor(base), axis as CFNumber, weight)
        return CTFontCreateWithFontDescriptor(descriptor, size, nil)
    }
}

private struct RainFont: ViewModifier {
    let style: RainType
    @ScaledMetric private var size: CGFloat

    init(_ style: RainType) {
        self.style = style
        _size = ScaledMetric(wrappedValue: style.size, relativeTo: style.relativeTo)
    }

    func body(content: Content) -> some View {
        content.font(style.font(at: size))
    }
}

extension View {
    func rainFont(_ style: RainType) -> some View { modifier(RainFont(style)) }
}
