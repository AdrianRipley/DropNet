# SPDX-License-Identifier: GPL-3.0-or-later
"""Run inside a systemd user unit: does the program still work, and what could it do if it were taken over?

usage: h_sandbox.py DATA_FOLDER ELSEWHERE_IN_HOME
Only this computer: loopback, the system D-Bus read-only, no packet to other machines.
"""
import asyncio
import ctypes
import json
import os
import socket
import sys
from pathlib import Path

from dropnet_node import app
from dropnet_node.api import LinkKind
from dropnet_node.links import network

network.SERVICE = os.environ.get('DN_SERVICE', '_dnrn4b._tcp.local.')
folder, elsewhere = Path(sys.argv[1]), Path(sys.argv[2])
out = {}


def tried(name, call):
    try:
        out[name] = call()
    except Exception as error:
        out[name] = f'refused ({type(error).__name__})'


async def bluez():
    from dbus_fast import BusType, Message
    from dbus_fast.aio import MessageBus
    bus = await MessageBus(bus_type=BusType.SYSTEM).connect()
    try:
        answer = await bus.call(Message(destination='org.freedesktop.DBus', path='/org/freedesktop/DBus',
                                        interface='org.freedesktop.DBus', member='NameHasOwner', signature='s',
                                        body=['org.bluez']))
        if not answer.body[0]:
            return 'system bus reached, BlueZ not running'
        objects = await bus.call(Message(destination='org.bluez', path='/', interface='org.freedesktop.DBus.ObjectManager',
                                         member='GetManagedObjects'))
        adapters = sum('org.bluez.Adapter1' in interfaces for interfaces in objects.body[0].values())
        return f'system bus and BlueZ answer, adapters={adapters}'
    finally:
        bus.disconnect()


async def main():
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    program = app.Program(folder, app.Options(carrier=True, bluetooth=False, loopback=True, port=47651))
    running = asyncio.create_task(program.run())
    await asyncio.sleep(5)
    link = program._links[LinkKind.NETWORK]
    out['program'] = f'network={link.state} mdns={"on" if link._mdns else "off"} page={"on" if program.page else "off"}'
    try:
        out['bluetooth via D-Bus'] = await asyncio.wait_for(bluez(), 10)
    except Exception as error:
        out['bluetooth via D-Bus'] = f'FAILED ({type(error).__name__})'

    # A listener of ours on another loopback address stands for "another machine".
    server = await asyncio.start_server(lambda r, w: w.close(), '127.0.0.2', 47652)

    async def reach():
        _, writer = await asyncio.wait_for(asyncio.open_connection('127.0.0.2', 47652), 3)
        writer.close()
        return 'allowed'
    try:
        out['connect to an address outside the allowed list (127.0.0.2)'] = await reach()
    except Exception as error:
        out['connect to an address outside the allowed list (127.0.0.2)'] = f'refused ({type(error).__name__})'
    server.close()
    program.quit()
    out['clean stop'] = await running

asyncio.run(main())
home = Path.home()
tried('list the home folder', lambda: f'{len(os.listdir(home))} entries')
tried('see ~/.ssh', lambda: 'visible' if (home / '.ssh').exists() else 'not there')
tried('write elsewhere in the home', lambda: (elsewhere / 'written-by-sandbox').write_text('x') and 'allowed')
tried('write in /tmp of everybody', lambda: f'allowed, {len(os.listdir("/tmp"))} entries seen')
tried('bluetooth socket', lambda: socket.socket(31, socket.SOCK_RAW, 1).close() or 'allowed')
tried('packet socket', lambda: socket.socket(socket.AF_PACKET, socket.SOCK_RAW).close() or 'allowed')
tried('new user namespace', lambda: 'allowed' if ctypes.CDLL(None, use_errno=True).unshare(0x10000000) == 0
      else f'refused (errno {ctypes.get_errno()})')
tried('open files limit', lambda: __import__('resource').getrlimit(7)[0])
tried('data files', lambda: {f.name: oct(f.stat().st_mode & 0o777) for f in folder.iterdir()})
status = dict(l.split(':\t') for l in Path('/proc/self/status').read_text().splitlines() if ':\t' in l)
out['NoNewPrivs/Seccomp'] = f'{status["NoNewPrivs"]}/{status["Seccomp"]}'
print(json.dumps(out, indent=1))
