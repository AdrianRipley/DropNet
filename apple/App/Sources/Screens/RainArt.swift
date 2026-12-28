// SPDX-License-Identifier: GPL-3.0-or-later
import Foundation
import SwiftUI

/// The design uses a triangular grid in a 1080-unit drawing.
struct RainArt: View {
    enum Scene { case welcome, chats, contacts, conversation }

    let scene: Scene
    @Environment(\.colorScheme) private var scheme

    private typealias Ring = (x: CGFloat, y: CGFloat, radius: CGFloat, span: CGFloat, strength: CGFloat)

    private var drawing: (height: CGFloat, rings: [Ring]) {
        switch scene {
        case .welcome: return (444, [(1022, 510, 338, 37, 0.74), (258, 204, 127, 53, 1), (631, 98, 36, 35, 1)])
        case .chats: return (324, [(-70, 405, 314, 45, 0.8), (720, 184, 121, 55, 1), (330, 79, 6, 40, 1)])
        case .contacts: return (438, [(957, -100, 345, 46, 0.7), (330, 300, 155, 60, 1), (730, 435, 30, 51, 1)])
        case .conversation: return (576, [(1024, 546, 320, 50, 0.78), (568, 207, 146, 52, 1), (149, 290, 8, 42, 1)])
        }
    }

    var body: some View {
        let (height, rings) = drawing
        let firstApricot = scheme == .dark ? 0 : (scene == .welcome || scene == .contacts ? 2 : 1)
        Canvas { context, size in
            let pitch: CGFloat = 9.35
            let rise = pitch * CGFloat(3).squareRoot() / 2
            let columns = Int((1080 / pitch).rounded()), rows = Int((height / rise).rounded())
            let x0 = (1080 - (CGFloat(columns) - 0.5) * pitch) / 2
            let y0 = (height - CGFloat(rows - 1) * rise) / 2
            var field = Path(), apricot = Path()
            for row in 0..<rows {
                let y = y0 + CGFloat(row) * rise
                let fade = min(1, min(y, height - y) / (pitch * 3.5))
                for column in 0..<columns {
                    let x = x0 + (CGFloat(column) + CGFloat(row % 2) / 2) * pitch
                    var power: CGFloat = 0
                    var warm = false
                    for (index, ring) in rings.enumerated() {
                        let distance = abs(hypot(x - ring.x, y - ring.y) - ring.radius)
                        guard distance < ring.span else { continue }
                        let wave = cos(CGFloat.pi / 2 * distance / ring.span)
                        let strength = wave * wave * ring.strength
                        if strength > power {
                            power = strength
                            warm = power > 0.052 && index >= firstApricot
                        }
                    }
                    let diameter = pitch * (0.19 + power * 0.755) * fade
                    guard diameter > 0.5 else { continue }
                    let dot = CGRect(x: x - diameter / 2, y: y - diameter / 2, width: diameter, height: diameter)
                    if warm { apricot.addEllipse(in: dot) } else { field.addEllipse(in: dot) }
                }
            }
            context.scaleBy(x: size.width / 1080, y: size.height / height)
            context.fill(field, with: .color(Color("RainLink")))
            context.fill(apricot, with: .color(Color("RainPrimary")))
        }
        .aspectRatio(1080 / height, contentMode: .fit)
        .frame(maxWidth: 560)
        .accessibilityHidden(true)
    }
}
