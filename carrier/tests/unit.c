// SPDX-License-Identifier: GPL-3.0-or-later
#include "ram.h"
#include <stdio.h>
#include <stdlib.h>
#include <time.h>

static device d, snapshot;
static dn_store s;
static dn_link l;
static byte env[1013], rcpt[53], frame[1024], raw[1026];
static const uint32_t hour=494000;
static unsigned cuts;
void radio_test(void);

static void reset(void)
{
    fresh(&d);
    assert(dn_mount(&s,port(&d)));
}

static void make(unsigned number, unsigned expires)
{
    memset(env,0,sizeof env);
    memset(rcpt,0,sizeof rcpt);
    put32(rcpt+37,number);
    env[0]=DN_ENV;
    rcpt[0]=DN_RCPT;
    hash("DropNet/ack/4",rcpt+37,16,env+1,16);
    put32(env+17,expires);
    put32(rcpt+1,expires);
    put32(env+21,number);
    hash("",env+21,992,rcpt+5,32);
}

static unsigned contains(const byte *p, unsigned n)
{
    dn_entry e;
    assert(dn_item(p,n,&e));
    unsigned len=0;
    for (unsigned i=0; i<DN_SLOTS; i++) {
        dn_entry *slot=&s.slots[i];
        if (slot->len && !memcmp(slot->id,e.id,16)) {
            assert(!len);
            len=slot->len;
            if (len>16) {
                byte stored[1013];
                dn_entry again;
                assert(dn_load(&s,i,stored) && dn_item(stored,len,&again));
                assert(!memcmp(again.id,e.id,16));
            }
        }
    }
    return len;
}

static void items(void)
{
    reset();
    assert(dn_live(hour+1,hour) && dn_live(hour+192,hour));
    assert(!dn_live(hour,hour) && !dn_live(hour+193,hour));
    assert(!dn_live(1,UINT32_MAX-1) && dn_live(UINT32_MAX,UINT32_MAX-1));
    make(0,hour+192); // A zero token is valid in a receipt.
    assert(dn_admit(&s,1,env,sizeof env)==1);
    env[22]^=1; // Same commitment, different body.
    assert(dn_admit(&s,1,env,sizeof env)==1);
    env[22]^=1;
    rcpt[40]^=1;
    assert(dn_admit(&s,1,rcpt,53)==1);
    assert(contains(env,sizeof env)==1013);
    rcpt[40]^=1;
    assert(dn_admit(&s,1,rcpt,53)==1);
    assert(contains(env,sizeof env)==53);
    assert(dn_admit(&s,1,env,sizeof env)==2);
    env[22]^=1;
    assert(contains(env,sizeof env)==1013);
    d.wall+=192ull*3600000;
    assert(dn_admit(&s,1,env,sizeof env)==2 && s.tries==2);
    dn_expire(&s);
    assert(!contains(env,sizeof env));
    assert(dn_admit(&s,1,env,sizeof env)==0);
    make(9,hour+500);
    assert(dn_admit(&s,1,env,sizeof env)==0);
    assert(dn_admit(&s,1,rcpt,53)==0);
    assert(s.tries==4);
}

static void quotas(void)
{
    reset();
    for (unsigned i=0; i<DN_TRIES/2; i++) {
        make(i,hour);
        assert(!dn_admit(&s,1,env,501));
    }
    assert(!dn_room(&s,1) && dn_room(&s,2)==DN_ROOM);
    make(500,hour+1);
    assert(!dn_admit(&s,1,env,501) && s.tries==DN_TRIES/2);
    make(500,hour);
    for (unsigned i=0; i<DN_TRIES/2; i++) assert(!dn_admit(&s,2,env,501));
    d.now=599999;
    assert(!dn_room(&s,3));
    make(501,hour+1);
    assert(!dn_admit(&s,3,env,501) && s.tries==DN_TRIES);
    d.now++;
    assert(dn_room(&s,1)==DN_ROOM);
    for (unsigned i=0; i<DN_CAP; i++) {
        make(i,hour+1);
        assert(dn_admit(&s,1,env,sizeof env)==1);
    }
    for (unsigned i=0; i<DN_SHARE; i++) {
        make(i+100,hour+1);
        assert(dn_admit(&s,2,env,sizeof env)==1);
    }
    make(400,hour+1);
    assert(!dn_admit(&s,2,env,sizeof env));
    make(0,hour+1);
    assert(contains(env,sizeof env)==16);
    assert(dn_admit(&s,3,env,sizeof env)==2);
    assert(dn_mount(&s,port(&d)) && contains(env,sizeof env)==16);
    assert(dn_admit(&s,3,rcpt,53)==1 && contains(env,sizeof env)==53);
    reset();
    for (unsigned i=0; i<DN_CAP; i++) {
        make(i,hour+72);
        assert(dn_import_item(&s,env,sizeof env)==1);
    }
    make(501,hour+72);
    assert(!dn_import_item(&s,env,sizeof env));
    d.wall+=7200000;
    assert(dn_import_item(&s,env,sizeof env)==1);
    for (unsigned i=0; i<DN_RECEIPTS; i++) {
        make(1000+i,hour+72);
        assert(dn_import_item(&s,rcpt,53)==1);
    }
    make(2000,hour+72);
    assert(!dn_import_item(&s,rcpt,53));
    make(501,hour+72);
    assert(dn_import_item(&s,rcpt,53)==1);
    make(1000,hour+72);
    assert(contains(env,sizeof env)==16);
    // Remembering an unrelated receipt does not turn it into a preferred one.
    assert(!dn_import_item(&s,rcpt,53));
    assert(dn_mount(&s,port(&d)) && !dn_import_item(&s,rcpt,53));
    reset();
    for (unsigned i=0; i<DN_RATES; i++) {
        make(i,hour+72);
        assert(dn_import_item(&s,env,sizeof env)==1);
        assert(dn_admit(&s,1,rcpt,53)==1);
    }
    make(444,hour+72);
    assert(dn_import_item(&s,env,sizeof env)==1);
    assert(!dn_admit(&s,1,rcpt,53));
    d.now+=600000;
    assert(dn_admit(&s,1,rcpt,53)==1);
}

static void interrupt_at(unsigned cut, bool close)
{
    d=snapshot;
    assert(dn_mount(&s,port(&d)));
    d.cut=cut;
    unsigned status=close ? dn_admit(&s,1,rcpt,53) : dn_admit(&s,1,env,sizeof env);
    d.cut=-1;
    assert(dn_mount(&s,port(&d)));
    assert(contains(env,sizeof env)==(status ? (close ? 53u : 1013u) : (close ? 1013u : 0u)));
    if (!status) {
        if (close) assert(dn_admit(&s,1,rcpt,53)==1);
        else assert(dn_admit(&s,1,env,sizeof env)==1);
    }
    assert(dn_mount(&s,port(&d)));
    assert(contains(env,sizeof env)==(close ? 53u : 1013u));
    cuts++;
}

static void power(void)
{
    // Interrupt initialization, including a partial generation header.
    for (unsigned i=DN_BANK-1; i<=DN_BANK+32; i++) {
        fresh(&d);
        d.cut=i;
        assert(dn_mount(&s,port(&d))==(i==DN_BANK+32));
        d.cut=-1;
        assert(dn_mount(&s,port(&d)) && s.generation==1);
        cuts++;
    }
    reset();
    make(1,hour+1);
    snapshot=d;
    for (unsigned i=0; i<=1052; i++) interrupt_at(i,false);
    snapshot=d;
    for (unsigned i=0; i<=92; i++) interrupt_at(i,true);
    reset();
    // Fill two generations with expired records. Reclaim to the nonempty bank.
    unsigned id=0;
    while (s.generation<4) {
        make(++id,dn_hour(&s)+1);
        assert(dn_import_item(&s,env,sizeof env)==1);
        assert(contains(env,sizeof env)==1013);
        d.wall+=3600000;
        dn_expire(&s);
    }
    assert(d.erases[0]==2 && d.erases[1]==2);
}

static void eviction_cuts(void)
{
    reset();
    for (unsigned i=0; i<DN_CAP; i++) {
        make(i,hour+4);
        assert(dn_admit(&s,1,env,501)==1);
    }
    snapshot=d;
    // Only two outcomes are legal. Either the old copy survives, or both
    // its remembered id and the new copy are durable.
    for (unsigned cut=0; cut<=540; cut++) {
        d=snapshot;
        assert(dn_mount(&s,port(&d)));
        make(100,hour+4);
        d.cut=cut;
        unsigned accepted=dn_admit(&s,2,env,501);
        d.cut=-1;
        assert(dn_mount(&s,port(&d)));
        assert(contains(env,501)==(accepted ? 501u : 0u));
        make(0,hour+4);
        assert(contains(env,501)==(accepted ? 16u : 501u));
        cuts++;
    }
}

static void gc_cuts(void)
{
    reset();
    // Make the next erase overwrite a previously committed generation.
    d.flash[s.tail+9]=0;
    assert(dn_mount(&s,port(&d)));
    // Keep only one live row at compaction. A torn tail forces the next write
    // into the other bank just as a full log would.
    make(1,hour+2);
    assert(dn_admit(&s,1,env,sizeof env)==1);
    assert(s.generation==2 && s.base==DN_BANK);
    d.flash[s.tail+9]=0;
    snapshot=d;
    for (unsigned i=0; i<DN_BANK; i+=DN_PAGE/2) interrupt_at(i,true);
    for (unsigned i=DN_BANK-1; i<=DN_BANK+1052+32+92; i++) interrupt_at(i,true);
    assert(d.erases[0] && d.erases[1]);
}

static void hello(bool caller, bool equal, uint32_t peer_hour)
{
    assert(dn_start(&l,&s,caller,false,7));
    if (caller) {
        assert(dn_poll(&l,frame)==26);
        dn_sent(&l);
    }
    memcpy(frame,l.hello,26);
    put32(frame+11,peer_hour);
    if (!equal) frame[18]^=1;
    dn_receive(&l,frame,26);
    if (!caller) {
        assert(dn_poll(&l,frame)==26);
        dn_sent(&l);
    }
}

// A busy link can run out of log space, but must never trigger a bank erase
// when the port has asked to do that work between encounters.
static void between_links(void)
{
    reset();
    assert(dn_prepare(&s));
    for (unsigned i=0; i<50; i++) {
        make(i,hour+1);
        assert(dn_import_item(&s,env,sizeof env)==1);
        assert(dn_import_item(&s,rcpt,53)==1);
    }
    assert(DN_BANK-s.tail==112);
    hello(false,true,hour);
    assert(dn_poll(&l,frame)==1 && frame[0]==9);
    dn_sent(&l);
    make(50,hour+1);
    frame[0]=6;
    memcpy(frame+1,env,sizeof env);
    dn_receive(&l,frame,1014);
    assert(dn_poll(&l,frame)==18 && frame[17]==0);
    dn_sent(&l);
    frame[0]=8;
    memcpy(frame+1,rcpt,53);
    dn_receive(&l,frame,54);
    assert(contains(rcpt,53)==53); // Smaller record still fits.
    make(51,hour+1);
    memcpy(frame+1,rcpt,53);
    dn_receive(&l,frame,54);
    assert(!contains(rcpt,53) && !s.fault && !d.erases[1]);
    dn_receive(&l,(byte[]){9},1);
    assert(l.complete && dn_prepare(&s) && d.erases[1]==1);
    assert(dn_admit(&s,7,env,sizeof env)==1);
    assert(dn_mount(&s,port(&d)) && contains(env,sizeof env)==1013);
    make(50,hour+1);
    assert(contains(rcpt,53)==53);
    s.tail=s.base+DN_BANK;
    d.cut=0;
    assert(!dn_prepare(&s) && s.fault);
    assert(dn_mount(&s,port(&d)) && contains(rcpt,53)==53);
}

// A dense bank can have less than one encounter free even after a copy.
static void dense_bank(void)
{
    reset();
    for (unsigned i=0; i<DN_SLOTS; i++) {
        make(i,hour+4);
        dn_entry e;
        bool body=i<DN_CAP;
        assert(dn_item(body ? env : rcpt,body ? sizeof env : sizeof rcpt,&e));
        if (i>=DN_CAP+DN_RECEIPTS) e.len=16;
        assert(dn_save(&s,i,DN_NONE,DN_NONE,&e,e.len==16 ? e.id : body ? env : rcpt));
    }
    assert(s.tail==DN_IMAGE && DN_BANK-s.tail<DN_ROOM*sizeof s.record);
    assert(dn_prepare(&s) && s.generation==1);
    for (unsigned i=1; i<=4; i++) {
        make(DN_SLOTS+i,hour+4);
        dn_entry e;
        assert(dn_item(env,sizeof env,&e));
        assert(dn_save(&s,0,DN_NONE,DN_NONE,&e,env));
        if (i==4) {
            // Interrupt publication of the early copy, then retry from the old bank.
            d.cut=DN_BANK+DN_IMAGE-1;
            assert(!dn_prepare(&s) && s.fault);
            d.cut=-1;
            assert(dn_mount(&s,port(&d)) && s.generation==1);
            assert(contains(env,sizeof env)==sizeof env);
            cuts++;
        }
        assert(dn_prepare(&s) && s.generation==(i==4 ? 2u : 1u));
    }
    assert(dn_prepare(&s) && s.generation==2);
    assert(dn_mount(&s,port(&d)) && contains(env,sizeof env)==sizeof env);
}

static void clocks(void)
{
    reset();
    make(1,hour+1);
    assert(dn_admit(&s,1,env,sizeof env)==1);
    for (unsigned i=0; i<10; i++) {
        hello(true,false,i%2 ? 0 : UINT32_MAX);
        assert(!l.count && dn_hour(&s)==hour && contains(env,sizeof env)==1013);
    }
    d.wall=0;
    assert(!dn_start(&l,&s,true,false,7));
    dn_expire(&s);
    assert(contains(env,sizeof env)==1013);
    // A cold mount has neither an anchor nor the previous high-water mark.
    assert(dn_mount(&s,port(&d)) && !dn_start(&l,&s,false,false,7));
    assert(!dn_admit(&s,1,rcpt,53));
    make(2,hour+1);
    assert(!dn_admit(&s,1,env,sizeof env));
    make(1,hour+1);
    dn_expire(&s);
    assert(contains(env,sizeof env)==1013);
    d.wall=(uint64_t)(hour+1)*3600000;
    dn_expire(&s);
    assert(!contains(env,sizeof env));
    d.no_rng=true;
    assert(!dn_start(&l,&s,false,false,7));
    reset();
    assert(dn_start(&l,&s,false,false,7));
    d.now+=8000;
    dn_tick(&l);
    assert(l.status==DN_TIMEOUT);
    hello(true,true,hour);
    d.now+=20000;
    dn_tick(&l);
    assert(l.status==DN_TIMEOUT);
    hello(false,true,hour);
    frame[0]=8;
    memcpy(frame+1,rcpt,53);
    for (unsigned i=0; i<9; i++) {
        assert(l.status==DN_ACTIVE);
        d.now+=10000;
        dn_receive(&l,frame,54);
    }
    assert(l.status==DN_TIMEOUT);
    hello(false,true,hour);
    assert(dn_poll(&l,frame)==1 && frame[0]==9);
    dn_receive(&l,frame,1);
    assert(!l.complete);
    dn_sent(&l);
    assert(l.complete && l.status==DN_ACTIVE);
    d.now+=5000;
    dn_tick(&l);
    assert(l.status==DN_DONE);
}

static void long_list(void)
{
    reset();
    for (unsigned over=0; over<=1; over++) {
        hello(false,false,hour);
        byte sk[]={2,0,0,0,0,1};
        dn_receive(&l,sk,sizeof sk);
        assert(dn_poll(&l,frame)==2);
        dn_sent(&l);
        for (unsigned at=0; at<100000+over;) {
            unsigned n=100000+over-at;
            if (n>255) n=255;
            frame[0]=4;
            frame[1]=at+n==100000+over;
            for (unsigned i=0; i<n; i++) put32(frame+2+4*i,at++);
            dn_receive(&l,frame,2+4*n);
        }
        if (over) { assert(l.status==DN_ERROR); continue; }
        size_t bytes=0;
        do {
            size_t n=dn_poll(&l,frame);
            assert(n>2 && frame[0]==5 && (frame[1] || n==1024));
            for (unsigned i=2; i<n; i++) assert(frame[i]==255);
            bytes+=n-2;
            dn_sent(&l);
        } while (!frame[1]);
        assert(bytes==12500);
    }
}

static void list_hits(void)
{
    reset();
    // Both tokens of a receipt suppress requests. Force a collision, hits
    // across a MISSING boundary and padding after the last requested bit.
    const unsigned hits[]={0,0,8175,8176,50000,99996};
    for (unsigned i=0; i<3; i++) {
        make(i,hour+1);
        assert(dn_admit(&s,1,rcpt,53)==1);
    }
    hello(false,false,hour);
    assert(l.count==6);
    for (unsigned i=0; i<l.count; i++) l.tokens[i].token=hits[i];
    dn_receive(&l,(byte[]){2,0,0,0,0,1},6);
    assert(dn_poll(&l,frame)==2);
    dn_sent(&l);
    const unsigned total=99997;
    for (unsigned at=0; at<total;) {
        unsigned n=total-at<255 ? total-at : 255;
        frame[0]=4;
        frame[1]=at+n==total;
        for (unsigned i=0; i<n; i++) put32(frame+2+4*i,at++);
        dn_receive(&l,frame,2+4*n);
    }
    unsigned at=0;
    do {
        size_t n=dn_poll(&l,frame);
        assert(n>2 && frame[0]==5);
        for (unsigned i=2; i<n; i++) for (unsigned b=128; b; b>>=1,at++) {
            bool want=at<total;
            for (unsigned j=0; j<6; j++) if (hits[j]==at) want=false;
            assert(!!(frame[i]&b)==want);
        }
        dn_sent(&l);
    } while (!frame[1]);
    assert(at==100000);
    assert(sizeof l<=4096); // Small profile stays independent of the remote limit.
}

static void withdraw(void)
{
    reset();
    make(1,hour+1);
    assert(dn_admit(&s,1,env,sizeof env)==1);
    hello(true,false,hour);
    assert(dn_poll(&l,frame)==6);
    dn_sent(&l);
    byte diff[]={3,128}, missing[]={5,1,128};
    dn_receive(&l,diff,sizeof diff);
    assert(dn_poll(&l,frame)==6);
    dn_sent(&l);
    dn_receive(&l,missing,sizeof missing);
    frame[0]=8;
    memcpy(frame+1,rcpt,53);
    dn_receive(&l,frame,54);
    assert(dn_poll(&l,frame)==1 && frame[0]==9);
    reset();
    hello(false,true,hour);
    for (unsigned i=0; i<257; i++) {
        frame[0]=8;
        memcpy(frame+1,rcpt,53);
        dn_receive(&l,frame,54);
        assert((l.status==DN_ERROR)==(i==256));
    }
}

static void delayed_write(void)
{
    reset();
    hello(true,true,hour);
    assert(dn_poll(&l,frame)==1 && frame[0]==9);
    dn_sent(&l);
    make(44,hour+1);
    frame[0]=6;
    memcpy(frame+1,env,sizeof env);
    dn_receive(&l,frame,1014);
    assert(dn_poll(&l,frame)==18 && frame[0]==7 && frame[17]==1);
    // The peer has the last reply, but its GATT write response is still due.
    byte done=9;
    dn_receive(&l,&done,1);
    assert(!l.complete && l.status==DN_ACTIVE);
    dn_sent(&l);
    assert(l.complete && l.status==DN_DONE);
    assert(dn_mount(&s,port(&d)) && contains(env,sizeof env)==1013);
}

static void peer_room(void)
{
    reset();
    const unsigned rooms[]={0,255,256,257,65535};
    for (unsigned i=0; i<sizeof rooms/sizeof *rooms; i++) {
        assert(dn_start(&l,&s,false,false,7));
        memcpy(frame,l.hello,26);
        put16(frame+16,rooms[i]);
        dn_receive(&l,frame,26);
        assert(l.status==DN_ACTIVE && l.send_room==(rooms[i]>256 ? 256 : rooms[i]));
    }
}

// Hold every other field valid and check every length, including partial
// tokens and receipts, through a full twentieth receipt beyond the limit.
static void lengths(void)
{
    byte sample[1+20*53];
    for (unsigned n=0; n<=sizeof sample; n++) {
        memset(sample,0,sizeof sample);
        dn_entry e;
        sample[0]=DN_ENV;
        assert(dn_item(sample,n,&e)==(n==501 || n==1013));
        sample[0]=DN_RCPT;
        assert(dn_item(sample,n,&e)==(n==53));
        sample[0]=1; sample[1]=4;
        assert(dn_frame(sample,n)==(n>=26 && n<=64));
        sample[0]=2;
        for (sample[1]=0; sample[1]<=7; sample[1]++)
            assert(dn_frame(sample,n)==(n==2+(4u<<sample[1])));
        sample[0]=3;
        assert(dn_frame(sample,n)==(n>=2 && n<=17));
        sample[0]=4;
        for (unsigned i=0; i<256; i++) put32(sample+2+4*i,i);
        sample[1]=0;
        assert(dn_frame(sample,n)==(n==1022));
        sample[1]=1;
        assert(dn_frame(sample,n)==(n<=1022 && n%4==2));
        sample[1]=2;
        assert(dn_frame(sample,n)==(n>=6 && n<=1022 && n%4==2));
        sample[0]=5; sample[1]=0;
        assert(dn_frame(sample,n)==(n==1024));
        sample[1]=1;
        assert(dn_frame(sample,n)==(n>=2 && n<=1024));
        sample[0]=6; sample[1]=DN_ENV;
        assert(dn_frame(sample,n)==(n==502 || n==1014));
        sample[0]=7; sample[17]=2;
        assert(dn_frame(sample,n)==(n==18));
        sample[0]=8;
        for (unsigned i=1; i<sizeof sample; i+=53) sample[i]=DN_RCPT;
        assert(dn_frame(sample,n)==(n>=54 && n<=1008 && n%53==1));
        sample[0]=9;
        assert(dn_frame(sample,n)==(n==1));
    }
}

static void fragmentation(void)
{
    dn_joiner j={0};
    byte seq=0, value[512];
    for (unsigned i=0; i<1024; i++) frame[i]=(byte)i;
    size_t at=0;
    while (at<1024) {
        size_t n=dn_split(&seq,frame,1024,&at,2,value);
        assert(n==2 && dn_join(&j,value,n)==(at==1024 ? 1024 : 0));
    }
    assert(!memcmp(j.frame,frame,1024));
}

static void communicate(dn_store *other)
{
    static dn_link peer;
    dn_link *side[]={&l,&peer};
    dn_joiner incoming[2]={0};
    byte seq[2]={0}, value[DN_VALUE];
    assert(dn_start(&l,&s,true,false,3) && dn_start(&peer,other,false,false,4));
    for (unsigned k=0; k<256 && !l.complete; k++) {
        unsigned i=k%2;
        size_t n=dn_poll(side[i],frame), at=0;
        if (!n) continue;
        dn_joiner *j=&incoming[1-i];
        while (at<n) {
            size_t len=dn_split(&seq[i],frame,n,&at,i ? 514 : 20,value);
            assert(len>=2 && len<=(i ? 512u : 20u));
            int got=dn_join(j,value,len);
            assert(got==(at==n ? (int)n : 0));
            if (got) dn_receive(side[1-i],j->frame,got);
        }
        dn_sent(side[i]);
    }
    assert(l.status==DN_DONE && peer.complete && peer.status==DN_ACTIVE);
}

static void exchange(void)
{
    static dn_store other;
    reset();
    fresh(&snapshot);
    snapshot.seed=42;
    assert(dn_mount(&other,port(&snapshot)));
    for (unsigned i=0; i<20; i++) {
        make(i,hour+5);
        assert(dn_admit(i%2 ? &other : &s,1,env,sizeof env)==1);
        if (i<2) assert(dn_admit(i%2 ? &s : &other,2,rcpt,53)==1);
    }
    communicate(&other);
    for (unsigned k=0; k<2; k++) {
        assert(dn_mount(&s,port(k ? &snapshot : &d)));
        for (unsigned i=0; i<20; i++) {
            make(i,hour+5);
            assert(contains(env,sizeof env)==(i<2 ? 53u : 1013u));
        }
    }
}

// One more large record fits, but most of the bank is obsolete.
static void nearly_full(void)
{
    static dn_store sender;
    reset();
    assert(dn_prepare(&s));
    for (unsigned i=0; i<49; i++) {
        make(i,hour+5);
        assert(dn_admit(&s,1,env,sizeof env)==1 && dn_admit(&s,1,rcpt,53)==1);
        d.now+=60000;
        d.wall+=60000;
    }
    d.now+=600000;
    d.wall+=600000;
    dn_expire(&s);
    assert(DN_BANK-s.tail==1256 && dn_room(&s,3)==16);
    fresh(&snapshot);
    snapshot.seed=42;
    assert(dn_mount(&sender,port(&snapshot)));
    for (unsigned i=0; i<16; i++) {
        make(100+i,hour+5);
        assert(dn_admit(&sender,1,env,sizeof env)==1);
    }
    d.writes=d.changes=0;
    clock_t start=clock();
    assert(dn_prepare(&s));
    clock_t ready=clock();
    unsigned generation=s.generation;
    communicate(&sender);
    clock_t end=clock();
    assert(s.generation==generation && !s.fault);
    unsigned tries=s.tries;
    assert(dn_mount(&s,port(&d)));
    unsigned stored=0;
    for (unsigned i=0; i<16; i++) {
        make(100+i,hour+5);
        stored+=contains(env,sizeof env)==sizeof env;
    }
    for (unsigned i=0; i<49; i++) {
        make(i,hour+5);
        assert(contains(rcpt,53)==53);
    }
    printf("49 pairs: %u stored, %u refused, %u unsent, %u writes (%u bytes), "
           "%u bank erases, prepare %.3f ms, exchange %.3f ms (host CPU)\n",
           stored,tries-stored,16-tries,d.writes,d.changes-DN_BANK*d.erases[1],
           d.erases[1],1000.0*(ready-start)/CLOCKS_PER_SEC,1000.0*(end-ready)/CLOCKS_PER_SEC);
    assert(stored==16 && tries==16 && d.erases[1]==1 && d.writes==2*(49+1+16));
    assert(dn_prepare(&s) && s.generation==generation);
}

static void storage_damage(void)
{
    reset();
    make(1,hour+4);
    assert(dn_admit(&s,1,env,sizeof env)==1);
    d.flash[s.slots[0].offset+27]^=1;
    assert(!dn_load(&s,0,frame) && s.fault);
    assert(!dn_mount(&s,port(&d)));
    // Damaged length of a committed record, last in the log.
    reset();
    assert(dn_admit(&s,1,env,sizeof env)==1);
    uint32_t at=s.tail;
    assert(dn_admit(&s,1,rcpt,53)==1);
    d.flash[at+1]^=1;
    assert(!dn_mount(&s,port(&d)));
    // Programmed bytes further away than one interrupted write can reach.
    reset();
    d.flash[s.tail+2000]=0;
    assert(!dn_mount(&s,port(&d)));
    reset();
    d.flash[DN_BANK-1]=0;
    assert(!dn_mount(&s,port(&d)));
    // The peer must not take a failed write for a refusal.
    reset();
    hello(false,true,hour);
    frame[0]=6;
    memcpy(frame+1,env,sizeof env);
    d.cut=30;
    dn_receive(&l,frame,1014);
    d.cut=-1;
    assert(l.status==DN_ERROR && !dn_poll(&l,frame));
}

static void late(void)
{
    reset();
    hello(true,true,hour);
    assert(dn_poll(&l,frame)==1);
    d.now+=20000;
    dn_sent(&l);
    assert(l.status==DN_TIMEOUT);
    hello(true,true,hour);
    d.wall=0;
    assert(!dn_poll(&l,frame) && l.status==DN_ERROR);
    dn_joiner j={0};
    byte part[512]={0};
    assert(!dn_join(&j,part,512));
    part[0]=1;
    assert(!dn_join(&j,part,512));
    part[0]=2;
    assert(dn_join(&j,part,3)<0);
}

static bool inspect(void *arg, const byte *p, size_t n)
{
    (void)arg;
    dn_entry e;
    return dn_item(p,n,&e);
}

static void fuzz(uint32_t seed)
{
    reset();
    printf("Seed %u, 30000 inputs\n",seed);
    d.seed=seed;
    dn_joiner j={0};
    for (unsigned i=0; i<30000; i++) {
        size_t n=d.seed%sizeof raw;
        random_bytes(&d,raw,sizeof raw);
        raw[0]=1+i%9;
        dn_frame(raw,n);
        if (dn_join(&j,raw,n)<0) memset(&j,0,sizeof j);
        if (i%2 && n>=8) memcpy(raw,"DropNet4",8);
        dn_file(raw,n,inspect,NULL);
        hello(i%2,true,hour);
        if (i%3==0) {
            make(i,hour+1);
            raw[0]=6;
            memcpy(raw+1,env,sizeof env);
            n=1014;
        } else if (i%3==1) {
            raw[0]=8;
            raw[1]=DN_RCPT;
            n=54;
        }
        raw[d.seed%(n+1)]^=(byte)(d.seed>>16);
        dn_receive(&l,raw,n);
        while (dn_poll(&l,frame)) { assert(dn_frame(frame,frame[0]==7 ? 18 : 1)); dn_sent(&l); }
        d.now+=1000;
    }
}

static uint32_t dice(uint32_t n)
{
    byte x[4];
    random_bytes(&d,x,sizeof x);
    return get32(x)%n;
}

static void consistent(void)
{
    assert(l.n_acks<=4 && l.waiting+l.pending<=4 && l.queued<=9);
    assert(l.count<=sizeof l.tokens/sizeof *l.tokens && l.n_env<=DN_CAP &&
           l.n_rec<=sizeof l.receipts/sizeof *l.receipts);
    assert(s.tries<=DN_TRIES && s.learned<=DN_RATES);
    for (unsigned i=0; i<DN_SLOTS; i++) {
        dn_entry *e=&s.slots[i];
        if (!e->len) continue;
        assert(i<DN_CAP ? envelope(e->len) : e->len==(i<DN_CAP+DN_RECEIPTS ? 53 : 16));
        for (unsigned k=0; k<i; k++)
            assert(!s.slots[k].len || memcmp(s.slots[k].id,e->id,16));
    }
}

// Build a frame the current state accepts, then sometimes damage it.
static size_t plausible(void)
{
    size_t n=1;
    unsigned kind=l.state<10 && l.state ? l.state : 6+dice(4);
    random_bytes(&d,raw,sizeof raw);
    raw[0]=(byte)kind;
    if (kind==1) {
        memcpy(raw,l.hello,26);
        put16(raw+16,dice(65536));
        raw[15]=(byte)dice(33);
        raw[18]^=dice(4)!=0;
        n=26;
    } else if (kind==2) {
        raw[1]=(byte)dice(8);
        n=2+(4u<<raw[1]);
    } else if (kind==3) {
        n=1+((1u<<l.places)+7)/8;
        memset(raw+1,255,n-1);
        if (l.places<3) raw[1]=(byte)(0xff00u>>(1u<<l.places));
    } else if (kind==4) {
        unsigned count=dice(2) ? 255 : 1+dice(255);
        raw[1]=count==255 ? (byte)dice(3) : 1;
        uint32_t t=l.last_token;
        for (unsigned i=0; i<count; i++) {
            // Often name a token this side has, to reach the merge.
            uint32_t own=l.count ? l.tokens[dice(l.count)].token : 0;
            t=own>t && own-t<(1u<<27) ? own : t+1+dice(1u<<20);
            put32(raw+2+4*i,t);
        }
        n=2+4*count;
    } else if (kind==5) {
        unsigned left=(l.listed+7)/8-l.bitmap_at;
        n=left>1022 ? 1022 : left;
        raw[1]=n==left;
        if (raw[1] && l.listed%8 && n) raw[1+n]&=(byte)~(255u>>(l.listed%8));
        n+=2;
    } else if (kind==6 || kind==8) {
        make(dice(300),dn_hour(&s)+1+dice(191));
        n=kind==6 ? sizeof env : 53;
        memcpy(raw+1,kind==6 ? env : rcpt,n++);
    } else if (kind==7) {
        if (l.waiting) memcpy(raw+1,l.unanswered[dice(l.waiting)],16);
        raw[17]=(byte)dice(3);
        n=18;
    }
    if (!dice(12)) raw[dice((uint32_t)n)]^=(byte)(1u<<dice(8));
    if (!dice(40)) n=dice(sizeof raw);
    return n;
}

// One store lives through many hostile encounters, power cuts and restarts.
static void encounters(uint32_t seed, unsigned rounds)
{
    unsigned finished=0, transfers=0, failures=0;
    reset();
    d.seed=seed;
    for (unsigned k=0; k<rounds; k++) {
        assert(dn_start(&l,&s,dice(2),dice(2),dice(6)));
        for (unsigned i=0; i<80 && l.status==DN_ACTIVE; i++) {
            if (!dice(100)) d.cut=dice(3*1052);
            if (dice(2)) {
                size_t n=dn_poll(&l,frame);
                assert(!n || dn_frame(frame,n));
                if (dice(8)) dn_sent(&l);
            } else dn_receive(&l,raw,plausible());
            transfers+=l.state==0;
            consistent();
            d.now+=dice(dice(30) ? 200 : 15000);
        }
        finished+=l.complete;
        failures+=s.fault;
        d.now+=dice(120000);
        d.wall+=dice(1200000);
        d.cut=-1;
        dn_expire(&s);
        if (s.fault || !dice(8)) {
            assert(dn_mount(&s,port(&d)));
            dn_hour(&s);
            dn_expire(&s);
            consistent();
        }
    }
    printf("%u encounters, %u completed, %u storage failures, generation %u\n",
           rounds,finished,failures,s.generation);
    assert(finished && failures && transfers && s.generation>2);
}

// A damaged image mounts only when every item still loads or is refused.
static void damage(unsigned rounds)
{
    unsigned mounted=0;
    snapshot=d;
    for (unsigned k=0; k<rounds; k++) {
        d=snapshot;
        d.seed+=k*7919;
        for (unsigned i=0, n=1+dice(4); i<n; i++) {
            uint32_t at=dice(2) ? dice(DN_FLASH) : s.base+dice(s.tail-s.base);
            d.flash[at]=dice(2) ? (byte)dice(256) : d.flash[at]^(byte)(1u<<dice(8));
        }
        dn_store old=s;
        if (dn_mount(&s,port(&d))) {
            mounted++;
            for (unsigned i=0; i<DN_CAP+DN_RECEIPTS; i++)
                if (s.slots[i].len) assert(dn_load(&s,i,frame));
            make(1000+k,dn_hour(&s)+1);
            assert(dn_admit(&s,1,rcpt,53)<2);
            consistent();
        }
        s=old;
    }
    printf("%u damaged images, %u still usable\n",rounds,mounted);
}

int main(int argc, char **argv)
{
    radio_test();
    items();
    quotas();
    between_links();
    power();
    eviction_cuts();
    gc_cuts();
    clocks();
    long_list();
    list_hits();
    withdraw();
    delayed_write();
    storage_damage();
    late();
    peer_room();
    lengths();
    fragmentation();
    exchange();
    nearly_full();
    dense_bank();
    printf("Core tests passed, %u simulated cuts and commit boundaries\n",cuts);
    if (argc>1) {
        uint32_t seed=(uint32_t)strtoul(argv[1],NULL,10);
        fuzz(seed);
        encounters(seed,3000);
        damage(3000);
    }
}
