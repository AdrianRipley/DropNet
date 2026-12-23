# SPDX-License-Identifier: GPL-3.0-or-later
"""Slow neighbours, ruined requests to the page, memory of the largest import, the unit text. Loopback only."""
import argparse
import asyncio
import base64
import json
import os
import random
import socket
import struct
import time
from pathlib import Path

import lib
from dropnet_node import cli, frames
from dropnet_node.frames import Hello
from memory import fake_envelope

V = 47661
rng = random.Random(5)
victim = lib.start('rest', V, 'nomdns', 'always')
url = json.loads((victim.folder / 'page.json').read_text())['url']
port = int(url.split(':')[2].split('/')[0])


async def held(source, first, every, byte=b'\x00'):
    reader, writer = await asyncio.open_connection('127.0.0.1', V, local_addr=(source, 0))
    began = time.monotonic()
    writer.write(first)

    async def trickle():
        while every:
            await asyncio.sleep(every)
            writer.write(byte)
    task = asyncio.create_task(trickle())
    with __import__('contextlib').suppress(OSError):
        await reader.read()
    task.cancel()
    writer.close()
    return round(time.monotonic() - began, 1)


async def slow():
    hello = Hello(os.urandom(8), int(time.time()) // 3600, 0, 64, os.urandom(8)).encode()
    hello = len(hello).to_bytes(2, 'big') + hello
    names = ['silent', 'one byte every 2 s', 'hello, then silent', 'hello, then one byte every 5 s']
    times = await asyncio.gather(held('127.0.0.2', b'', 0), held('127.0.0.3', b'', 2), held('127.0.0.4', hello, 0),
                                 held('127.0.0.5', hello, 5))
    print('seconds a neighbour keeps a place:', dict(zip(names, times)))

asyncio.run(slow())

m0 = lib.last(victim)
kinds = [b'', rng.randbytes(500), b'GET / HTTP/1.1\r\n' + b'X: ' + b'a' * 9000, b'GET / HTTP/1.1\r\nHost: x\r\n\r\n',
         f'POST /api/login HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nOrigin: http://127.0.0.1:{port}\r\n'
         f'Content-Type: application/json\r\nContent-Length: 200\r\n\r\n{{"secret'.encode(),
         f'POST /api/login HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nOrigin: http://127.0.0.1:{port}\r\n'
         f'Content-Type: application/json\r\nContent-Length: 30\r\n\r\n{{"secret":"\\ud800<b>name</b>"}}  '.encode(),
         b'GET /\x00 HTTP/1.1\r\n\r\n', 'GET /é HTTP/1.1\r\nHost: ì\r\n\r\n'.encode(),
         b'GET / HTTP/1.1\r\n' + b''.join(b'H%d: x\r\n' % n for n in range(60)) + b'\r\n']
began = time.monotonic()
for n in range(1000):
    with socket.socket() as sock:
        sock.connect(('127.0.0.1', port))
        sock.sendall(kinds[n % len(kinds)])
        if n % 4 == 0:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack('ii', 1, 0))
print(f'1000 ruined requests to the page in {time.monotonic() - began:.1f} s')
time.sleep(12)
m1 = lib.last(victim)
for name, m in (('before', m0), ('after ', m1)):
    print(' ', name, lib.brief(m, 'rss_kb', 'fds', 'tasks', 'web', 'cpu_s'))
print('  user still answered:', bool(cli.On(url).state()))

node = cli.On(url)
items = [fake_envelope(rng, rng.randbytes(16), int(time.time()) // 3600 + 48, 1013) for _ in range(31000)]
began = time.monotonic()
print('largest import through the page:', node.command('import', data=base64.b64encode(frames.write_file(items)).decode()),
      f'{time.monotonic() - began:.1f} s')
status = dict(l.split(':\t') for l in Path(f'/proc/{victim.pid}/status').read_text().splitlines() if ':\t' in l)
print('  highest memory of the program:', status['VmHWM'].strip(), '| before:', m1['rss_kb'], 'kB')
print('exit', lib.stop(victim), '| stderr lines:', victim.err_path.read_text().splitlines()[:5])

args = argparse.Namespace(carrier=True, always_on=True, no_page=False, no_bluetooth=False, no_network=False,
                          loopback=False, port=0, peer=[])
for folder in ('/data/drop net', '/data/a\nExecStartPost=/bin/touch /tmp/x', '/data/50%;$HOME'):
    line = [l for l in cli.unit_text(args, Path(folder)).splitlines() if 'Exec' in l]
    print('unit lines for folder', repr(folder), '->', [l[l.index('--folder'):] if '--folder' in l else l for l in line])
