// SPDX-License-Identifier: GPL-3.0-or-later
import ActivityKit
import SwiftUI
import WidgetKit

@main
struct ParticipationWidgets: WidgetBundle {
    var body: some Widget { ParticipationWidget() }
}

struct ParticipationWidget: Widget {
    var body: some WidgetConfiguration {
        ActivityConfiguration(for: ParticipationAttributes.self) { _ in
            Label("DropNet is taking part", systemImage: "point.3.connected.trianglepath.dotted")
                .font(.headline)
                .foregroundStyle(Color("RainText"))
                .padding()
                .activityBackgroundTint(Color("RainCanvas"))
        } dynamicIsland: { _ in
            DynamicIsland {
                DynamicIslandExpandedRegion(.center) {
                    Text("DropNet is taking part").foregroundStyle(Color("RainPrimary"))
                }
            } compactLeading: {
                Image(systemName: "point.3.connected.trianglepath.dotted")
                    .foregroundStyle(Color("RainPrimary")).accessibilityLabel("DropNet is taking part")
            } compactTrailing: {
                EmptyView()
            } minimal: {
                Image(systemName: "point.3.connected.trianglepath.dotted")
                    .foregroundStyle(Color("RainPrimary")).accessibilityLabel("DropNet is taking part")
            }
        }
    }
}
