# SPDX-License-Identifier: GPL-3.0-or-later
"""One real Program on loopback that writes its own measures twice a second.

usage: srv.py DATA_FOLDER METRICS_FILE PORT [always] [nomdns] [nopage] [peer=PORT]
The mDNS service name comes from DN_SERVICE, so that it never meets other programs of this computer.
"""
import asyncio
import json
import os
import sys
import time
from pathlib import Path

from dropnet_node import app
from dropnet_node.api import LinkKind
from dropnet_node.links import network

folder, out, port, *flags = sys.argv[1:]
network.SERVICE = os.environ.get('DN_SERVICE', '_dnrn4b._tcp.local.')
if 'nomdns' in flags:
    async def quiet(self, addresses):
        pass
    network.NetworkLink._announce = quiet
peers = tuple(('127.0.0.1', int(f[5:])) for f in flags if f.startswith('peer='))
options = app.Options(carrier=True, always_on='always' in flags, page='nopage' not in flags, bluetooth=False,
                      network=True, port=int(port), peers=peers, loopback=True)


def measures(program, lag):
    link = program._links[LinkKind.NETWORK]
    node = program.node
    page = program.page
    io = dict(line.split(': ') for line in Path('/proc/self/io').read_text().splitlines())
    stat = Path('/proc/self/stat').read_text().rsplit(')', 1)[1].split()
    return {
        't': round(time.monotonic(), 2),
        'rss_kb': int(Path('/proc/self/statm').read_text().split()[1]) * os.sysconf('SC_PAGE_SIZE') // 1024,
        'fds': len(os.listdir('/proc/self/fd')),
        'tasks': len(asyncio.all_tasks()),
        'cpu_s': (int(stat[11]) + int(stat[12])) / os.sysconf('SC_CLK_TCK'),
        'write_kb': int(io['write_bytes']) // 1024, 'syscw': int(io['syscw']),
        'lag_ms': round(lag * 1000),
        'state': link.state, 'active': len(link._active), 'calls': len(link._calls), 'found': len(link._found),
        'resolving': len(link._resolving), 'labels': len(link._labels), 'pauses': len(link._pauses._states),
        'node_links': len(node._links), 'node_full': len(node._links) >= node._limits.links,
        'counters': node.counters(), 'recent': node.overview().encounters, 'clock': node.overview().clock_suspect,
        'events': len(program._events),
        'web': [len(page._writers), len(page._tasks), len(page._streams)] if page else None,
        'cache': sum(len(v) for v in link._mdns.zeroconf.cache.cache.values()) if link._mdns else 0,
    }


async def main():
    program = app.Program(Path(folder), options)
    app.stop_on_signals(program)
    worst = 0.0

    async def watch():
        nonlocal worst
        last = time.monotonic()
        written = 0.0
        with open(out, 'a') as file:
            while True:
                await asyncio.sleep(.05)
                now = time.monotonic()
                worst = max(worst, now - last - .05)
                last = now
                if now - written >= .5:
                    written = now
                    file.write(json.dumps(measures(program, worst)) + '\n')
                    file.flush()
                    worst = 0.0

    watcher = asyncio.create_task(watch())
    try:
        await program.run()
    finally:
        watcher.cancel()

Path(folder).mkdir(mode=0o700, parents=True, exist_ok=True)
asyncio.run(main())
