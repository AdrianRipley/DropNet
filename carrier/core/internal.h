// SPDX-License-Identifier: GPL-3.0-or-later
#ifndef DN_INTERNAL_H
#define DN_INTERNAL_H
#include "carrier.h"
#include <string.h>

static inline uint16_t get16(const byte *p) { return (uint16_t)(p[0] * 256u + p[1]); }
static inline uint32_t get32(const byte *p) { return ((uint32_t)get16(p) << 16) | get16(p+2); }
static inline void put16(byte *p, unsigned x) { p[0] = (byte)(x >> 8); p[1] = (byte)x; }
static inline void put32(byte *p, uint32_t x) { put16(p, x >> 16); put16(p+2, x); }
static inline uint64_t ticks(dn_store *s) { return s->port.ticks_ms(s->port.arg); }
static inline bool envelope(size_t n) { return n == 501 || n == 1013; }

typedef struct { uint32_t h[8]; uint64_t bytes; byte block[64]; } sha;
void begin(sha *, const char *label);
void feed(sha *, const void *, size_t);
void finish(sha *, byte *, size_t);
void hash(const char *label, const void *, size_t, byte *, size_t);
unsigned dn_room(dn_store *, uint32_t);
unsigned dn_take(dn_store *, uint32_t, const byte *, size_t, byte id[16]);
bool dn_load(dn_store *, unsigned, byte *);
bool dn_save(dn_store *, unsigned dst, unsigned remove, unsigned remember,
             const dn_entry *, const byte *);
#endif
