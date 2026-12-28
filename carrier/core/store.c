// SPDX-License-Identifier: GPL-3.0-or-later
#include "internal.h"

#define MEM (DN_CAP + DN_RECEIPTS)
#define WINDOW 600000u

bool dn_live(uint32_t expires, uint32_t hour)
{
    return expires>hour && expires-hour<=192;
}

uint32_t dn_hour(dn_store *s)
{
    uint64_t wall=s->port.utc_ms(s->port.arg);
    if (!wall || wall/3600000>UINT32_MAX) return UINT32_MAX;
    if (wall>s->high) s->high=wall;
    return (uint32_t)(s->high/3600000);
}

void dn_expire(dn_store *s)
{
    uint32_t now=dn_hour(s);
    if (now==UINT32_MAX) return;
    for (unsigned i=0; i<DN_SLOTS; i++)
        if (s->slots[i].expires<=now) s->slots[i]=(dn_entry){0};
}

typedef struct { unsigned mine, stores, shared; } usage;

static usage prune(dn_store *s, uint32_t label, uint64_t now)
{
    usage used={0};
    unsigned dst=0;
    for (unsigned i=0; i<s->tries; i++) {
        dn_attempt a=s->attempts[i];
        if (now-a.ms>=WINDOW) continue;
        s->attempts[dst++]=a;
        used.shared+=a.stored;
        if (a.label==label) { used.mine++; used.stores+=a.stored; }
    }
    s->tries=dst;
    dst=0;
    for (unsigned i=0; i<s->learned; i++)
        if (now-s->receipts[i]<WINDOW) s->receipts[dst++]=s->receipts[i];
    s->learned=dst;
    return used;
}

unsigned dn_room(dn_store *s, uint32_t label)
{
    usage used=prune(s,label,ticks(s));
    for (unsigned room=DN_ROOM; room>=4; room/=2)
        if (room+s->tries<=DN_TRIES && used.mine+room<=DN_TRIES/2) return room;
    return 0;
}

static unsigned vacant(dn_store *s, unsigned from, unsigned end)
{
    for (unsigned i=from; i<end; i++) if (!s->slots[i].len) return i;
    return DN_NONE;
}

static unsigned occupancy(dn_store *s, uint32_t label)
{
    unsigned count=0;
    for (unsigned i=0; i<DN_CAP; i++) count+=s->slots[i].giver==label;
    return count;
}

// Called only when full. Compare counts without storing a neighbour directory.
static unsigned victim(dn_store *s, uint32_t giver)
{
    unsigned mine=occupancy(s,giver), best=DN_NONE, largest=mine+1;
    uint64_t now=s->high/60000;
    for (unsigned i=0; i<DN_CAP; i++) {
        dn_entry *e=&s->slots[i];
        unsigned count=occupancy(s,e->giver);
        if (count>largest) {
            largest=count;
            best=i;
        } else if ((largest>mine+1 ? count==largest :
                    count>=mine && now>=(uint64_t)e->born+120) &&
                   (best==DN_NONE || e->born<s->slots[best].born)) best=i;
    }
    return best;
}

static unsigned receipt_slot(dn_store *s, bool preferred)
{
    unsigned slot=vacant(s,DN_CAP,MEM);
    if (slot!=DN_NONE || !preferred) return slot;
    slot=DN_CAP;
    for (unsigned i=DN_CAP+1; i<MEM; i++) {
        dn_entry *e=&s->slots[i], *old=&s->slots[slot];
        if (e->preferred!=old->preferred ? !e->preferred : e->expires<old->expires)
            slot=i;
    }
    return slot;
}

static unsigned admit(dn_store *s, uint32_t label, const byte *raw, size_t n,
                      bool file, byte *id)
{
    dn_entry e;
    if (!dn_item(raw,n,&e)) return 0;
    if (id) memcpy(id,e.id,16);
    unsigned known=DN_NONE;
    for (unsigned i=0; i<DN_SLOTS; i++)
        if (s->slots[i].len && !memcmp(s->slots[i].id,e.id,16)) { known=i; break; }
    // A held id still earns ACK 2 at an hour boundary during a link.
    if (known!=DN_NONE && (n!=53 || s->slots[known].len==53)) return 2;
    uint32_t hour=dn_hour(s);
    uint64_t now=ticks(s);
    usage used=prune(s,label,now);
    unsigned dst, remember=DN_NONE;
    if (n==53) {
        if ((!file && s->learned>=DN_RATES) || !dn_live(e.expires,hour)) return 0;
        e.preferred=known!=DN_NONE && (known<DN_CAP || s->slots[known].preferred);
        dst=receipt_slot(s,e.preferred);
    } else {
        if (!file) {
            if (s->tries>=DN_TRIES || used.mine>=DN_TRIES/2) return 0;
            s->attempts[s->tries++]=(dn_attempt){now,label,false};
            if (used.shared>=DN_SHARED && used.stores>=DN_SHARE) return 0;
        }
        if (!dn_live(e.expires,hour)) return 0;
        e.giver=label;
        // Round up so an envelope is protected for at least two hours.
        e.born=(uint32_t)((s->high+59999)/60000);
        dst=vacant(s,0,DN_CAP);
        if (dst==DN_NONE) dst=victim(s,label);
    }
    if (dst==DN_NONE) return 0;
    if (s->slots[dst].len)
        remember=known!=DN_NONE && known>=MEM ? known : vacant(s,MEM,DN_SLOTS);
    if (!dn_save(s,dst,known,remember,&e,raw)) return 0;
    if (file) return 1;
    if (n==53) s->receipts[s->learned++]=now;
    else s->attempts[s->tries-1].stored=true;
    return 1;
}

unsigned dn_admit(dn_store *s, uint32_t label, const byte *raw, size_t n)
{
    return admit(s,label,raw,n,false,NULL);
}

unsigned dn_take(dn_store *s, uint32_t label, const byte *raw, size_t n, byte id[16])
{
    return admit(s,label,raw,n,false,id);
}

unsigned dn_import_item(dn_store *s, const byte *raw, size_t n)
{
    return admit(s,0,raw,n,true,NULL);
}
