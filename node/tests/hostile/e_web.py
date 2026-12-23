# SPDX-License-Identifier: GPL-3.0-or-later
"""The page against other sites, other programs of this computer and ruined files. Loopback only."""
import base64
import json
import os
import random
import socket
import sys
import time

import lib
from dropnet_node import cli, frames
from memory import fake_envelope

V = 47641
victim = lib.start('web', V, 'nomdns', 'always')
url = json.loads((victim.folder / 'page.json').read_text())['url']
port = int(url.split(':')[2].split('/')[0])
secret = url.split('#')[1]
own = f'127.0.0.1:{port}'
print('files', {f.name: oct(f.stat().st_mode & 0o777) for f in victim.folder.iterdir()},
      'folder', oct(victim.folder.stat().st_mode & 0o777))


def ask(method, target, headers, body=b'', wait=5):
    lines = [f'{method} {target} HTTP/1.1', *(f'{n}: {v}' for n, v in headers.items())]
    if body:
        lines.append(f'Content-Length: {len(body)}')
    with socket.create_connection(('127.0.0.1', port), timeout=wait) as sock:
        try:
            sock.sendall('\r\n'.join(lines).encode() + b'\r\n\r\n' + body)
            data = b''
            while chunk := sock.recv(65536):
                data += chunk
        except OSError as error:
            return type(error).__name__, {}, b''
    head, _, rest = data.partition(b'\r\n\r\n')
    lines = head.decode('latin-1').split('\r\n')
    return int(lines[0].split()[1]) if lines[0] else 0, dict(l.split(': ', 1) for l in lines[1:]), rest


JSON = {'Content-Type': 'application/json'}
status, headers, body = ask('POST', '/api/login', {'Host': own, 'Origin': f'http://{own}', **JSON},
                            json.dumps({'secret': secret}).encode())
base = json.loads(body)['base']
cookie = headers['Set-Cookie'].split(';')[0]
print('login', status, 'cookie attributes:', headers['Set-Cookie'].split(';', 1)[1].replace(base, '/s/<random>/'))
good = {'Host': own, 'Cookie': cookie}
cases = {
    'static, no cookie': ('GET', '/', {'Host': own}),
    'static, other Host': ('GET', '/', {'Host': f'evil.example:{port}'}),
    'static, Host localhost': ('GET', '/', {'Host': f'localhost:{port}'}),
    'state, good': ('GET', base + 'state', good),
    'state, no cookie': ('GET', base + 'state', {'Host': own}),
    'state, cookie but /api/': ('GET', '/api/state', good),
    'state, rebinding Host': ('GET', base + 'state', {**good, 'Host': f'evil.example:{port}'}),
    'state, Origin other port': ('GET', base + 'state', {**good, 'Origin': 'http://127.0.0.1:8000'}),
    'state, Origin null': ('GET', base + 'state', {**good, 'Origin': 'null'}),
    'state, Sec-Fetch-Site same-site': ('GET', base + 'state', {**good, 'Sec-Fetch-Site': 'same-site'}),
    'state, Sec-Fetch-Site cross-site': ('GET', base + 'state', {**good, 'Sec-Fetch-Site': 'cross-site'}),
    'export as image of another site, old browser (no Sec-Fetch, no Origin)': ('GET', base + 'export.dropnet', good),
    'events, cross-site': ('GET', base + 'events', {**good, 'Origin': 'http://evil.example'}),
    'post, no Origin': ('POST', base + 'receipts', {**good, **JSON}, b'{"on":true}'),
    'post, form type': ('POST', base + 'receipts', {**good, 'Origin': f'http://{own}',
                                                    'Content-Type': 'text/plain'}, b'{"on":true}'),
    'post, Origin other port': ('POST', base + 'receipts', {**good, **JSON, 'Origin': 'http://127.0.0.1:8000'}, b'{"on":true}'),
    'post, good': ('POST', base + 'receipts', {**good, **JSON, 'Origin': f'http://{own}'}, b'{"on":true}'),
    'login, wrong secret': ('POST', '/api/login', {'Host': own, 'Origin': f'http://{own}', **JSON}, b'{"secret":"x"}'),
    'login, same secret again': ('POST', '/api/login', {'Host': own, 'Origin': f'http://{own}', **JSON},
                                 json.dumps({'secret': secret}).encode()),
    'PUT': ('PUT', base + 'state', good),
    'chunked': ('POST', base + 'receipts', {**good, **JSON, 'Origin': f'http://{own}', 'Transfer-Encoding': 'chunked'}),
    'two Hosts': ('GET', base + 'state\r\nHost: x', good),
    'websocket upgrade': ('GET', base + 'events', {**good, 'Upgrade': 'websocket', 'Connection': 'Upgrade',
                                                   'Origin': 'http://evil.example', 'Sec-WebSocket-Key': 'x'}),
}
for name, case in cases.items():
    status, headers, body = ask(*case)
    print(f'  {status} {name}')
print('headers of the page:', {n: v for n, v in ask('GET', '/', {'Host': own})[1].items()
                               if n not in ('Content-Type', 'Content-Length', 'Connection')})

# Many silent connections from any program of this computer
began, held, results = time.monotonic(), [], []
while time.monotonic() - began < 25:
    held = [s for s in held if time.monotonic() - s[1] < 9.5]
    while len(held) < 40:
        try:
            held.append((socket.create_connection(('127.0.0.1', port), timeout=2), time.monotonic()))
        except OSError:
            break
    time.sleep(.5)
    try:
        cli.On(url).state()
        results.append(True)
    except cli.Stop as stop:
        results.append(False)
for sock, _ in held:
    sock.close()
m = lib.last(victim)
print(f'40 silent connections kept for 25 s: commands of the user answered {sum(results)}/{len(results)}; '
      f'web={m["web"]} fds={m["fds"]}')
time.sleep(12)
m = lib.last(victim)
print(f'12 s later: web={m["web"]} fds={m["fds"]} tasks={m["tasks"]}; user answered:', bool(cli.On(url).state()))

# Files
post = {**good, **JSON, 'Origin': f'http://{own}'}


def import_(data, wait=150):
    began = time.monotonic()
    status, _, body = ask('POST', base + 'import', post, json.dumps({'data': base64.b64encode(data).decode()}).encode(), wait)
    return status, body.decode()[:120], f'{time.monotonic() - began:.1f} s'


rng = random.Random(3)
hour = int(time.time()) // 3600
items = [fake_envelope(rng, rng.randbytes(16), hour + 48, 1013) for _ in range(31000)]
whole = frames.write_file(items)
print('ruined files:')
for name, data in {'empty': b'', 'magic only': frames.FILE_MAGIC, 'wrong magic': b'DropNet3' + whole[8:5000],
                   'cut in an item': whole[:5000], 'random': rng.randbytes(100000), 'zero sizes': frames.FILE_MAGIC + bytes(50000),
                   'one byte more than the limit': bytes(32 * 1024 * 1024 + 1)}.items():
    print(f'  {name}: {import_(data)}')
status, _, body = ask('POST', base + 'import', post, b'{"data":"' + b'!' * 1000 + b'"}')
print('  not base64:', status)
status, _, body = ask('POST', base + 'import', {**post, 'Content-Length': str(10**9)})
print('  declared 1 GB:', status)
m0 = lib.last(victim)
print(f'largest file ({len(whole) >> 20} MB, {len(items)} envelopes): {import_(whole)}')
time.sleep(1.5)
rows = [json.loads(line) for line in victim.out.read_text().splitlines()]
after = [r for r in rows if r['t'] >= m0['t']]
print(f'  rss before={m0["rss_kb"] >> 10} MB, highest seen={max(r["rss_kb"] for r in after) >> 10} MB, '
      f'now={after[-1]["rss_kb"] >> 10} MB; longest stop of the loop={max(r["lag_ms"] for r in after)} ms; '
      f'stored={after[-1]["counters"]["envelopes_stored"]}')
status, _, body = ask('GET', base + 'export.dropnet', good, wait=60)
print(f'  export: {status} {len(body) >> 20} MB')
print('exit', lib.stop(victim), 'stderr:', victim.err_path.read_text()[-300:])
print('page.json after exit:', (victim.folder / 'page.json').exists())
