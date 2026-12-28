// SPDX-License-Identifier: GPL-3.0-or-later
import DropNetCore
import Foundation

/// What an encounter did, for the test report. Only numbers.
public struct LinkCounts: Equatable {
    public var sent = 0, received = 0, receipts = 0, bytes = 0
    public init() {}
}

/// Runs one encounter over one link of any kind: pieces that arrive become frames for the session, frames of the
/// session become pieces to send, one at a time. The session is asked for a frame only when the one before has left
/// completely: this is how it sees that a slow link is alive. The link asks `next` when it can send and calls `sent`
/// when that piece has left. No clock, thread or radio inside.
public final class LinkDriver {
    private let session: Session
    private var framing: Framing
    private let stall: Int64
    /// What is left of the frame that is leaving.
    private var pieces: [Data] = []
    private var kind: UInt8 = 0
    private var sending = false
    /// When the piece that is waiting to leave was first given; it stays while the piece is given again.
    private var waiting: Int64?
    private var broken: String?
    /// The session is closed and had nothing more to send.
    private var empty: String?
    private var ended = false
    private let started: Int64
    public private(set) var counts = LinkCounts()
    /// The neighbour has said a valid HELLO: the session closes at once when the first frame is anything else.
    public private(set) var greeted = false

    /// `stall` is how long one piece may take to leave.
    public init(session: Session, framing: Framing, now: Int64, stall: Int64 = 20_000) {
        self.session = session; self.framing = framing; self.stall = stall
        started = now
    }

    public func start() { session.start() }

    public func received(_ piece: Data) {
        guard finished == nil else { return }
        counts.bytes += piece.count
        do {
            for frame in try framing.join(piece) where session.closed == nil {
                switch frame.first {
                case 6: counts.received += 1
                case 8: counts.receipts += (frame.count - 1) / 53
                default: break
                }
                session.received(frame)
                if session.closed == nil { greeted = true }
            }
        } catch { broken = "bad framing" }
    }

    public func tick(now: Int64) {
        guard finished == nil else { return }
        if let waiting, now - waiting >= stall { broken = "cannot send"; return }
        if session.closed == nil { session.tick() }
    }

    /// The next piece to send, or nil. `limit` is the largest piece that the link takes now.
    public func next(limit: Int, now: Int64) -> Data? {
        guard finished == nil, !sending, !ended else { return nil }
        // Only an encounter that ended well still sends what is left.
        if let reason = session.closed, reason != "done" { broken = reason; return nil }
        if pieces.isEmpty {
            guard let frame = session.poll() else { empty = session.closed; return nil }
            guard (1...maxFrame).contains(frame.count) else { broken = "bad frame"; return nil }
            kind = frame[frame.startIndex]
            pieces = framing.cut(frame, limit: limit)
        }
        // A transport can lose its usable value length, including while a frame is queued.
        guard let piece = pieces.first, !(framing is ValueFraming) || piece.count <= limit else {
            broken = "bad value length"
            return nil
        }
        sending = true
        waiting = waiting ?? now
        return pieces.removeFirst()
    }

    /// The piece given by `next` has left, or could not be handed over and must be given again.
    public func sent(_ piece: Data, ok: Bool = true) {
        guard sending else { return }
        sending = false
        guard ok else { pieces.insert(piece, at: 0); return }
        counts.bytes += piece.count
        waiting = nil
        if pieces.isEmpty, kind == 6 { counts.sent += 1 }
    }

    /// The link broke by itself.
    public func fail(_ reason: String) { if finished == nil { broken = reason } }

    /// Not nil when the link must be closed: at once after an error, otherwise when `next` has found nothing more to
    /// send in a session that is closed.
    public var finished: String? { broken ?? empty }

    /// Call once, when the link is gone.
    public func end() -> Outcome {
        precondition(!ended)
        ended = true
        return session.end()
    }

    /// Line of the test report about this link.
    public func summary(_ kind: String, now: Int64, reason: String) -> String {
        let seconds = String(format: "%.1f", Double(now - started) / 1000)
        return "\(kind) sent=\(counts.sent) received=\(counts.received) receipts=\(counts.receipts) "
            + "bytes=\(counts.bytes) \(seconds) s \(reason)"
    }
}
