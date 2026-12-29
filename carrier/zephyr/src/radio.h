// SPDX-License-Identifier: GPL-3.0-or-later
// Included after the kernel and Bluetooth headers, or the host test doubles.
#ifndef DN_RADIO_H
#define DN_RADIO_H

// Unmeasured on the board. Skip at least one ordinary scan/advertise cycle.
enum { PAUSE_MS=30000, DISCONNECT_MS=5000, CLOSE_GRACE_MS=5000, POLL_MS=100, NEIGHBOURS=16 };

struct calls {
    int64_t until[NEIGHBOURS];
    uint32_t label[NEIGHBOURS];
};

static bool can_call(const struct calls *recent, uint32_t label, int64_t now)
{
    for (unsigned i=0; i<NEIGHBOURS; i++)
        if (recent->label[i]==label && now<recent->until[i]) return false;
    return true;
}

static void pause_call(struct calls *recent, uint32_t label, int64_t now)
{
    unsigned slot=0;
    for (unsigned i=0; i<NEIGHBOURS; i++) {
        if (recent->label[i]==label && recent->until[i]) { slot=i; break; }
        if (recent->until[i]<recent->until[slot]) slot=i;
    }
    recent->label[slot]=label;
    recent->until[slot]=now+PAUSE_MS;
}

// The request and its callback share a deadline. An accepted request must
// not be sent again while the stack is still completing it.
static bool wait_down(struct bt_conn *c, atomic_t *down)
{
    int64_t end=k_uptime_get()+DISCONNECT_MS;
    bool requested=false;
    while (!atomic_get(down)) {
        if (k_uptime_get()>=end) return false;
        if (!requested) requested=!bt_conn_disconnect(c,BT_HCI_ERR_REMOTE_USER_TERM_CONN);
        int64_t left=end-k_uptime_get();
        if (left>0 && !atomic_get(down)) k_sleep(K_MSEC(left<POLL_MS ? left : POLL_MS));
    }
    return true;
}
#endif
