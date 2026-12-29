// SPDX-License-Identifier: GPL-3.0-or-later
#if LIVE_ACTIVITY && os(iOS)
import ActivityKit
import DropNetLinks
import Foundation

@MainActor
enum KeepActive {
    private typealias Indicator = Activity<ParticipationAttributes>

    private static func content(_ links: LinkStatus) -> ActivityContent<ParticipationAttributes.ContentState> {
        let check = links.bluetoothCheck(at: Date())
        return ActivityContent(state: ParticipationAttributes.ContentState(confirmed: check.confirmed),
                               staleDate: check.stale)
    }

    static func start(_ links: LinkStatus) -> Bool {
        guard ActivityAuthorizationInfo().areActivitiesEnabled else { return false }
        if update(links) { return true }
        do {
            _ = try Indicator.request(attributes: ParticipationAttributes(), content: content(links), pushType: nil)
            return true
        } catch { return false }
    }

    @discardableResult
    static func update(_ links: LinkStatus) -> Bool {
        guard let activity = Indicator.activities.first(where: { $0.activityState == .active || $0.activityState == .stale })
        else { return false }
        let snapshot = content(links)
        Task { await activity.update(snapshot) }
        return true
    }

    static func stop() {
        for activity in Indicator.activities {
            Task { await activity.end(nil, dismissalPolicy: .immediate) }
        }
    }
}
#endif
