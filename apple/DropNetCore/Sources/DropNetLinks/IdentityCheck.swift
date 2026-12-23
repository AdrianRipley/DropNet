// SPDX-License-Identifier: GPL-3.0-or-later

/// What to do at the start with the keys of this installation. The app notes that it has made an identity in a file
/// that can always be read; the Keychain can refuse to answer until the device is unlocked for the first time.
public enum IdentityStep: Equatable {
    case use
    /// First start: nothing was ever made here.
    case create
    /// There was an identity and the Keychain says that it is gone. Only the user may replace it.
    case lost
    /// The Keychain does not answer now: change nothing and try again later. The node can carry envelopes of others.
    case unreadable
    /// Nothing was made here and the Keychain does not answer: it could hold the keys of an installation that was
    /// removed. No file may be made, or the next start would take those keys for its own.
    case wait
}

public enum KeychainAnswer: Equatable { case found, missing, refused }

/// `installed`: the note or the database of an identity is there. Both are removed with the app, the keys are not.
public func identityStep(_ answer: KeychainAnswer, installed: Bool, unlocked: Bool) -> IdentityStep {
    switch answer {
    // Keys of an installation that was removed: they belong to no contact and no message here.
    case .found: return installed ? .use : .create
    // Before the first unlock "missing" is not reliable.
    case .missing where unlocked: return installed ? .lost : .create
    case .missing, .refused: return installed ? .unreadable : .wait
    }
}
