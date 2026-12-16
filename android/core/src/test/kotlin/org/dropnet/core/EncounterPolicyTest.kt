// SPDX-License-Identifier: GPL-3.0-or-later
package org.dropnet.core

import java.util.UUID
import org.junit.Assert.*
import org.junit.Test

class EncounterPolicyTest {
    @Test fun directDeliveryPrecedesFullRelayBudgetEvenWithPartialSummary() {
        val peer = UUID(1, 0)
        val relays = List(AbuseLimits.ENCOUNTER_MAX_DATA) {
            Message(UUID(0, it.toLong()), UUID(2, 0), UUID(3, 0), it.toLong(), 1000, "x")
        }
        val direct = relays.first().copy(id = UUID(4, 0), destination = peer, created = 64)
        assertEquals(listOf(direct) + relays, planOffers(relays + direct, peer, emptyList()))
        val later = direct.copy(id = UUID(5, 0), created = 65)
        val partial = setOf(relays.first().id.toString(), relays.last().id.toString())
        assertEquals(listOf(direct, later) + relays.drop(1).dropLast(1),
            planOffers(relays + direct + later, peer, listOf(partial::contains)))
        assertEquals(relays, planOffers(relays + direct, peer, listOf({ it == direct.id.toString() })))
    }

    @Test fun cooldownExpiresBoundsRefreshesAndClears() {
        val peers = PeerCooldown(2)
        peers.record("a", 0, 10)
        peers.record("b", 1, 12)
        peers.record("a", 2, 10)
        peers.record("c", 3, 11)
        assertEquals(2, peers.size)
        assertFalse(peers.contains("b", 4))
        assertTrue(peers.contains("a", 11))
        assertFalse(peers.contains("a", 12))
        assertEquals(1, peers.size)
        assertTrue(peers.contains("c", 13))
        peers.clear()
        assertEquals(0, peers.size)
    }
}
