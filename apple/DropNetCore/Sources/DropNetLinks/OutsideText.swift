// SPDX-License-Identifier: GPL-3.0-or-later
import DropNetCore
import Foundation

/// A contact code as it comes from a camera, the clipboard or a link, without the spaces, tabs and line ends around it.
/// Nil when it cannot be a code; the node makes the real checks.
public func contactCode(_ text: String) -> String? {
    guard text.utf8.count <= 1_000 else { return nil }
    let code = text.trimmingCharacters(in: CharacterSet(charactersIn: " \t\r\n"))
    return code.hasPrefix("dropnet:") && code.utf8.count > 8 && code.utf8.count <= 200 ? code : nil
}

/// The contact that would get a new code if `name` and `code` were added as they are: the user has to say first whether
/// it is the same person.
public func contactToReplace(name: String, code: String, in contacts: [Contact]) -> Contact? {
    guard let key = try? PublicIdentity(code: code), !contacts.contains(where: { $0.key == key || $0.pendingKey == key })
    else { return nil }
    return contacts.first { sameName($0.name, name) }
}

/// The beginning of a `.dropnet` file, never more than what the largest node writes, which holds 40,000 envelopes and
/// 100,000 receipts: the size comes from outside.
public func readBundle(_ file: URL, limit: Int = 8 + 40_000 * 1_015 + 100_000 * 55) throws -> Data {
    try readBundlePrefix(file, limit: limit).data
}

public func readBundlePrefix(_ file: URL, limit: Int = 8 + 40_000 * 1_015 + 100_000 * 55) throws
    -> (data: Data, truncated: Bool) {
    let handle = try FileHandle(forReadingFrom: file)
    defer { try? handle.close() }
    var data = Data()
    while data.count < limit, let part = try handle.read(upToCount: min(65_536, limit - data.count)), !part.isEmpty {
        data += part
    }
    let extra = data.count == limit ? try handle.read(upToCount: 1) : nil
    return (data, extra?.isEmpty == false)
}
