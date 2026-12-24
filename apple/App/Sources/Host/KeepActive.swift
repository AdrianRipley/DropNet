// SPDX-License-Identifier: GPL-3.0-or-later
#if LIVE_ACTIVITY && os(iOS)
import ActivityKit

/// From iOS 26 an app that has started a Live Activity keeps, in the background, the Bluetooth of an app on screen.
/// The activity shows only that DropNet takes part. Not verified on real devices.
@MainActor
enum KeepActive {
    static func start() {
        guard ActivityAuthorizationInfo().areActivitiesEnabled,
              !Activity<ParticipationAttributes>.activities.contains(where: { $0.activityState == .active }) else { return }
        _ = try? Activity.request(attributes: ParticipationAttributes(),
                                  content: ActivityContent(state: ParticipationAttributes.ContentState(), staleDate: nil),
                                  pushType: nil)
    }

    static func stop() {
        for activity in Activity<ParticipationAttributes>.activities {
            Task { await activity.end(nil, dismissalPolicy: .immediate) }
        }
    }
}
#endif
