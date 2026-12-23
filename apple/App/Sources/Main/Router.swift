// SPDX-License-Identifier: GPL-3.0-or-later
import Combine
import DropNetLinks
import Foundation

/// What is shown, shared by the layouts for small and large windows.
@MainActor
final class Router: ObservableObject {
    enum Place: Hashable { case chats, contacts, network }

    @Published var place = Place.chats
    @Published var chat: Int64?
    @Published var adding: AddContactView.Start?
    @Published var file: URL?
    @Published var badLink = false
    /// Texts not sent yet, only in memory.
    var drafts: [Int64: String] = [:]

    func open(_ url: URL) {
        if url.isFileURL {
            place = .network
            chat = nil
            file = url
        } else if let code = contactCode(url.absoluteString.removingPercentEncoding ?? "") {
            adding = .code(code)
        } else { badLink = true }
    }

    func show(chat contact: Int64) {
        place = .chats
        chat = contact
    }

    func forgetEverything() {
        drafts = [:]
        adding = nil
        file = nil
        chat = nil
        place = .chats
    }
}
