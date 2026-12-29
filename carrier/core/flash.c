// SPDX-License-Identifier: GPL-3.0-or-later
// Append one transition per admission. Publish a new bank only after copying
// every occupied slot. All writes finish in order before the next one starts.
#include "internal.h"

#define HEADER 32u
#define PREFIX 24u
#define OVERHEAD (PREFIX + 12u)
#define MEMORY_START (DN_CAP + DN_RECEIPTS)

static uint32_t span(unsigned len) { return OVERHEAD + ((len+3u)&~3u); }

static bool read_at(dn_store *s, uint32_t pos, byte *dst, size_t n)
{
    if (!s->fault && s->port.read(s->port.arg,pos,dst,n)) return true;
    s->fault=true;
    return false;
}

bool dn_load(dn_store *s, unsigned i, byte *out)
{
    const dn_entry *e=&s->slots[i];
    dn_entry stored;
    if (e->len<=16 || !read_at(s,e->offset,out,e->len)) return false;
    // Never forward or copy bytes that no longer match the admitted id.
    if (dn_item(out,e->len,&stored) && !memcmp(stored.id,e->id,16)) return true;
    s->fault=true;
    return false;
}

static bool sealed(const byte *buf, unsigned n)
{
    byte sum[8];
    if (get32(buf+n-4)!=0) return false;
    hash("",buf,n-12,sum,8);
    return !memcmp(buf+n-12,sum,8);
}

static bool publish(dn_store *s, uint32_t pos, unsigned n)
{
    byte *r=s->record;
    hash("",r,n-12,r+n-12,8);
    put32(r+n-4,0);
    dn_port *p=&s->port;
    if (!s->fault && p->write(p->arg,pos,r,n-4) && p->write(p->arg,pos+n-4,r+n-4,4))
        return true;
    s->fault=true;
    return false;
}

// The destination's old id may move to memory. Removing the incoming
// envelope or remembered id and installing a receipt is the same transaction.
static void apply(dn_store *s, unsigned dst, unsigned remove, unsigned remember, dn_entry e)
{
    if (remove!=DN_NONE) s->slots[remove]=(dn_entry){0};
    if (remember!=DN_NONE) {
        dn_entry victim=s->slots[dst];
        victim.preferred= victim.preferred || envelope(victim.len);
        victim.len=16;
        victim.wanted=false;
        s->slots[remember]=victim;
    }
    s->slots[dst]=e;
}

static bool append(dn_store *s, unsigned dst, unsigned remove, unsigned remember,
                   dn_entry *e, const byte *raw)
{
    byte *r=s->record;
    unsigned n=span(e->len);
    put16(r,e->len);
    put16(r+2,dst);
    put16(r+4,remove);
    put16(r+6,remember);
    put32(r+8,e->born);
    put32(r+12,e->giver);
    put32(r+16,e->expires);
    put32(r+20,e->preferred);
    if (raw!=r+PREFIX) memcpy(r+PREFIX,raw,e->len);
    memset(r+PREFIX+e->len,0,n-OVERHEAD-e->len);
    if (!publish(s,s->tail,n)) return false;
    e->offset=s->tail+PREFIX;
    s->tail+=n;
    return true;
}

static bool compact(dn_store *s)
{
    uint32_t base=s->base ? 0 : DN_BANK;
    if (s->generation==UINT32_MAX || !s->port.erase(s->port.arg,base,DN_BANK)) {
        s->fault=true;
        return false;
    }
    s->tail=base+HEADER;
    for (unsigned i=0; i<DN_SLOTS; i++) {
        dn_entry *e=&s->slots[i];
        if (!e->len) continue;
        byte *raw=s->record+PREFIX;
        if (e->len==16) memcpy(raw,e->id,16);
        else if (!dn_load(s,i,raw)) return false;
        if (!append(s,i,DN_NONE,DN_NONE,e,raw)) return false;
    }
    byte *h=s->record;
    memcpy(h,"DNC1",4);
    put32(h+4,++s->generation);
    put32(h+8,DN_CAP);
    put32(h+12,DN_BANK);
    put32(h+16,s->tail);
    if (!publish(s,base,HEADER)) return false;
    s->base=base;
    return true;
}

bool dn_prepare(dn_store *s)
{
    if (s->fault) return false;
    s->defer_compaction=true;
    uint32_t used=s->tail-s->base, left=DN_BANK-used;
    if (left<sizeof s->record) return compact(s);
    if (left>=DN_ROOM*sizeof s->record) return true;

    // Prepare for a full offer. Avoid rewriting a dense bank repeatedly
    // unless we can recover at least one window of four large records.
    uint32_t live=HEADER;
    for (unsigned i=0; i<DN_SLOTS; i++)
        if (s->slots[i].len) live+=span(s->slots[i].len);
    return used<live+4*sizeof s->record || compact(s);
}

bool dn_save(dn_store *s, unsigned dst, unsigned remove, unsigned remember,
             const dn_entry *entry, const byte *raw)
{
    if (s->fault) return false;
    dn_entry e=*entry;
    if (s->tail+span(e.len)>s->base+DN_BANK && (s->defer_compaction || !compact(s)))
        return false;
    if (!append(s,dst,remove,remember,&e,raw)) return false;
    apply(s,dst,remove,remember,e);
    return true;
}

static bool replay(dn_store *s)
{
    const byte *r=s->record;
    unsigned len=get16(r), dst=get16(r+2), remove=get16(r+4), remember=get16(r+6);
    if (dst>=DN_SLOTS || (remove!=DN_NONE && remove>=DN_SLOTS) ||
        (remember!=DN_NONE && (remember<MEMORY_START || remember>=DN_SLOTS)))
        return false;
    dn_entry e={.len=16,.expires=get32(r+16)};
    if (dst>=MEMORY_START) {
        if (len!=16) return false;
        memcpy(e.id,r+PREFIX,16);
    } else if (!dn_item(r+PREFIX,len,&e) || (dst<DN_CAP)!=envelope(len) ||
               e.expires!=get32(r+16)) return false;
    e.born=get32(r+8);
    e.giver=get32(r+12);
    e.preferred=get32(r+20)!=0;
    e.offset=s->tail+PREFIX;
    apply(s,dst,remove,remember,e);
    return true;
}

bool dn_mount(dn_store *s, dn_port port)
{
    memset(s,0,sizeof *s);
    s->port=port;
    byte *r=s->record;
    uint32_t snapshot=0;
    for (unsigned base=0; base<DN_FLASH; base+=DN_BANK) {
        if (!read_at(s,base,r,HEADER)) return false;
        if (!sealed(r,HEADER)) continue;
        if (memcmp(r,"DNC1",4) || get32(r+8)!=DN_CAP || get32(r+12)!=DN_BANK)
            return false;
        if (get32(r+4)>s->generation) {
            s->generation=get32(r+4);
            s->base=base;
            snapshot=get32(r+16);
        }
    }
    if (!s->generation) {
        // Only a blank partition or interrupted first initialization is expected.
        // Never silently format a partition containing unrecognized records.
        for (uint32_t at=HEADER; at<DN_FLASH;) {
            unsigned n=DN_FLASH-at;
            if (n>sizeof s->record) n=sizeof s->record;
            if (!read_at(s,at,r,n)) return false;
            for (unsigned i=0; i<n; i++) if (r[i]!=0xff) return false;
            at+=n;
        }
        s->base=DN_BANK;
        return compact(s);
    }
    uint32_t end=s->base+DN_BANK;
    s->tail=s->base+HEADER;
    if (snapshot<s->tail || snapshot>end) return false;
    while (s->tail+span(16)<=end) {
        if (!read_at(s,s->tail,r,4)) return false;
        unsigned len=get16(r), n=span(len);
        if (len!=16 && len!=53 && !envelope(len)) break;
        if (n>end-s->tail || !read_at(s,s->tail,r,n)) break;
        if (!sealed(r,n)) {
            if (get32(r+n-4)==0) return false;
            break;
        }
        if (!replay(s)) return false;
        s->tail+=n;
    }
    if (s->fault || s->tail<snapshot) return false;
    // A cut may have programmed any subset of the next record, even if its
    // length still looks erased. Never program that area again without erasing.
    unsigned n=end-s->tail;
    if (n>sizeof s->record) n=sizeof s->record;
    if (n && !read_at(s,s->tail,r,n)) return false;
    bool torn=false;
    for (unsigned i=0; i<n; i++) torn|=r[i]!=0xff;
    // A committed record with only its length damaged is not a torn write.
    static const uint16_t sizes[]={16,53,501,1013};
    for (unsigned i=0; i<4; i++) {
        if (span(sizes[i])>n) break;
        put16(r,sizes[i]);
        if (sealed(r,span(sizes[i]))) return false;
    }
    // One write cannot reach further. Anything there means a damaged log.
    for (uint32_t at=s->tail+n; at<end; at+=n) {
        n=end-at<sizeof s->record ? end-at : sizeof s->record;
        if (!read_at(s,at,r,n)) return false;
        for (unsigned i=0; i<n; i++) if (r[i]!=0xff) return false;
    }
    if (torn) s->tail=end;
    return true;
}
