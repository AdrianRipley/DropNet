// SPDX-License-Identifier: GPL-3.0-or-later
import ActivityKit
import SwiftUI
import WidgetKit

@main
struct ParticipationWidgets: WidgetBundle {
    var body: some Widget { ParticipationWidget() }
}

struct ParticipationWidget: Widget {
    private func status(_ context: ActivityViewContext<ParticipationAttributes>) -> Text {
        guard !context.isStale, let time = context.state.confirmed else { return Text("Open DropNet to check") }
        return Text("Bluetooth available at \(time.formatted(date: .omitted, time: .shortened))")
    }

    var body: some WidgetConfiguration {
        ActivityConfiguration(for: ParticipationAttributes.self) { context in
            Label { status(context) } icon: { Image(systemName: "point.3.connected.trianglepath.dotted") }
                .font(.headline)
                .foregroundStyle(Color("RainText"))
                .padding()
                .activityBackgroundTint(Color("RainCanvas"))
        } dynamicIsland: { context in
            DynamicIsland {
                DynamicIslandExpandedRegion(.center) {
                    status(context).foregroundStyle(Color("RainPrimary"))
                }
            } compactLeading: {
                Image(systemName: "point.3.connected.trianglepath.dotted")
                    .foregroundStyle(Color("RainPrimary")).accessibilityLabel(status(context))
            } compactTrailing: {
                EmptyView()
            } minimal: {
                Image(systemName: "point.3.connected.trianglepath.dotted")
                    .foregroundStyle(Color("RainPrimary")).accessibilityLabel(status(context))
            }
        }
    }
}
