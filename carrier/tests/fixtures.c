// SPDX-License-Identifier: GPL-3.0-or-later
#include "ram.h"
static device d[2];
static dn_store s[2];
static dn_link l[2];
static dn_joiner j;
static byte seq;
static size_t at;

void reset(unsigned i, unsigned hour, const byte *nonce)
{
    fresh(&d[i]);
    memcpy(d[i].nonce,nonce,8);
    d[i].wall=(uint64_t)hour*3600000;
    assert(dn_mount(&s[i],port(&d[i])));
}
void seed_item(unsigned i, unsigned slot, const byte *p, unsigned n)
{
    dn_entry e;
    assert(slot<DN_SLOTS && dn_item(p,n,&e));
    if (slot>=DN_CAP+DN_RECEIPTS) e.len=16;
    assert(dn_save(&s[i],slot,DN_NONE,DN_NONE,&e,e.len==16 ? e.id : p));
}
void start(unsigned i, unsigned room, unsigned space, unsigned limit)
{
    assert(dn_start(&l[i],&s[i],!i,false,1));
    put16(l[i].hello+16,room);
    l[i].room=room;
    l[i].limit=limit;
    l[i].deterministic=true;
    l[i].space=space;
}
int poll_one(unsigned i, byte *out)
{
    int n=(int)dn_poll(&l[i],out);
    if (n) dn_sent(&l[i]);
    return n;
}
int receive(unsigned i, const byte *p, unsigned n)
{
    dn_receive(&l[i],p,n);
    return l[i].status==DN_ERROR;
}
int complete(unsigned i) { return l[i].complete; }
int item(const byte *raw, unsigned n, byte *out)
{
    dn_entry e;
    if (!dn_item(raw,n,&e)) return 0;
    memcpy(out,e.id,16);
    return 1;
}
int canonical(const byte *p, unsigned n, byte *out)
{
    if (!dn_frame(p,n)) return -1;
    if (p[0]==1) n=26;
    memcpy(out,p,n);
    if (p[0]==1) out[2]=0;
    return (int)n;
}
void reset_values(void)
{
    memset(&j,0,sizeof j);
    at=seq=0;
}
int split(const byte *p, unsigned n, unsigned max, byte *out)
{
    size_t len=dn_split(&seq,p,n,&at,max,out);
    if (at==n) at=0;
    return (int)len;
}
int join(const byte *v, unsigned n, byte *out)
{
    int len=dn_join(&j,v,n);
    if (len>0) memcpy(out,j.frame,(size_t)len);
    return len;
}
