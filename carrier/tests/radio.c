// SPDX-License-Identifier: GPL-3.0-or-later
// Run the port's wait loop with a fake clock and disconnect callback.
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>

typedef int atomic_t;
struct bt_conn { unsigned attempts, errors; };
static int64_t now, callback_at;
#define BT_HCI_ERR_REMOTE_USER_TERM_CONN 1
#define K_MSEC(ms) (ms)
static int64_t k_uptime_get(void) { return now; }
static void k_sleep(int64_t ms);
static int atomic_get(atomic_t *down) { return *down || now>=callback_at; }
static int bt_conn_disconnect(struct bt_conn *c, int reason)
{
    assert(reason==BT_HCI_ERR_REMOTE_USER_TERM_CONN);
    return c->attempts++<c->errors ? -1 : 0;
}

#include "../zephyr/src/radio.h"

static void k_sleep(int64_t ms)
{
    assert(ms>0);
    now+=ms;
    assert(now<=DISCONNECT_MS);
}

void radio_test(void)
{
    struct calls recent={0};
    assert(can_call(&recent,0,0));
    pause_call(&recent,0,0);
    assert(!can_call(&recent,0,PAUSE_MS-1) && can_call(&recent,1,1));
    assert(can_call(&recent,0,PAUSE_MS));
    for (unsigned i=1; i<NEIGHBOURS; i++) pause_call(&recent,i,i);
    pause_call(&recent,0,NEIGHBOURS); // Refresh after the call.
    pause_call(&recent,NEIGHBOURS,NEIGHBOURS+1);
    for (unsigned i=0; i<=NEIGHBOURS; i++)
        assert(can_call(&recent,i,PAUSE_MS)==(i==1));

    struct bt_conn c={.errors=2};
    atomic_t down=1;
    callback_at=4*POLL_MS;
    assert(wait_down(&c,&down) && !c.attempts);
    down=0;
    assert(wait_down(&c,&down) && c.attempts==3 && now==callback_at);
    callback_at=INT64_MAX;
    for (unsigned errors=0; errors<=1; errors++) {
        c=(struct bt_conn){.errors=errors ? UINT32_MAX : 0};
        now=0;
        assert(!wait_down(&c,&down) && now==DISCONNECT_MS);
        assert(c.attempts==(errors ? DISCONNECT_MS/POLL_MS : 1));
    }
}
