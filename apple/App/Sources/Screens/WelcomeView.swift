// SPDX-License-Identifier: GPL-3.0-or-later
import SwiftUI

/// First start: what DropNet does, what it does not do, which permissions it needs.
struct WelcomeView: View {
    @EnvironmentObject private var node: Participation

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 24) {
                Image("RainSignature").resizable().scaledToFit().frame(maxWidth: 218)
                    .foregroundStyle(Color("RainLink"))
                    .accessibilityLabel("DropNet").accessibilityAddTraits(.isHeader)
                RainArt(scene: .welcome)
                point("point.3.connected.trianglepath.dotted",
                      "Messages pass from one nearby device to the next, without Internet, until they meet the person they are for. They may arrive late or not at all.")
                point("exclamationmark.shield",
                      "This is a test version that no outside expert has reviewed. Do not use it for emergencies or for secrets.")
                point("hand.raised",
                      "If you take part, nearby devices can find yours. It carries encrypted messages for others using Bluetooth, the local network and battery. The camera only scans codes.")
                VStack(spacing: 12) {
                    Button { node.finishWelcome(participate: true) } label: {
                        Text("Start taking part").frame(maxWidth: .infinity)
                    }
                    .buttonStyle(RainAction())
                    .accessibilityIdentifier("start")
                    Button("Not now") { node.finishWelcome(participate: false) }
                        .rainFont(.label).foregroundStyle(Color("RainLink")).frame(minHeight: 48)
                        .accessibilityIdentifier("notNow")
                }
                .controlSize(.large)
            }
            .padding(24)
            .frame(maxWidth: 560)
            .frame(maxWidth: .infinity)
        }
        .rainPage()
    }

    private func point(_ image: String, _ text: LocalizedStringKey) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 16) {
            Image(systemName: image).font(.title2).foregroundStyle(.tint).frame(width: 36).accessibilityHidden(true)
            Text(text).rainFont(.body).fixedSize(horizontal: false, vertical: true)
        }
    }
}
