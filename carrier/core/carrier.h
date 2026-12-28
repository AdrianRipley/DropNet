// SPDX-License-Identifier: GPL-3.0-or-later
#ifndef DN_CARRIER_H
#define DN_CARRIER_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

// Choose one capacity for the whole program. One active encounter per store.
#ifndef DN_CAP
#define DN_CAP 32
#endif
#define DN_RECEIPTS (2 * DN_CAP)
#define DN_MEMORY (2 * DN_CAP)
#define DN_SLOTS (DN_CAP + DN_RECEIPTS + DN_MEMORY)
#define DN_SMALL (DN_CAP < 256)
#define DN_ROOM (DN_SMALL ? 16 : 64)
#define DN_TRIES (DN_SMALL ? 64 : 512)
#define DN_SHARED (DN_TRIES / 2)
#define DN_SHARE (DN_SMALL ? 4 : 8)
#define DN_RATES (2 * DN_TRIES)
#define DN_PAGE 4096u
// Two erase-aligned banks. Space for a full snapshot plus at least 25% log.
#define DN_IMAGE (32u + 1052u * DN_CAP + 92u * DN_RECEIPTS + 52u * DN_MEMORY)
#define DN_BANK (((DN_IMAGE + DN_IMAGE / 4 + DN_PAGE - 1) / DN_PAGE) * DN_PAGE)
#define DN_FLASH (2 * DN_BANK)
#define DN_MAX_LIST 100000u
#define DN_FRAME 1024
#define DN_VALUE 512
#define DN_ENV 0xd4
#define DN_RCPT 0xa4
#define DN_NONE UINT16_MAX
_Static_assert(DN_CAP >= 32 && DN_SLOTS < 32768, "unsupported capacity");

typedef uint8_t byte;
typedef struct {
    void *arg;
    bool (*random)(void *, byte *, size_t);
    uint64_t (*ticks_ms)(void *);     // Monotonic, including sleep.
    uint64_t (*utc_ms)(void *);       // Trusted local time only, zero if unset.
    bool (*read)(void *, uint32_t, byte *, size_t);
    bool (*write)(void *, uint32_t, const byte *, size_t); // Synchronous, aligned to 4.
    bool (*erase)(void *, uint32_t, size_t);               // Whole pages to 0xff.
} dn_port;

typedef struct {
    byte id[16];
    uint32_t expires, offset, born, giver;
    uint16_t len;                    // Empty, remembered, receipt or envelope.
    bool preferred, wanted;
} dn_entry;

typedef struct {
    uint64_t ms;
    uint32_t label;
    bool stored;
} dn_attempt;

typedef struct {
    dn_port port;
    dn_entry slots[DN_SLOTS];
    dn_attempt attempts[DN_TRIES];
    uint64_t receipts[DN_RATES], high;
    unsigned tries, learned;
    uint32_t generation, base, tail;
    bool fault, defer_compaction;
    _Alignas(4) byte record[1052];
} dn_store;

typedef struct { uint32_t token; uint16_t slot; bool shadow; } dn_token;
typedef struct { byte kind, status, id[16]; uint16_t slot; } dn_output;
typedef enum { DN_ACTIVE, DN_DONE, DN_TIMEOUT, DN_ERROR } dn_status;
typedef struct {
    dn_store *db;
    uint64_t start, active, complete_at;
    uint32_t hour, label, listed, limit, last_token, bitmap_at, cursor, matched;
    unsigned count, places, room, send_room, received, refused;
    unsigned n_acks, waiting, queued, pending, n_env, at_env, n_rec, at_rec;
    dn_status status;
    bool initiator, tcp, greeting, lister, peer_done, done, sending, complete, moved;
    byte state, hello[26], diff[16], unanswered[4][16];
    dn_output queue[9];             // Four offers, four replies, one DONE.
    dn_token tokens[DN_SLOTS + DN_CAP + DN_RECEIPTS];
    uint16_t envelopes[DN_CAP], receipts[DN_RECEIPTS<256 ? DN_RECEIPTS : 256];
#ifdef DN_FIXTURES
    bool deterministic;
    unsigned space;
#endif
} dn_link;

typedef struct { byte seq, frame[DN_FRAME]; size_t used; } dn_joiner;

bool dn_mount(dn_store *, dn_port);
// Optional after mount and between encounters. Compact here if necessary.
// Until the next mount, refuse records that do not fit instead of erasing.
bool dn_prepare(dn_store *);
uint32_t dn_hour(dn_store *);
bool dn_live(uint32_t expires, uint32_t hour);
void dn_expire(dn_store *);
bool dn_item(const byte *, size_t, dn_entry *);
unsigned dn_admit(dn_store *, uint32_t label, const byte *, size_t);
unsigned dn_import_item(dn_store *, const byte *, size_t);
bool dn_frame(const byte *, size_t);
bool dn_start(dn_link *, dn_store *, bool initiator, bool tcp, uint32_t label);
void dn_receive(dn_link *, const byte *, size_t);
size_t dn_poll(dn_link *, byte out[DN_FRAME]);
void dn_tick(dn_link *);
void dn_sent(dn_link *);            // Transport completed one whole outbound frame.
size_t dn_split(byte *seq, const byte *frame, size_t len, size_t *at,
                size_t value_max, byte out[DN_VALUE]);
int dn_join(dn_joiner *, const byte *, size_t); // -1 error, 0 partial, >0 frame size.
typedef bool (*dn_visit)(void *, const byte *, size_t);
bool dn_file(const byte *, size_t, dn_visit, void *);
#endif
