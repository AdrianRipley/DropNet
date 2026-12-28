// SPDX-License-Identifier: GPL-3.0-or-later
import DropNetCore
import DropNetLinks
import Foundation
import UserNotifications

/// "There is a new message", without its text or sender: a notification can be read on a locked screen.
@MainActor
final class Notices {
    private static let id = "arrived"

    private var alerts = ReplyAlerts()

    func afterSending(_ result: SendResult?) {
        #if DEBUG
        if Participation.isInvented { return }
        #endif
        guard alerts.shouldAsk(after: result) else { return }
        UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound]) { _, _ in }
    }

    /// One notification for any number of messages.
    func arrived() {
        let content = UNMutableNotificationContent()
        content.title = "DropNet"
        content.body = String(localized: "There is a new message.")
        content.sound = .default
        UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: Self.id, content: content, trigger: nil))
    }

    func clear() {
        UNUserNotificationCenter.current().removeDeliveredNotifications(withIdentifiers: [Self.id])
    }
}
