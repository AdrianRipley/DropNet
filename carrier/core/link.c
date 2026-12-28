// SPDX-License-Identifier: GPL-3.0-or-later
#include "internal.h"

// Receive states use the frame kind. A send state blocks premature replies.
enum { TRANSFER, HELLO, SKETCH, DIFF, LIST, MISSING, DATA, ACK, RECEIPTS, DONE,
       SEND_SKETCH, SEND_DIFF, SEND_LIST, SEND_MISSING };

static void fail(dn_link *l) { l->status=DN_ERROR; }
static byte tag(const dn_entry *e) { return e->len==53 ? DN_RCPT : DN_ENV; }
static unsigned bytes(unsigned n) { return (n+7)/8; }
static bool bit(const byte *p, unsigned i) { return (p[i/8] & (128u>>(i%8)))!=0; }
static void mark(byte *p, unsigned i) { p[i/8]|=(byte)(128u>>(i%8)); }
static bool exact(const byte *p, unsigned n, unsigned bits)
{
    return n==bytes(bits) && (!(bits%8) || !(p[n-1] & (255u>>(bits%8))));
}

static bool less(dn_link *l, dn_token a, dn_token b)
{
    if (a.token!=b.token) return a.token<b.token;
    return memcmp(l->db->slots[a.slot].id,l->db->slots[b.slot].id,16)<0;
}

static void down(dn_link *l, unsigned i, unsigned end)
{
    dn_token *v=l->tokens, x=v[i];
    while (2*i+1<end) {
        unsigned j=2*i+1;
        if (j+1<end && less(l,v[j],v[j+1])) j++;
        if (!less(l,x,v[j])) break;
        v[i]=v[j];
        i=j;
    }
    v[i]=x;
}

// Heap sort has a fixed stack bound. Sort initially with all tokens zero for
// the digest, then by salted token for streaming LIST comparisons.
static void sort(dn_link *l)
{
    for (unsigned i=l->count/2; i; i--) down(l,i-1,l->count);
    for (unsigned i=l->count; i>1; i--) {
        dn_token top=l->tokens[0];
        l->tokens[0]=l->tokens[i-1];
        l->tokens[i-1]=top;
        down(l,0,i-1);
    }
}

static void digest(dn_link *l, const byte *nonce, byte *out)
{
    sha h;
    begin(&h,"DropNet/inv/4");
    feed(&h,nonce,8);
    for (unsigned i=0; i<l->count; i++) {
        dn_entry *e=&l->db->slots[l->tokens[i].slot];
        byte kind=tag(e);
        feed(&h,&kind,1);
        feed(&h,e->id,16);
    }
    finish(&h,out,8);
}

bool dn_start(dn_link *l, dn_store *s, bool initiator, bool tcp, uint32_t label)
{
    memset(l,0,sizeof *l);
    l->db=s;
    l->start=l->active=ticks(s);
    l->hour=dn_hour(s);
    l->state=HELLO;
    l->tcp=tcp;
    l->limit=tcp ? DN_MAX_LIST : 10240;
    l->greeting=l->initiator=initiator;
    l->label=label;
    l->room=dn_room(s,label);
    byte *p=l->hello;
    if (s->fault || l->hour==UINT32_MAX || !s->port.random(s->port.arg,p+3,8)) {
        fail(l);
        return false;
    }
    dn_expire(s);
    for (unsigned i=0; i<DN_SLOTS; i++) {
        dn_entry *e=&s->slots[i];
        e->wanted=false;
        if (e->len && dn_live(e->expires,l->hour))
            l->tokens[l->count++]=(dn_token){.slot=(uint16_t)i};
    }
    sort(l);
    p[0]=HELLO;
    p[1]=4;
    put32(p+11,l->hour);
    for (unsigned n=l->count; n; n>>=1) p[15]++;
    put16(p+16,l->room);
    digest(l,p+3,p+18);
    return true;
}

static uint32_t token(byte *input, byte kind, const byte *id)
{
    byte out[4];
    input[16]=kind;
    memcpy(input+17,id,16);
    hash("",input,33,out,4);
    return get32(out);
}

static void hello(dn_link *l, const byte *p)
{
    l->greeting=!l->initiator;
    l->send_room=get16(p+16);
    if (l->send_room>256) l->send_room=256;
    byte check[8];
    digest(l,p+3,check);
    if (!memcmp(check,p+18,8)) {
        l->state=TRANSFER;
        return;
    }
    l->lister=l->hello[15]<p[15] || (l->hello[15]==p[15] && l->initiator);
    sha h;
    byte input[33];
    begin(&h,"DropNet/link/4");
    feed(&h,(l->initiator ? l->hello : p)+3,8);
    feed(&h,(l->initiator ? p : l->hello)+3,8);
    finish(&h,input,16);
    unsigned count=0;
    for (unsigned i=0; i<l->count; i++) {
        uint16_t slot=l->tokens[i].slot;
        dn_entry *e=&l->db->slots[slot];
        if (!dn_live(e->expires,get32(p+11))) continue;
        l->tokens[count++]=(dn_token){token(input,tag(e),e->id),slot,false};
    }
    l->count=count;
    if (l->lister) {
        while (l->places<7 && count>(16u<<l->places)) l->places++;
        l->state=SEND_SKETCH;
    } else {
        // Merge a second stream for receipt/envelope suppression. The remote
        // LIST itself is never buffered. Even collisions use the same path.
        for (unsigned i=0; i<count; i++) {
            uint16_t slot=l->tokens[i].slot;
            dn_entry *e=&l->db->slots[slot];
            if (e->len==16) continue; // No body to withdraw on a receipt match.
            byte other=tag(e)==DN_ENV ? DN_RCPT : DN_ENV;
            l->tokens[l->count++]=(dn_token){token(input,other,e->id),slot,true};
        }
        l->state=SKETCH;
    }
    sort(l);
}

static unsigned place(dn_link *l, uint32_t t)
{
    return l->places ? t>>(32-l->places) : 0;
}

static unsigned sketch(dn_link *l, byte *out)
{
    unsigned n=4u<<l->places;
    memset(out,0,n);
    for (unsigned i=0; i<l->count; i++) {
        dn_token x=l->tokens[i];
        if (x.shadow) continue;
        byte *p=out+4*place(l,x.token);
        put32(p,get32(p)^x.token);
    }
    return n;
}

static void on_sketch(dn_link *l, const byte *p)
{
    byte own[512];
    l->places=p[1];
    sketch(l,own);
    for (unsigned i=0; i<(1u<<l->places); i++)
        if (memcmp(own+4*i,p+2+4*i,4)) mark(l->diff,i);
    for (unsigned i=0; i<l->count; i++) {
        dn_token x=l->tokens[i];
        if (!x.shadow) l->db->slots[x.slot].wanted=bit(l->diff,place(l,x.token));
    }
    l->state=SEND_DIFF;
}

static void on_diff(dn_link *l, const byte *p, unsigned n)
{
    if (!exact(p+1,n-1,1u<<l->places)) { fail(l); return; }
    unsigned count=0;
    for (unsigned i=0; i<l->count; i++) {
        dn_token x=l->tokens[i];
        if (bit(p+1,place(l,x.token))) l->tokens[count++]=x;
    }
    l->count=count;
    l->state=SEND_LIST;
}

static size_t listing(dn_link *l, byte *p)
{
    unsigned n=2;
    p[0]=LIST;
    while (l->cursor<l->count && n<1022 && l->listed<l->limit) {
        uint32_t t=l->tokens[l->cursor++].token;
        put32(p+n,t);
        n+=4;
        l->listed++;
        while (l->cursor<l->count && l->tokens[l->cursor].token==t) l->cursor++;
    }
    p[1]=l->cursor==l->count ? 1 :
         (l->listed==l->limit || ticks(l->db)-l->start>=30000 ? 2 : 0);
    if (p[1]) l->state=MISSING;
    return n;
}

static void offers(dn_link *l)
{
    for (unsigned i=0; i<l->count; i++) {
        dn_token x=l->tokens[i];
        dn_entry *e=&l->db->slots[x.slot];
        if (x.shadow || !e->wanted) continue;
        if (envelope(e->len)) l->envelopes[l->n_env++]=x.slot;
        else if (e->len==53 && l->n_rec<sizeof l->receipts/sizeof *l->receipts)
            l->receipts[l->n_rec++]=x.slot;
    }
    unsigned pick=l->n_env<l->send_room ? l->n_env : l->send_room;
    for (unsigned i=0; i<pick; i++) {
        unsigned j=i;
#ifdef DN_FIXTURES
        if (l->deterministic) {
            for (unsigned k=i+1; k<l->n_env; k++)
                if (memcmp(l->db->slots[l->envelopes[k]].id,
                           l->db->slots[l->envelopes[j]].id,16)<0) j=k;
        } else
#endif
        {
            uint32_t r, range=l->n_env-i;
            do {
                if (!l->db->port.random(l->db->port.arg,(byte *)&r,sizeof r)) {
                    fail(l);
                    return;
                }
            } while (r<(0u-range)%range);
            j+=r%range;
        }
        uint16_t tmp=l->envelopes[j];
        l->envelopes[j]=l->envelopes[i];
        l->envelopes[i]=tmp;
    }
    l->n_env=pick;
}

static void on_list(dn_link *l, const byte *p, unsigned n)
{
    if ((l->listed && (n==2 || get32(p+2)<=l->last_token)) ||
        l->listed+(n-2)/4>DN_MAX_LIST) { fail(l); return; }
    for (unsigned i=2; i<n; i+=4) {
        uint32_t t=l->last_token=get32(p+i);
        bool known=false;
        while (l->cursor<l->count && l->tokens[l->cursor].token<=t) {
            dn_token x=l->tokens[l->cursor++];
            if (x.token!=t) continue;
            dn_entry *e=&l->db->slots[x.slot];
            if (!x.shadow || tag(e)==DN_RCPT) known=true;
            if (!x.shadow || tag(e)==DN_ENV) e->wanted=false;
        }
        // Each hit consumes at least one local token. Reuse its key space
        // for sorted hit positions. Offers need only the slot and shadow.
        if (known) l->tokens[l->matched++].token=l->listed;
        l->listed++;
    }
    if (!p[1]) return;
    if (p[1]==2) {
        for (unsigned i=l->cursor; i<l->count; i++)
            if (!l->tokens[i].shadow) l->db->slots[l->tokens[i].slot].wanted=false;
    }
    l->cursor=0;
    l->state=SEND_MISSING;
    offers(l);
}

static void on_missing(dn_link *l, const byte *p, unsigned n)
{
    unsigned size=bytes(l->listed), end=l->bitmap_at+n-2;
    if ((l->listed && n==2) || end>size || (!p[1] && end==size) ||
        (p[1] && !exact(p+2,n-2,l->listed-8*l->bitmap_at))) { fail(l); return; }
    // Apply each bit to every local item sharing the listed token.
    for (unsigned i=0; i<(n-2)*8 && l->matched<l->cursor; i++) {
        uint32_t t=l->tokens[l->matched].token;
        do {
            l->db->slots[l->tokens[l->matched++].slot].wanted=bit(p+2,i);
        } while (l->matched<l->cursor && l->tokens[l->matched].token==t);
    }
    l->bitmap_at=end;
    if (!p[1]) return;
    l->state=TRANSFER;
    offers(l);
}

static size_t missing(dn_link *l, byte *p)
{
    unsigned left=bytes(l->listed)-l->bitmap_at, n=left>1022 ? 1022 : left;
    p[0]=MISSING;
    p[1]=n==left;
    memset(p+2,255,n);
    while (l->cursor<l->matched && l->tokens[l->cursor].token<8*(l->bitmap_at+n)) {
        unsigned i=l->tokens[l->cursor++].token;
        p[2+i/8-l->bitmap_at]&=(byte)~(128u>>(i%8));
    }
    if (p[1] && l->listed%8) p[1+n]&=(byte)(255u<<(8-l->listed%8));
    l->bitmap_at+=n;
    if (p[1]) l->state=TRANSFER;
    return n+2;
}

static void pump(dn_link *l)
{
    if (l->state!=TRANSFER || l->status!=DN_ACTIVE) return;
    while (l->at_env<l->n_env && l->waiting+l->pending<4) {
        uint16_t slot=l->envelopes[l->at_env++];
        if (!l->db->slots[slot].wanted) continue;
        l->queue[l->queued++]=(dn_output){.kind=DATA,.slot=slot};
        l->pending++;
    }
    if (!l->done && !l->pending && !l->waiting) {
        l->queue[l->queued++]=(dn_output){.kind=DONE};
        l->done=true;
    }
}

static void transfer(dn_link *l, const byte *p, unsigned n)
{
    if (l->peer_done && p[0]!=ACK) { fail(l); return; }
    switch (p[0]) {
    case DATA: {
        if (!l->room || l->n_acks==4) { fail(l); return; }
        l->room--;
        dn_output *ack=&l->queue[l->queued++];
        ack->kind=ACK;
#ifdef DN_FIXTURES
        if (l->deterministic && !l->space) {
            dn_entry e;
            dn_item(p+1,n-1,&e);
            memcpy(ack->id,e.id,16);
            ack->status=0;
        } else
#endif
        ack->status=(byte)dn_take(l->db,l->label,p+1,n-1,ack->id);
        if (ack->status==1) {
            l->moved=true;
#ifdef DN_FIXTURES
            if (l->deterministic) l->space--;
#endif
        }
        l->n_acks++;
        break;
    }
    case ACK: {
        unsigned i=0;
        while (i<l->waiting && memcmp(l->unanswered[i],p+1,16)) i++;
        if (i==l->waiting) { fail(l); return; }
        l->waiting--;
        if (i!=l->waiting) memcpy(l->unanswered[i],l->unanswered[l->waiting],16);
        l->refused=p[17] ? 0 : l->refused+1;
        if (l->refused>=4) l->at_env=l->n_env;
        if (p[17]==1) l->moved=true;
        break;
    }
    case RECEIPTS:
        l->received+=(n-1)/53;
        if (l->received>256) { fail(l); return; }
        for (unsigned i=1; i<n; i+=53)
            if (dn_admit(l->db,l->label,p+i,53)==1) l->moved=true;
        break;
    case DONE:
        if (l->n_acks) { fail(l); return; }
        l->peer_done=true;
        break;
    default: fail(l);
    }
}

static void completed(dn_link *l)
{
    if (l->done && l->peer_done && !l->queued && !l->sending &&
        !l->complete && l->status==DN_ACTIVE) {
        l->complete=true;
        l->complete_at=ticks(l->db);
        if (l->initiator) l->status=DN_DONE;
    }
}

void dn_receive(dn_link *l, const byte *p, size_t n)
{
    dn_tick(l);
    if (l->status!=DN_ACTIVE) return;
    if (!dn_frame(p,n) || l->greeting || (l->state && l->state!=p[0])) { fail(l); return; }
    l->active=ticks(l->db);
    switch (l->state) {
    case HELLO: hello(l,p); break;
    case SKETCH: on_sketch(l,p); break;
    case DIFF: on_diff(l,p,(unsigned)n); break;
    case LIST: on_list(l,p,(unsigned)n); break;
    case MISSING: on_missing(l,p,(unsigned)n); break;
    case TRANSFER: transfer(l,p,(unsigned)n); break;
    default: fail(l);
    }
    if (l->db->fault) fail(l); // Do not call a storage failure a refusal.
    pump(l);
    completed(l);
}

static size_t outgoing(dn_link *l, byte *p)
{
    dn_store *s=l->db;
    unsigned n=1;
    while (l->at_rec<l->n_rec && n<1+19*53) {
        unsigned i=l->receipts[l->at_rec++];
        dn_entry *e=&s->slots[i];
        if (!e->wanted || !dn_live(e->expires,dn_hour(s))) continue;
        if (!dn_load(s,i,p+n)) { fail(l); return 0; }
        n+=53;
    }
    if (n>1) {
        l->moved=true;
        p[0]=RECEIPTS;
        return n;
    }
    while (l->queued) {
        dn_output o=l->queue[0];
        memmove(l->queue,l->queue+1,--l->queued*sizeof o);
        p[0]=o.kind;
        if (o.kind==DONE) return 1;
        if (o.kind==ACK) {
            l->n_acks--;
            memcpy(p+1,o.id,16);
            p[17]=o.status;
            return 18;
        }
        dn_entry *e=&s->slots[o.slot];
        l->pending--;
        if (!e->wanted || !dn_live(e->expires,dn_hour(s))) { pump(l); continue; }
        if (!dn_load(s,o.slot,p+1)) { fail(l); return 0; }
        memcpy(l->unanswered[l->waiting++],e->id,16);
        return 1+e->len;
    }
    return 0;
}

static size_t next_frame(dn_link *l, byte p[DN_FRAME])
{
    if (l->greeting) {
        l->greeting=false;
        memcpy(p,l->hello,26);
        return 26;
    }
    switch (l->state) {
    case SEND_SKETCH:
        p[0]=SKETCH;
        p[1]=(byte)l->places;
        l->state=DIFF;
        return 2+sketch(l,p+2);
    case SEND_DIFF:
        p[0]=DIFF;
        memcpy(p+1,l->diff,bytes(1u<<l->places));
        l->state=LIST;
        return 1+bytes(1u<<l->places);
    case SEND_LIST: return listing(l,p);
    case SEND_MISSING: {
        size_t n=missing(l,p);
        pump(l);
        return n;
    }
    case TRANSFER: return outgoing(l,p);
    default: return 0;
    }
}

size_t dn_poll(dn_link *l, byte p[DN_FRAME])
{
    dn_tick(l);
    if (l->status!=DN_ACTIVE || l->sending) return 0;
    size_t n=next_frame(l,p);
    l->sending=n!=0;
    return n;
}

void dn_sent(dn_link *l)
{
    dn_tick(l); // A write that ends after the deadline does not extend it.
    if (l->status!=DN_ACTIVE || !l->sending) return;
    l->sending=false;
    l->active=ticks(l->db);
    completed(l);
}

void dn_tick(dn_link *l)
{
    if (l->status!=DN_ACTIVE) return;
    uint64_t now=ticks(l->db);
    if (l->complete) {
        if (now-l->complete_at>=5000) l->status=DN_DONE;
    } else if (now-l->start>=(l->tcp ? 300000u : 90000u) ||
               (l->state==HELLO && now-l->start>=8000) || now-l->active>=20000)
        l->status=DN_TIMEOUT;
    else if (dn_hour(l->db)==UINT32_MAX) fail(l); // The trusted clock was lost.
}
