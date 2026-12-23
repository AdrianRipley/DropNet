# SPDX-License-Identifier: GPL-3.0-or-later
"""False mDNS announcements, sent to the loopback interface only.

usage: d_mdns.py base | starve RATE SECONDS | fill RATE SECONDS | burst NAMES | reflect SECONDS
"""
import asyncio
import os
import secrets
import socket
import sys
import time

import lib
from zeroconf import DNSAddress, DNSOutgoing, DNSPointer, DNSService, DNSText
from zeroconf.const import _CLASS_IN, _FLAGS_AA, _FLAGS_QR_RESPONSE, _TYPE_A, _TYPE_PTR, _TYPE_SRV, _TYPE_TXT

SERVICE = os.environ['DN_SERVICE']
V, H = 47631, 47632
mode, *numbers = sys.argv[1:]
out = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
out.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton('127.0.0.1'))
out.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)
out.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_LOOP, 1)
out.bind(('127.0.0.1', 0))


def announce(names, full, ttl=4500):
    packet = DNSOutgoing(_FLAGS_QR_RESPONSE | _FLAGS_AA)
    for name in names:
        packet.add_answer_at_time(DNSPointer(SERVICE, _TYPE_PTR, _CLASS_IN, ttl, name), 0)
        if full:
            host = f'{secrets.token_hex(6)}.local.'
            packet.add_answer_at_time(DNSService(name, _TYPE_SRV, _CLASS_IN, ttl, 0, 0, 47999, host), 0)
            packet.add_answer_at_time(DNSText(name, _TYPE_TXT, _CLASS_IN, ttl, b'\x03v=4'), 0)
            packet.add_answer_at_time(DNSAddress(host, _TYPE_A, _CLASS_IN, ttl, socket.inet_aton('127.0.0.9')), 0)
    for data in packet.packets():
        out.sendto(data, ('224.0.0.251', 5353))


async def flood(rate, full):
    while True:
        announce([f'{secrets.token_hex(8)}.{SERVICE}' for _ in range(max(rate // 10, 1))], full)
        await asyncio.sleep(.1)


async def meet(seconds, attack=None):
    victim = lib.start('mdns-victim', V, 'always')
    task = asyncio.create_task(attack) if attack else None
    await asyncio.sleep(5)
    honest = lib.start('mdns-honest', H, 'always')
    began, first, most = time.monotonic(), None, {'found': 0, 'resolving': 0, 'calls': 0}
    while time.monotonic() - began < seconds and first is None:
        await asyncio.sleep(.5)
        m = lib.last(victim)
        for name in most:
            most[name] = max(most[name], m[name])
        if m['counters']['encounters_done']:
            first = time.monotonic() - began
    if task:
        task.cancel()
    m, h = lib.last(victim), lib.last(honest)
    print(f'{mode} {numbers}: first_complete_encounter={"never" if first is None else f"{first:.1f} s"} '
          f'victim most={most} honest found={h["found"]} resolving={h["resolving"]}')
    print('victim', lib.brief(m))
    print('exit', lib.stop(honest), lib.stop(victim), 'stderr', len(victim.err_path.read_text().splitlines()))


async def burst(names):
    victim = lib.start('mdns-burst', V, 'always')
    await asyncio.sleep(3)
    m0 = lib.last(victim)
    print('idle  ', lib.brief(m0, 'rss_kb', 'fds', 'tasks', 'cpu_s', 'found', 'resolving'))
    began = time.monotonic()
    for at in range(0, names, 20):
        announce([f'{secrets.token_hex(8)}.{SERVICE}' for _ in range(20)], False, 2**31 - 1)
        await asyncio.sleep(.005)
    spent = time.monotonic() - began
    for rest in (2, 20):
        await asyncio.sleep(rest)
        m = lib.last(victim)
        print(f'burst of {names} names in {spent:.1f} s, +{rest} s', lib.brief(m, 'rss_kb', 'fds', 'tasks', 'cpu_s', 'found', 'resolving', 'cache'),
              f'rss=+{(m["rss_kb"] - m0["rss_kb"]) // 1024} MB')
    import json
    print('worst_lag_ms', max(json.loads(line)['lag_ms'] for line in victim.out.read_text().splitlines()))
    print('exit', lib.stop(victim), 'stderr', len(victim.err_path.read_text().splitlines()))

async def reflect(seconds):
    got = []

    async def third_party(reader, writer):
        began = time.monotonic()
        data = await reader.read()  # never answers
        got.append((len(data), time.monotonic() - began))
        writer.close()

    server = await asyncio.start_server(third_party, '127.0.0.9', 47999)
    victim = lib.start('mdns-reflect', V, 'always')
    await asyncio.sleep(2)
    announce([f'{secrets.token_hex(8)}.{SERVICE}' for _ in range(64)], True, 2**31 - 1)  # once, then silence
    for at in range(seconds // 30):
        await asyncio.sleep(30)
        m = lib.last(victim)
        print(f'+{30 * (at + 1)} s after one burst of 64 names: found={m["found"]} connections to the third party={len(got)} '
              f'bytes each={sorted(set(n for n, _ in got))} held={max((s for _, s in got), default=0):.1f} s '
              f'node_links={m["node_links"]} broken={m["counters"]["encounters_broken"]} written={m["write_kb"]} kB')
    server.close()
    print('exit', lib.stop(victim))

if mode == 'reflect':
    asyncio.run(reflect(int(numbers[0])))
elif mode == 'base':
    asyncio.run(meet(30))
elif mode in ('starve', 'fill'):
    asyncio.run(meet(int(numbers[1]), flood(int(numbers[0]), mode == 'fill')))
else:
    asyncio.run(burst(int(numbers[0])))
