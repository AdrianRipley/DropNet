# SPDX-License-Identifier: GPL-3.0-or-later
"""What ruined connections cost and what they leave behind. Loopback only.

usage: b_churn.py SECONDS_OF_CHURN RUINED_CONNECTIONS
"""
import asyncio
import os
import random
import socket
import struct
import sys
import time

import lib
from dropnet_node.frames import Hello

churn, ruined = int(sys.argv[1]), int(sys.argv[2])
V = 47621
HOUR = int(time.time()) // 3600
rng = random.Random(7)


def framed(frame):
    return len(frame).to_bytes(2, 'big') + frame


def hello(hour):
    return framed(Hello(os.urandom(8), hour, 0, 64, os.urandom(8)).encode())


def reset(sock):
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack('ii', 1, 0))


async def one(source, kind):
    try:
        reader, writer = await asyncio.open_connection('127.0.0.1', V, local_addr=(source, 0))
    except OSError:
        return
    try:
        sock = writer.get_extra_info('socket')
        if kind == 'reset':
            reset(sock)
        elif kind == 'random':
            writer.write(rng.randbytes(rng.randrange(1, 3000)))
        elif kind == 'oversize':
            writer.write(b'\xff\xff' + rng.randbytes(100))
        elif kind == 'zero':
            writer.write(b'\x00\x00')
        elif kind == 'half':
            writer.write(b'\x04\x00' + rng.randbytes(200))
        elif kind == 'hello+rubbish':
            writer.write(hello(HOUR + 5) + framed(rng.randbytes(rng.randrange(1, 1024))))
        elif kind == 'hello+reset':
            writer.write(hello(HOUR + 5))
            await writer.drain()
            await asyncio.sleep(.01)
            reset(sock)
        if kind not in ('reset', 'hello+reset'):
            await writer.drain()
            await asyncio.sleep(rng.random() / 50)
    except OSError:
        pass
    finally:
        writer.transport.abort() if kind.endswith('reset') else writer.close()


async def main():
    victim = lib.start('churn', V, 'nomdns', 'always')
    await asyncio.sleep(3)
    m0 = lib.last(victim)
    print('idle     ', lib.brief(m0))

    stop = time.monotonic() + churn
    made = 0

    async def worker():
        nonlocal made
        while time.monotonic() < stop:
            await one('127.0.0.2', 'plain')
            made += 1
    await asyncio.gather(*(worker() for _ in range(4)))
    await asyncio.sleep(1.5)
    m1 = lib.last(victim)
    sessions = m1['counters']['encounters_broken'] - m0['counters']['encounters_broken']
    print(f'churn {churn} s: connections={made} sessions={sessions} ({sessions / churn:.0f}/s) '
          f'cpu=+{m1["cpu_s"] - m0["cpu_s"]:.1f} s written=+{m1["write_kb"] - m0["write_kb"]} kB '
          f'write_calls=+{m1["syscw"] - m0["syscw"]}')
    print('after    ', lib.brief(m1))

    kinds = ['reset', 'random', 'oversize', 'zero', 'half', 'hello+rubbish', 'hello+reset']
    began = time.monotonic()
    for n in range(ruined):
        await one(f'127.0.0.{2 + n % 2}', kinds[n % len(kinds)])
    await asyncio.sleep(1.5)
    m2 = lib.last(victim)
    print(f'{ruined} ruined connections in {time.monotonic() - began:.1f} s from two addresses, wrong hour in hello: '
          f'clock_warning={m2["clock"]} recent_encounters={m2["recent"]}')
    print('after    ', lib.brief(m2))
    await asyncio.sleep(25)
    m3 = lib.last(victim)
    print('25 s rest', lib.brief(m3), 'worst_lag_ms', max(m['lag_ms'] for m in map(__import__('json').loads,
          victim.out.read_text().splitlines())))
    print('counters ', m3['counters'])
    print('exit', lib.stop(victim))
    text = victim.err_path.read_text()
    lines = text.splitlines()
    print(f'stderr lines={len(lines)}', sorted(set(lines))[:8])
    report_db = sum(f.stat().st_size for f in victim.folder.iterdir())
    print('data folder bytes', report_db, sorted(f.name for f in victim.folder.iterdir()))

asyncio.run(main())
