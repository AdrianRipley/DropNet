// SPDX-License-Identifier: GPL-3.0-or-later
#ifndef DN_TEST_RAM_H
#define DN_TEST_RAM_H
#include "internal.h"
#include <assert.h>

typedef struct {
    byte flash[DN_FLASH], nonce[8];
    uint64_t wall, now;
    uint32_t seed;
    int64_t cut;
    unsigned changes, writes, erases[2];
    bool no_rng;
} device;

static uint64_t elapsed(void *p) { return ((device *)p)->now; }
static uint64_t utc(void *p) { return ((device *)p)->wall; }

static bool random_bytes(void *arg, byte *dst, size_t n)
{
    device *d=arg;
    if (d->no_rng) return false;
    if (n==8 && d->nonce[0]+d->nonce[1]) memcpy(dst,d->nonce,8);
    else for (unsigned i=0; i<n; i++) {
        d->seed=1664525u*d->seed+1013904223u;
        dst[i]=(byte)(d->seed>>24);
    }
    return true;
}

static bool load(void *arg, uint32_t pos, byte *out, size_t n)
{
    device *d=arg;
    assert(pos+n<=DN_FLASH);
    memcpy(out,d->flash+pos,n);
    return true;
}

static bool change(device *d, uint32_t pos, const byte *data, size_t n)
{
    assert(pos+n<=DN_FLASH && !(pos%4) && !(n%4));
    size_t take=n;
    if (d->cut>=0 && (size_t)d->cut<n) take=(size_t)d->cut;
    if (d->cut>=0) d->cut-=(int64_t)take;
    d->changes+=(unsigned)take;
    if (data) {
        for (size_t i=0; i<take; i++) assert(d->flash[pos+i]==255);
        memcpy(d->flash+pos,data,take);
    } else memset(d->flash+pos,255,take);
    return take==n;
}

static bool save(void *arg, uint32_t pos, const byte *p, size_t n)
{
    ((device *)arg)->writes++;
    return change(arg,pos,p,n);
}

static bool erase(void *arg, uint32_t pos, size_t n)
{
    device *d=arg;
    assert(n==DN_BANK && pos%DN_BANK==0);
    d->erases[pos/DN_BANK]++;
    return change(d,pos,NULL,n);
}

static dn_port port(device *d)
{
    return (dn_port){d,random_bytes,elapsed,utc,load,save,erase};
}

static void fresh(device *d)
{
    memset(d,0,sizeof *d);
    memset(d->flash,255,sizeof d->flash);
    d->cut=-1;
    d->wall=494000ull*3600000;
}
#endif
