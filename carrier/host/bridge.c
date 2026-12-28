// SPDX-License-Identifier: GPL-3.0-or-later
// Host-only ABI for the loopback driver. All protocol and store decisions are C.
#define _POSIX_C_SOURCE 200809L
#include "internal.h"
#include <sys/random.h>
#include <time.h>
#include <unistd.h>
#include <sys/stat.h>
#include <fcntl.h>

static dn_store db;
static dn_link link_state;
static int fd;
static int64_t wall_shift, tick_shift;

static uint64_t clock_ms(clockid_t id)
{
    struct timespec t;
    if (clock_gettime(id,&t)) return 0;
    return (uint64_t)t.tv_sec*1000+(unsigned long)t.tv_nsec/1000000;
}
static uint64_t utc(void *arg) { (void)arg; return clock_ms(CLOCK_REALTIME)+wall_shift; }
static uint64_t elapsed(void *arg) { (void)arg; return clock_ms(CLOCK_MONOTONIC)+tick_shift; }
static bool random_bytes(void *arg, byte *p, size_t n)
{
    (void)arg;
    return getrandom(p,n,0)==(ssize_t)n;
}
static bool load(void *arg, uint32_t pos, byte *p, size_t n)
{
    (void)arg;
    return pread(fd,p,n,pos)==(ssize_t)n;
}
static bool save(void *arg, uint32_t pos, const byte *p, size_t n)
{
    (void)arg;
    return pwrite(fd,p,n,pos)==(ssize_t)n && fdatasync(fd)==0;
}
static bool erase(void *arg, uint32_t pos, size_t len)
{
    (void)arg;
    byte blank[DN_PAGE];
    memset(blank,0xff,sizeof blank);
    for (size_t i=0; i<len; i+=DN_PAGE)
        if (pwrite(fd,blank,DN_PAGE,pos+i)!=DN_PAGE) return false;
    return fdatasync(fd)==0;
}
int host_open(const char *path)
{
    fd=open(path,O_RDWR|O_CREAT|O_NOFOLLOW,0600);
    struct stat st;
    if (fd<0 || fstat(fd,&st)) return 0;
    if (!st.st_size) {
        if (!erase(NULL,0,DN_FLASH)) return 0;
    } else if (st.st_size!=DN_FLASH) return 0;
    return dn_mount(&db,(dn_port){NULL,random_bytes,elapsed,utc,load,save,erase});
}
void host_advance(int64_t ms, int both) { wall_shift+=ms; if (both) tick_shift+=ms; }
int host_start(int initiator)
{
    // The test transport only supports loopback. Reserve label zero for files.
    return dn_start(&link_state,&db,initiator,true,1);
}
int host_receive(const byte *p, unsigned n)
{
    dn_receive(&link_state,p,n);
    return link_state.status;
}
int host_poll(byte *p) { return (int)dn_poll(&link_state,p); }
void host_sent(void) { dn_sent(&link_state); }
int host_state(void) { dn_tick(&link_state); return link_state.status; }
int host_moved(void) { return link_state.moved; }
int host_complete(void) { return link_state.complete; }
int host_count(void)
{
    unsigned count=0;
    uint32_t hour=dn_hour(&db);
    for (unsigned i=0; i<DN_CAP; i++)
        count+=db.slots[i].len && dn_live(db.slots[i].expires,hour);
    return (int)count;
}
void host_maintain(void) { dn_expire(&db); }
int host_slots(void) { return DN_CAP+DN_RECEIPTS; }
int host_item(unsigned i, byte *p)
{
    if (i>=DN_CAP+DN_RECEIPTS) return 0;
    dn_entry *e=&db.slots[i];
    if (!e->len || !dn_live(e->expires,dn_hour(&db))) return 0;
    return dn_load(&db,i,p) ? e->len : -1;
}
static bool import_item(void *arg, const byte *p, size_t n)
{
    unsigned *counts=arg;
    counts[dn_import_item(&db,p,n)]++;
    return counts[1]<4096;
}
int host_import(const byte *p, unsigned n, unsigned *counts)
{
    dn_expire(&db);
    return dn_file(p,n,import_item,counts);
}
