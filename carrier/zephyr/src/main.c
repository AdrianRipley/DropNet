// SPDX-License-Identifier: GPL-3.0-or-later
// The C11 build fix linked on Zephyr 3.7.2. No board execution.
// The main thread alone drives the protocol, flash and transmit state.
#include <zephyr/kernel.h>
#include <zephyr/bluetooth/bluetooth.h>
#include <zephyr/bluetooth/conn.h>
#include <zephyr/bluetooth/gatt.h>
#include <zephyr/console/console.h>
#include <zephyr/random/random.h>
#include <zephyr/storage/flash_map.h>
#include "internal.h"
#include "radio.h"

BUILD_ASSERT(DN_FLASH == FIXED_PARTITION_SIZE(carrier_partition));
BUILD_ASSERT(CONFIG_FLASH_LOAD_SIZE > 0 && CONFIG_FLASH_LOAD_OFFSET + CONFIG_FLASH_LOAD_SIZE
             <= FIXED_PARTITION_OFFSET(carrier_partition));
BUILD_ASSERT(FIXED_PARTITION_OFFSET(carrier_partition) % DN_PAGE == 0);
BUILD_ASSERT(FIXED_PARTITION_OFFSET(carrier_partition) + DN_FLASH <= DT_REG_SIZE(DT_NODELABEL(flash0)));
BUILD_ASSERT(DT_PROP(DT_NODELABEL(flash0),erase_block_size) == DN_PAGE);
BUILD_ASSERT(CONFIG_BT_MAX_CONN == 1);

static dn_store store;
static dn_link session;
static uint64_t epoch, anchor;
static byte boot_salt[16];

static uint64_t elapsed(void *p) { ARG_UNUSED(p); return k_uptime_get(); }
static uint64_t utc(void *p) { return epoch + elapsed(p) - anchor; }
static bool random_bytes(void *p, byte *dst, size_t n)
{
    ARG_UNUSED(p);
    return sys_csrand_get(dst,n)==0;
}
static bool load(void *p, uint32_t at, byte *out, size_t n)
{
    return !flash_area_read(p,at,out,n);
}
static bool save(void *p, uint32_t at, const byte *data, size_t n)
{
    return !flash_area_write(p,at,data,n);
}
static bool erase(void *p, uint32_t at, size_t n)
{
    return !flash_area_erase(p,at,n);
}

// A physically trusted UART supplies Unix seconds once per boot, before BLE.
// Never estimate elapsed time across a power loss from a peer's HELLO.
static bool set_time(void)
{
    if (console_init()) return false;
    unsigned digits=0;
    uint64_t seconds=0;
    for (;;) {
        int ch=console_getchar();
        if (ch<0) return false;
        if (ch=='\r' || ch=='\n') {
            if (digits==10 && seconds) break;
            seconds=digits=0;
        } else if (ch>='0' && ch<='9' && digits<10) {
            seconds=10*seconds+ch-'0';
            digits++;
        } else digits=11;
    }
    epoch=seconds*1000;
    anchor=elapsed(NULL);
    return true;
}

#define UUID(x) BT_UUID_128_ENCODE(x,0x3a15,0x4e24,0xa4ff,0x52b0ba141fac)
static struct bt_uuid_128 service=BT_UUID_INIT_128(UUID(0xf7486779));
static struct bt_uuid_128 rx=BT_UUID_INIT_128(UUID(0xf748677a));
static struct bt_uuid_128 tx=BT_UUID_INIT_128(UUID(0xf748677b));
static const struct bt_data ad[]={
    BT_DATA_BYTES(BT_DATA_UUID128_ALL,UUID(0xf7486779))
};

enum event_type { FOUND, CONNECTED, FAILED, SUBSCRIBED, READY, RX, TX, SENT, STOP };
struct event {
    enum event_type type;
    uint16_t n;
    union { dn_joiner input; bt_addr_le_t addr; struct bt_conn *conn; };
};
// The Bluetooth RX workqueue assembles values in order for the only link.
// Queue whole frames so a smaller MTU does not reduce the burst capacity.
static struct event incoming;
K_MSGQ_DEFINE(events,sizeof(struct event),8,4);
static atomic_t overflow, down, found;
static struct calls recent;
static struct k_spinlock calls_lock;

static bool post(struct event *e)
{
    if (!k_msgq_put(&events,e,K_NO_WAIT)) return true;
    // Drop this event without blocking. The main thread closes the link
    // and discards queued events. Already committed copies stay in flash.
    atomic_set(&overflow,1);
    return false;
}

static void signal_event(enum event_type type)
{
    struct event e={.type=type};
    post(&e);
}

static bool value(enum event_type type, const void *data, uint16_t len)
{
    if (type!=incoming.type) return false;
    int n=data ? dn_join(&incoming.input,data,len) : -1;
    if (n<0) { signal_event(STOP); return false; }
    if (!n) return true;
    incoming.n=(uint16_t)n;
    return post(&incoming);
}

static ssize_t write_rx(struct bt_conn *conn, const struct bt_gatt_attr *attr,
                        const void *p, uint16_t n, uint16_t offset, uint8_t flags)
{
    ARG_UNUSED(conn);
    ARG_UNUSED(attr);
    if (offset || (flags & (BT_GATT_WRITE_FLAG_PREPARE | BT_GATT_WRITE_FLAG_EXECUTE)))
        return BT_GATT_ERR(BT_ATT_ERR_NOT_SUPPORTED);
    return value(RX,p,n) ? n : BT_GATT_ERR(BT_ATT_ERR_INSUFFICIENT_RESOURCES);
}

static void subscribed(const struct bt_gatt_attr *attr, uint16_t v)
{
    ARG_UNUSED(attr);
    // A partial write before subscription cannot be part of this link.
    if (v==BT_GATT_CCC_NOTIFY && incoming.type==RX) incoming.input.used=incoming.input.seq=0;
    signal_event(v==BT_GATT_CCC_NOTIFY ? SUBSCRIBED : STOP);
}

BT_GATT_SERVICE_DEFINE(local,
    BT_GATT_PRIMARY_SERVICE(&service.uuid),
    BT_GATT_CHARACTERISTIC(&rx.uuid,BT_GATT_CHRC_WRITE | BT_GATT_CHRC_WRITE_WITHOUT_RESP,
                           BT_GATT_PERM_WRITE,NULL,write_rx,NULL),
    BT_GATT_CHARACTERISTIC(&tx.uuid,BT_GATT_CHRC_NOTIFY,BT_GATT_PERM_NONE,NULL,NULL,NULL),
    BT_GATT_CCC(subscribed,BT_GATT_PERM_READ | BT_GATT_PERM_WRITE)
);

static void connected(struct bt_conn *conn, uint8_t err)
{
    if (err) { signal_event(FAILED); return; }
    struct bt_conn_info info;
    if (bt_conn_get_info(conn,&info)) {
        bt_conn_disconnect(conn,BT_HCI_ERR_REMOTE_USER_TERM_CONN);
        return;
    }
    incoming.type=info.role==BT_CONN_ROLE_CENTRAL ? TX : RX;
    incoming.input.used=incoming.input.seq=0;
    atomic_clear(&down);
    struct event e={.type=CONNECTED,.conn=bt_conn_ref(conn)};
    if (!post(&e)) {
        bt_conn_disconnect(conn,BT_HCI_ERR_REMOTE_USER_TERM_CONN);
        bt_conn_unref(e.conn);
    }
}

static void disconnected(struct bt_conn *conn, uint8_t reason)
{
    ARG_UNUSED(conn);
    ARG_UNUSED(reason);
    signal_event(STOP);
    atomic_set(&down,1);
}

BT_CONN_CB_DEFINE(callbacks)={.connected=connected,.disconnected=disconnected};

static enum bt_security_err reject(struct bt_conn *conn,
                                    const struct bt_conn_pairing_feat *const feat)
{
    ARG_UNUSED(conn);
    ARG_UNUSED(feat);
    return BT_SECURITY_ERR_PAIR_NOT_ALLOWED;
}
static const struct bt_conn_auth_cb auth={.pairing_accept=reject};

static bool match(struct bt_data *field, void *arg)
{
    if (field->type==BT_DATA_UUID128_ALL || field->type==BT_DATA_UUID128_SOME) {
        for (unsigned i=0; i+16<=field->data_len; i+=16)
            if (!memcmp(field->data+i,service.val,16)) {
                *(bool *)arg=true;
                return false;
            }
    }
    return true;
}

static uint32_t label(const bt_addr_le_t *addr)
{
    byte id[4];
    sha h;
    begin(&h,"");
    feed(&h,boot_salt,sizeof boot_salt);
    feed(&h,addr,sizeof *addr);
    finish(&h,id,sizeof id);
    return get32(id);
}

static void postpone(uint32_t peer)
{
    int64_t now=k_uptime_get();
    k_spinlock_key_t key=k_spin_lock(&calls_lock);
    pause_call(&recent,peer,now);
    k_spin_unlock(&calls_lock,key);
}

static void scan(const bt_addr_le_t *addr, int8_t rssi, uint8_t type, struct net_buf_simple *buf)
{
    ARG_UNUSED(rssi);
    if (type!=BT_GAP_ADV_TYPE_ADV_IND && type!=BT_GAP_ADV_TYPE_SCAN_RSP) return;
    bool ok=false;
    bt_data_parse(buf,match,&ok);
    if (!ok || atomic_get(&found)) return;
    uint32_t peer=label(addr);
    int64_t now=k_uptime_get();
    k_spinlock_key_t key=k_spin_lock(&calls_lock);
    bool allowed=can_call(&recent,peer,now);
    k_spin_unlock(&calls_lock,key);
    if (allowed && atomic_cas(&found,0,1)) {
        struct event e={.type=FOUND,.addr=*addr};
        post(&e);
    }
}

static uint16_t rx_handle;
static struct bt_gatt_discover_params discover, ccc;
static struct bt_gatt_subscribe_params sub;
static uint8_t notify(struct bt_conn *c, struct bt_gatt_subscribe_params *params,
                      const void *p, uint16_t n)
{
    ARG_UNUSED(c);
    ARG_UNUSED(params);
    return value(TX,p,n) ? BT_GATT_ITER_CONTINUE : BT_GATT_ITER_STOP;
}

static void ready(struct bt_conn *c, uint8_t err, struct bt_gatt_subscribe_params *params)
{
    ARG_UNUSED(c);
    ARG_UNUSED(params);
    if (!err) incoming.input.used=incoming.input.seq=0;
    signal_event(err ? STOP : READY);
}

static uint8_t discovered(struct bt_conn *c, const struct bt_gatt_attr *attr,
                          struct bt_gatt_discover_params *params)
{
    if (!attr) {
        if (!rx_handle || !sub.value_handle || sub.value_handle>=sub.end_handle ||
            bt_gatt_subscribe(c,&sub)) signal_event(STOP);
        return BT_GATT_ITER_STOP;
    }
    if (params->type==BT_GATT_DISCOVER_PRIMARY) {
        const struct bt_gatt_service_val *svc=attr->user_data;
        if (attr->handle>=svc->end_handle) {
            signal_event(STOP);
            return BT_GATT_ITER_STOP;
        }
        params->uuid=NULL;
        params->start_handle=attr->handle+1;
        params->end_handle=sub.end_handle=svc->end_handle;
        params->type=BT_GATT_DISCOVER_CHARACTERISTIC;
        if (bt_gatt_discover(c,params)) signal_event(STOP);
        return BT_GATT_ITER_STOP;
    }
    const struct bt_gatt_chrc *ch=attr->user_data;
    if (ch->value_handle<=attr->handle || ch->value_handle>params->end_handle) {
        signal_event(STOP);
        return BT_GATT_ITER_STOP;
    }
    if (sub.value_handle && sub.end_handle>=attr->handle) sub.end_handle=attr->handle-1;
    if (!bt_uuid_cmp(ch->uuid,&rx.uuid) && (ch->properties & BT_GATT_CHRC_WRITE))
        rx_handle=ch->value_handle;
    if (!bt_uuid_cmp(ch->uuid,&tx.uuid) && (ch->properties & BT_GATT_CHRC_NOTIFY))
        sub.value_handle=ch->value_handle;
    return BT_GATT_ITER_CONTINUE;
}

static void mtu_ready(struct bt_conn *c, uint8_t err, struct bt_gatt_exchange_params *params)
{
    ARG_UNUSED(err); // A rejected exchange keeps the default MTU.
    ARG_UNUSED(params);
    rx_handle=0;
    ccc=(struct bt_gatt_discover_params){0};
    sub=(struct bt_gatt_subscribe_params){.notify=notify,.subscribe=ready,
         .value=BT_GATT_CCC_NOTIFY,.disc_params=&ccc};
    atomic_set_bit(sub.flags,BT_GATT_SUBSCRIBE_FLAG_VOLATILE);
    discover=(struct bt_gatt_discover_params){.uuid=&service.uuid,.func=discovered,
        .start_handle=1,.end_handle=0xffff,.type=BT_GATT_DISCOVER_PRIMARY};
    if (bt_gatt_discover(c,&discover)) signal_event(STOP);
}

static void written(struct bt_conn *c, uint8_t err, struct bt_gatt_write_params *params)
{
    ARG_UNUSED(c);
    ARG_UNUSED(params);
    signal_event(err ? STOP : SENT);
}

static void notified(struct bt_conn *c, void *arg)
{
    ARG_UNUSED(c);
    ARG_UNUSED(arg);
    signal_event(SENT);
}

static int send_value(struct bt_conn *c, bool caller, byte *data, uint16_t n)
{
    static struct bt_gatt_write_params write;
    static struct bt_gatt_notify_params note;
    if (caller) {
        write=(struct bt_gatt_write_params){.handle=rx_handle,.func=written,.data=data,.length=n};
        return bt_gatt_write(c,&write);
    }
    note=(struct bt_gatt_notify_params){.attr=&local.attrs[4],.data=data,.len=n,.func=notified};
    return bt_gatt_notify_cb(c,&note);
}

static bool run_link(struct bt_conn *c, bool caller, struct event *e)
{
    static struct bt_gatt_exchange_params mtu={.func=mtu_ready};
    static byte frame[DN_FRAME], v[DN_VALUE];
    bool started=false, busy=false;
    uint32_t peer=label(bt_conn_get_dst(c));
    byte seq=0;
    size_t n=0, at=0;
    int64_t deadline=k_uptime_get()+15000;
    if (caller && bt_gatt_exchange_mtu(c,&mtu)) mtu_ready(c,0,&mtu);
    while (!atomic_get(&down) && !atomic_get(&overflow)) {
        if (!k_msgq_get(&events,e,K_MSEC(POLL_MS))) {
            if (e->type==STOP) break;
            if (e->type==(caller ? READY : SUBSCRIBED)) {
                if (started || !dn_start(&session,&store,caller,false,peer)) break;
                started=true;
            } else if (e->type==(caller ? TX : RX)) {
                if (!started) break;
                dn_receive(&session,e->input.frame,e->n);
            } else if (e->type==SENT && busy) {
                busy=false;
                if (at==n) { dn_sent(&session); n=at=0; }
            }
        }
        if (!started) {
            if (k_uptime_get()>=deadline) break;
            continue;
        }
        dn_tick(&session);
        if (session.status!=DN_ACTIVE) break;
        if (busy) continue;
        if (!n) n=dn_poll(&session,frame);
        if (n) {
            size_t len=dn_split(&seq,frame,n,&at,bt_gatt_get_mtu(c)-3,v);
            if (!len || send_value(c,caller,v,len)) break;
            busy=true;
        }
    }
    if (!caller && !atomic_get(&down)) {
        const byte close=0x80;
        bt_gatt_notify(c,&local.attrs[4],&close,1);
        for (unsigned i=0; i<CLOSE_GRACE_MS && !atomic_get(&down); i+=POLL_MS)
            k_sleep(K_MSEC(POLL_MS));
    }
    bool closed=wait_down(c,&down);
    k_msgq_purge(&events);
    atomic_clear(&overflow);
    bt_conn_unref(c);
    if (caller) postpone(peer);
    return closed;
}

static bool accept_event(struct event *e)
{
    // Without a confirmed disconnect the old callbacks may still run.
    // Stop the carrier rather than reusing the single slot and its buffers.
    return e->type!=CONNECTED || run_link(e->conn,incoming.type==TX,e);
}

int main(void)
{
    const struct flash_area *area;
    if (!set_time() || flash_area_open(FIXED_PARTITION_ID(carrier_partition),&area) ||
        flash_area_align(area)!=4 ||
        !dn_mount(&store,(dn_port){(void *)area,random_bytes,elapsed,utc,load,save,erase}) ||
        !random_bytes(NULL,boot_salt,sizeof boot_salt) ||
        bt_conn_auth_cb_register(&auth) || bt_enable(NULL)) return 1;

    // Alternate roles on a single connection slot. Jitter breaks lockstep.
    bool caller=false;
    for (;;) {
        struct event e;
        dn_expire(&store);
        if (!dn_prepare(&store)) return 1;
        // A connection can win the race with stopping the advertiser.
        if (!k_msgq_get(&events,&e,K_MSEC(1000+sys_rand32_get()%2001))) {
            if (!accept_event(&e)) return 1;
            continue;
        }
        caller=!caller;
        if (caller) {
            atomic_clear(&found);
            if (bt_le_scan_start(BT_LE_SCAN_ACTIVE,scan)) continue;
            int err=k_msgq_get(&events,&e,K_SECONDS(2));
            bt_le_scan_stop();
            if (err) continue;
            if (e.type!=FOUND) {
                if (!accept_event(&e)) return 1;
                continue;
            }
            postpone(label(&e.addr)); // Include failed attempts. Inbound links stay open to all.
            struct bt_conn *pending;
            struct bt_conn_le_create_param create=*BT_CONN_LE_CREATE_CONN;
            create.timeout=800;
            if (bt_conn_le_create(&e.addr,&create,BT_LE_CONN_PARAM_DEFAULT,&pending)) continue;
            bt_conn_unref(pending);
            if (k_msgq_get(&events,&e,K_SECONDS(10))) continue;
        } else {
            if (bt_le_adv_start(BT_LE_ADV_PARAM(BT_LE_ADV_OPT_CONNECTABLE |
                  BT_LE_ADV_OPT_ONE_TIME,400,480,NULL),ad,ARRAY_SIZE(ad),NULL,0)) continue;
            int err=k_msgq_get(&events,&e,K_SECONDS(6));
            bt_le_adv_stop();
            if (err) continue;
        }
        if (!accept_event(&e)) return 1;
    }
}
