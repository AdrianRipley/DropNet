// SPDX-License-Identifier: GPL-3.0-or-later
#include "internal.h"

bool dn_item(const byte *raw, size_t n, dn_entry *e)
{
    byte input[53];
    if (envelope(n) && raw[0]==DN_ENV) {
        memcpy(input,raw,21);
        hash("",raw+21,n-21,input+21,32);
    } else if (n==53 && raw[0]==DN_RCPT) {
        // Recreate the exact committed header. A wrong secret closes another id.
        input[0]=DN_ENV;
        hash("DropNet/ack/4",raw+37,16,input+1,16);
        memcpy(input+17,raw+1,36);
    } else return false;
    *e=(dn_entry){.expires=get32(input+17), .len=(uint16_t)n};
    hash("DropNet/id/4",input,sizeof input,e->id,16);
    return true;
}

bool dn_frame(const byte *p, size_t n)
{
    if (!n || n>DN_FRAME) return false;
    switch (p[0]) {
    case 1: return n>=26 && n<=64 && p[1]==4 && p[15]<=32;
    case 2: return n>=2 && p[1]<=7 && n==2+(4u<<p[1]);
    case 3: return n>=2 && n<=17;
    case 4:
        if (n<2 || (n-2)%4 || p[1]>2 || (!p[1] && n!=1022) || (p[1]==2 && n==2))
            return false;
        for (size_t i=6; i<n; i+=4) if (get32(p+i)<=get32(p+i-4)) return false;
        return true;
    case 5: return n>=2 && p[1]<=1 && (p[1] || n==1024);
    case 6: return envelope(n-1) && p[1]==DN_ENV;
    case 7: return n==18 && p[17]<=2;
    case 8:
        if (n<54 || (n-1)%53) return false;
        for (size_t i=1; i<n; i+=53) if (p[i]!=DN_RCPT) return false;
        return true;
    case 9: return n==1;
    default: return false;
    }
}

size_t dn_split(byte *seq, const byte *frame, size_t len, size_t *at,
                size_t value_max, byte out[DN_VALUE])
{
    if (*at>=len || len>DN_FRAME || value_max<2) return 0;
    if (value_max>DN_VALUE) value_max=DN_VALUE;
    size_t take=len-*at;
    if (take>=value_max) take=value_max-1;
    memcpy(out+1,frame+*at,take);
    *at+=take;
    out[0]=*seq | (*at==len ? 128 : 0);
    *seq=(*seq+1)%128;
    return take+1;
}

int dn_join(dn_joiner *j, const byte *v, size_t n)
{
    if (n<2 || n>DN_VALUE || (v[0]&127)!=j->seq || n-1>DN_FRAME-j->used)
        return -1;
    j->seq=(j->seq+1)%128;
    memcpy(j->frame+j->used,v+1,n-1);
    j->used+=n-1;
    if (!(v[0]&128)) return j->used<DN_FRAME ? 0 : -1; // No room to continue.
    int len=(int)j->used;
    j->used=0;
    return len;
}

bool dn_file(const byte *data, size_t len, dn_visit visit, void *arg)
{
    if (len<8 || memcmp(data,"DropNet4",8)) return false;
    size_t at=8;
    for (unsigned i=0; at<len && i<100000; i++) {
        if (len-at<2) return false;
        unsigned n=get16(data+at);
        at+=2;
        if (!n || n>DN_FRAME || n>len-at) return false;
        if (envelope(n) || n==53) {
            if (data[at]!=(n==53 ? DN_RCPT : DN_ENV)) return false;
            if (!visit(arg,data+at,n)) break;
        }
        at+=n;
    }
    return true;
}
