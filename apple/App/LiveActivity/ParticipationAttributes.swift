// SPDX-License-Identifier: GPL-3.0-or-later
#if os(iOS)
import ActivityKit
import Foundation

/// Shared by the app and its extension. Nothing about messages or contacts.
struct ParticipationAttributes: ActivityAttributes {
    struct ContentState: Codable, Hashable { let confirmed: Date? }
}
#endif
