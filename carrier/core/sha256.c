// SPDX-License-Identifier: GPL-3.0-or-later
// Original implementation of FIPS 180-4, sections 4 to 6. Only SHA-256.
#include "internal.h"

static uint32_t rotate(uint32_t x, unsigned n) { return x >> n | x << (32-n); }

static void compress(sha *s)
{
    static const uint32_t k[64] = {
        0x428a2f98,0x71374491,0xb5c0fbcf,0xe9b5dba5,0x3956c25b,0x59f111f1,0x923f82a4,0xab1c5ed5,
        0xd807aa98,0x12835b01,0x243185be,0x550c7dc3,0x72be5d74,0x80deb1fe,0x9bdc06a7,0xc19bf174,
        0xe49b69c1,0xefbe4786,0x0fc19dc6,0x240ca1cc,0x2de92c6f,0x4a7484aa,0x5cb0a9dc,0x76f988da,
        0x983e5152,0xa831c66d,0xb00327c8,0xbf597fc7,0xc6e00bf3,0xd5a79147,0x06ca6351,0x14292967,
        0x27b70a85,0x2e1b2138,0x4d2c6dfc,0x53380d13,0x650a7354,0x766a0abb,0x81c2c92e,0x92722c85,
        0xa2bfe8a1,0xa81a664b,0xc24b8b70,0xc76c51a3,0xd192e819,0xd6990624,0xf40e3585,0x106aa070,
        0x19a4c116,0x1e376c08,0x2748774c,0x34b0bcb5,0x391c0cb3,0x4ed8aa4a,0x5b9cca4f,0x682e6ff3,
        0x748f82ee,0x78a5636f,0x84c87814,0x8cc70208,0x90befffa,0xa4506ceb,0xbef9a3f7,0xc67178f2
    };
    uint32_t a=s->h[0], b=s->h[1], c=s->h[2], d=s->h[3];
    uint32_t e=s->h[4], f=s->h[5], g=s->h[6], h=s->h[7], w[64];
    for (unsigned i=0; i<64; i++) {
        if (i<16) w[i]=get32(s->block+4*i);
        else {
            uint32_t x=w[i-15], y=w[i-2];
            w[i]=w[i-16]+(rotate(x,7)^rotate(x,18)^(x>>3))
                 +w[i-7]+(rotate(y,17)^rotate(y,19)^(y>>10));
        }
        uint32_t t=h+(rotate(e,6)^rotate(e,11)^rotate(e,25))+((e&f)^(~e&g))+k[i]+w[i];
        uint32_t u=(rotate(a,2)^rotate(a,13)^rotate(a,22))+((a&b)^(a&c)^(b&c));
        h=g; g=f; f=e; e=d+t; d=c; c=b; b=a; a=t+u;
    }
    s->h[0]+=a; s->h[1]+=b; s->h[2]+=c; s->h[3]+=d;
    s->h[4]+=e; s->h[5]+=f; s->h[6]+=g; s->h[7]+=h;
}

void feed(sha *s, const void *input, size_t n)
{
    const byte *p=input;
    while (n) {
        size_t at=s->bytes%64, take=n<64-at ? n : 64-at;
        memcpy(s->block+at,p,take);
        s->bytes+=take;
        p+=take;
        n-=take;
        if (at+take==64) compress(s);
    }
}

void begin(sha *s, const char *label)
{
    *s=(sha){.h={0x6a09e667,0xbb67ae85,0x3c6ef372,0xa54ff53a,
                  0x510e527f,0x9b05688c,0x1f83d9ab,0x5be0cd19}};
    feed(s,label,strlen(label));
}

void finish(sha *s, byte *out, size_t n)
{
    uint64_t bits=s->bytes*8;
    static const byte pad[64]={0x80};
    byte size[8];
    put32(size,(uint32_t)(bits>>32));
    put32(size+4,(uint32_t)bits);
    feed(s,pad,64-(s->bytes+8)%64);
    feed(s,size,8);
    for (size_t i=0; i<n; i++) out[i]=(byte)(s->h[i/4]>>(24-8*(i%4)));
}

void hash(const char *label, const void *p, size_t len, byte *out, size_t n)
{
    sha s;
    begin(&s,label);
    feed(&s,p,len);
    finish(&s,out,n);
}
