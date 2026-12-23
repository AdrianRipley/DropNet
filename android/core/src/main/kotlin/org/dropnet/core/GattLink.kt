// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.core

/**
 * GATT wire-version negotiation (2026-12-08). Pure Kotlin so the decisions are JVM-tested;
 * the Android layer only performs the GATT operations these classes ask for.
 *
 * v2-capable servers expose an extra CAPS characteristic. A v2-capable client reads it
 * (value [CAPS_TAG, version bitmap]) and writes back its selection [SELECT_TAG, version]
 * before subscribing to notifications. A v1 server (released v0.4.0-demo) has no CAPS
 * characteristic, and a v1 client never writes it, so both directions default to v1
 * frames, 20-byte fragments and the 13..20-byte server write check.
 * Not verified on physical phones.
 */
object GattCaps {
    const val CAPS_TAG = 0xCA
    const val SELECT_TAG = 0xCB
    const val V1_VALUE_BYTES = 20

    fun encodeCaps(versions: Set<Int> = WireVersion.SUPPORTED): ByteArray {
        require(versions.isNotEmpty() && versions.all { it in 1..8 }) { "Invalid version set" }
        return byteArrayOf(CAPS_TAG.toByte(), versions.fold(0) { bits, v -> bits or (1 shl (v - 1)) }.toByte())
    }

    /** Unknown higher bits are ignored (future versions), not an error. */
    fun decodeCaps(value: ByteArray): Set<Int> {
        require(value.size == 2 && (value[0].toInt() and 255) == CAPS_TAG) { "Invalid CAPS value" }
        val bits = value[1].toInt() and 255
        return (1..8).filter { bits and (1 shl (it - 1)) != 0 }.toSet()
    }

    fun encodeSelect(version: Int): ByteArray {
        require(version in WireVersion.KNOWN) { "Unsupported wire version" }
        return byteArrayOf(SELECT_TAG.toByte(), version.toByte())
    }

    /** Server side: returns the selected version only if it is one we support. */
    fun decodeSelect(value: ByteArray, local: Set<Int> = WireVersion.SUPPORTED): Int {
        require(value.size == 2 && (value[0].toInt() and 255) == SELECT_TAG) { "Invalid SELECT value" }
        val version = value[1].toInt() and 255
        require(version in local && version in WireVersion.KNOWN) { "Unsupported selected version" }
        return version
    }
}

/**
 * Per-link wire parameters. Fragment size follows the ATT MTU only on v2 links;
 * v1 links keep 20-byte v1 fragments whatever the MTU, because v1 servers reject larger writes.
 */
class LinkWire(private val local: Set<Int> = WireVersion.SUPPORTED) {
    companion object {
        /** Tokens in one frame: packet kind (1) + tag (1) + count (2) + salt (8) + 4 each <= 1024 bytes. */
        const val SUMMARY_TOKENS = (FragmentCodec.MAX_FRAME_BYTES - 12) / CompactCodecV2.TOKEN_BYTES
    }
    var version: Int = WireVersion.V1
        private set
    var mtu: Int = 23
        private set

    /** True once a version was selected or traffic started; v1 is the explicit unlocked default. */
    var locked = false
        private set

    /** May be called at most once per link, and only before [lock] (start of application frames). */
    fun selectVersion(selected: Int) {
        require(selected in local && selected in WireVersion.KNOWN) { "Unsupported wire version" }
        require(!locked) { "Version already negotiated or traffic started" }
        version = selected
        locked = true
    }

    /** Freeze the version (v1 if nothing was selected) when subscription completes. */
    fun lock() { locked = true }

    fun mtuChanged(newMtu: Int) {
        if (newMtu >= 23) mtu = minOf(newMtu, 517)
    }

    /** v2 framing (fragments, summaries, digest, DONE); also true on v3 links. */
    val isV2: Boolean get() = version >= WireVersion.V2
    /** Sealed DATA may be offered or accepted only on links that negotiated v3; never downgraded. */
    val isV3: Boolean get() = version == WireVersion.V3
    /** Fragment format: v1 or v2 (v3 reuses v2 fragments). */
    val fragmentVersion: Int get() = if (isV2) WireVersion.V2 else WireVersion.V1

    /** Outgoing ATT value size: 20 until a larger MTU is known, and always 20 for v1. */
    val valueBytes: Int get() = if (isV2) FragmentCodec.valueBytesForMtu(mtu) else GattCaps.V1_VALUE_BYTES

    /** Explicit server-side write-size bound: 13..20 for v1, 6..min(MTU-3, 512) for v2. */
    fun acceptsWrite(size: Int): Boolean =
        if (isV2) size in FragmentCodec.V2_HEADER_BYTES + 1..valueBytes
        else size in FragmentCodec.HEADER_BYTES + 1..GattCaps.V1_VALUE_BYTES

    fun fragment(frame: ByteArray, transferId: Int): List<ByteArray> =
        FragmentCodec.fragment(frame, if (isV2) transferId and 0xFFFF else transferId, valueBytes, fragmentVersion)

    fun encodeData(message: Message): ByteArray = DataWire.encode(message, if (isV2) WireVersion.V2 else WireVersion.V1)

    fun encodeSealed(frame: SealedFrame): ByteArray {
        require(isV3) { "Sealed DATA requires a v3 link" }
        return frame.encode()
    }

    /** Sealed frames are rejected on v1/v2 links. */
    fun decodeSealed(frame: ByteArray): SealedFrame {
        require(isV3) { "Sealed DATA on a non-v3 link" }
        return SealedFrame.decode(frame)
    }

    /** v1 links accept only v1 DATA; v2 links accept either (dispatch on the first byte). */
    fun decodeData(frame: ByteArray): Message = if (isV2) DataWire.decodeAny(frame) else DataCodec.decode(frame)

    fun planSummaries(ids: Collection<String>, salt: Long, quota: Int): List<ByteArray> =
        if (isV2) CompactCodecV2.planFrames(ids, salt, quota) else CompactCodec.planFrames(ids, salt, quota)

    /** Summary frames this link accepts: released v2 peers read two, v3 peers eight. */
    val maxSummaries: Int get() = if (isV3) 8 else 2

    /**
     * The whole inventory in as few frames as possible: without it a peer keeps offering copies this
     * node already has and an encounter ends before reaching the new ones. v1 keeps its fixed 128 bytes.
     */
    fun planSummaries(ids: Collection<String>, salt: Long): List<ByteArray> {
        if (!isV2) return CompactCodec.planFrames(ids, salt, 128)
        // With 20-byte values a full frame is about 70 fragments, so stay within the link's output queue.
        val frames = if (valueBytes < 100) 2 else maxSummaries
        return ids.map { CompactCodecV2.fingerprint32(it, salt) }.distinct().shuffled()
            .chunked(SUMMARY_TOKENS).take(frames).map { CompactCodecV2.encodeSummary(salt, it) }
    }

    /** Returns a membership test; v2 summaries are rejected on v1 links. */
    fun decodeSummary(frame: ByteArray): (String) -> Boolean =
        if (CompactCodecV2.isV2Summary(frame)) {
            require(isV2) { "v2 summary on v1 link" }
            val summary = CompactCodecV2.decodeSummary(frame)
            val tokens = summary.tokens.toHashSet();
            { id -> CompactCodecV2.fingerprint32(id, summary.salt) in tokens }
        } else CompactCodec.decodeSummary(frame)::contains

    /** True when the peer's digest equals our own inventory digest under the peer's salt. */
    fun digestMatches(peerFrame: ByteArray, localIds: Collection<String>): Boolean {
        require(isV2) { "Digest on v1 link" }
        val peer = CompactCodecV2.decodeDigest(peerFrame)
        val (count, digest) = CompactCodecV2.inventoryDigest(localIds, peer.salt)
        return count == peer.count && digest.contentEquals(peer.digest)
    }
}

/**
 * GATT client setup order: connect -> requestMtu(517) -> discover -> (read CAPS -> write SELECT)
 * -> subscribe. Each event returns the next operation; [Step.Fail] closes the link.
 */
class ClientSetup(private val local: Set<Int> = WireVersion.SUPPORTED) {
    sealed interface Step {
        object RequestMtu : Step
        object Discover : Step
        object ReadCaps : Step
        data class WriteSelect(val value: ByteArray) : Step
        object Subscribe : Step
        object None : Step
        data class Fail(val reason: String) : Step
    }
    enum class State { IDLE, MTU, DISCOVERING, READING, WRITING, SUBSCRIBING, DONE, FAILED }

    var state = State.IDLE
        private set
    val wire = LinkWire(local)
    private var selected = WireVersion.V1

    fun connected(): Step {
        if (state != State.IDLE) return Step.None
        state = State.MTU
        return Step.RequestMtu
    }

    /** Call with the MTU from onMtuChanged, or null when the request failed or timed out. */
    fun mtuDone(mtu: Int?): Step {
        if (state != State.MTU) return Step.None
        if (mtu != null) wire.mtuChanged(mtu)
        state = State.DISCOVERING
        return Step.Discover
    }

    fun discovered(ok: Boolean, hasCaps: Boolean): Step {
        if (state != State.DISCOVERING) return Step.None
        if (!ok) return fail("Discovery failed")
        if (!hasCaps || WireVersion.V2 !in local) { state = State.SUBSCRIBING; return Step.Subscribe }
        state = State.READING
        return Step.ReadCaps
    }

    /** Unreadable or malformed CAPS falls back to v1 rather than failing the contact. */
    fun capsRead(ok: Boolean, value: ByteArray?): Step {
        if (state != State.READING) return Step.None
        val peer = if (ok && value != null) runCatching { GattCaps.decodeCaps(value) }.getOrNull() else null
        selected = runCatching { WireVersion.negotiate(local, peer) }.getOrDefault(WireVersion.V1)
        if (selected == WireVersion.V1) { state = State.SUBSCRIBING; return Step.Subscribe }
        state = State.WRITING
        return Step.WriteSelect(GattCaps.encodeSelect(selected))
    }

    /** v2 is used only after the server confirmed the SELECT write. */
    fun selectWritten(ok: Boolean): Step {
        if (state != State.WRITING) return Step.None
        if (!ok) return fail("Version selection rejected")
        wire.selectVersion(selected)
        state = State.SUBSCRIBING
        return Step.Subscribe
    }

    fun subscribed(ok: Boolean): Step {
        if (state != State.SUBSCRIBING) return Step.None
        if (!ok) return fail("Subscription failed")
        state = State.DONE
        return Step.None
    }

    private fun fail(reason: String): Step { state = State.FAILED; return Step.Fail(reason) }
}

/**
 * Encounter end on v2 links: each side sends DONE after its last offer; when both sides are
 * done and the output queue is idle the link is closed early. v1 links never send DONE.
 */
class EncounterEnd {
    var localDone = false
        private set
    var peerDone = false
        private set

    fun markLocalDone(): Boolean { val first = !localDone; localDone = true; return first }
    fun markPeerDone() { peerDone = true }
    /**
     * outputIdle must mean every queued fragment (including our DONE) has completed its GATT
     * write/notification callback; inboundIdle means no partial frame is being reassembled.
     */
    fun shouldClose(outputIdle: Boolean, awaitingAck: Boolean, inboundIdle: Boolean) =
        localDone && peerDone && outputIdle && !awaitingAck && inboundIdle
}
