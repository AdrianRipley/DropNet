// SPDX-License-Identifier: GPL-3.0-or-later
// Stress both larger inventory shapes. No item body is requested here.
#include "ram.h"
#include <stdio.h>

static device d;
static dn_store s;
static dn_link l;
static byte frame[DN_FRAME];

static void listing(bool slow)
{
    assert(dn_start(&l,&s,true,false,1));
    assert(dn_poll(&l,frame)==26);
    dn_sent(&l);
    frame[18]^=1;
    dn_receive(&l,frame,26);
    assert(dn_poll(&l,frame)>2 && frame[0]==2);
    unsigned bytes=((1u<<frame[1])+7)/8;
    if (slow) d.now+=15000;
    dn_sent(&l);
    memset(frame+1,255,bytes);
    frame[0]=3;
    dn_receive(&l,frame,1+bytes);
    if (slow) d.now+=15000;
    do {
        assert(dn_poll(&l,frame)>2 && frame[0]==4);
        dn_sent(&l);
    } while (!frame[1]);
    if (slow) {
        assert(frame[1]==2 && l.listed==255);
        return;
    }
    assert(frame[1]==1 && l.listed>DN_SLOTS-10);
    memset(frame,0,sizeof frame);
    frame[0]=5;
    unsigned left=(l.listed+7)/8;
    if (DN_CAP==2048) assert(left>1022);
    while (left>1022) {
        dn_receive(&l,frame,1024);
        assert(l.status==DN_ACTIVE && !dn_poll(&l,frame));
        left-=1022;
    }
    frame[1]=1;
    dn_receive(&l,frame,left+2);
    assert(dn_poll(&l,frame)==1 && frame[0]==9);
    dn_sent(&l);
    dn_receive(&l,frame,1);
    assert(l.complete);
}

static void collision(void)
{
    assert(dn_start(&l,&s,true,false,1));
    assert(dn_poll(&l,frame)==26);
    dn_sent(&l);
    frame[18]^=1;
    dn_receive(&l,frame,26);
    assert(dn_poll(&l,frame)>2 && frame[0]==2);
    dn_sent(&l);
    // Two entries sharing the last bit of the first MISSING frame, then
    // one hit and one miss in the second. Stop before loading any bodies.
    for (unsigned i=0; i<l.count; i++) l.tokens[i].token=i;
    l.tokens[8176].token=8175;
    memset(frame+1,255,16);
    frame[0]=3;
    dn_receive(&l,frame,17);
    do {
        assert(dn_poll(&l,frame)>2 && frame[0]==4);
        dn_sent(&l);
    } while (!frame[1]);
    assert(l.listed==DN_SLOTS-1);
    memset(frame,0,sizeof frame);
    frame[0]=5;
    frame[1023]=1;
    dn_receive(&l,frame,sizeof frame);
    assert(!dn_poll(&l,frame));
    frame[1]=1;
    frame[2]=128;
    dn_receive(&l,frame,2+(l.listed+7)/8-1022);
    assert(l.status==DN_ACTIVE);
    for (unsigned i=0; i<l.count; i++)
        assert(s.slots[l.tokens[i].slot].wanted==(i>=8175 && i<=8177));
}

int main(void)
{
    fresh(&d);
    assert(dn_mount(&s,port(&d)));
    for (unsigned i=0; i<DN_SLOTS; i++) {
        dn_entry *e=&s.slots[i];
        e->len=i<DN_CAP ? 501 : i<DN_CAP+DN_RECEIPTS ? 53 : 16;
        e->expires=494001;
        put32(e->id,i);
    }
    listing(true);
    listing(false);
    if (DN_CAP==2048) collision();
    printf("%u slots, %u listed, slow cut and MISSING passed\n",DN_SLOTS,l.listed);
}
