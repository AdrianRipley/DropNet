# SPDX-License-Identifier: GPL-3.0-or-later
"""The program around one node: links, upkeep, page and test report, all on one asyncio loop."""
import asyncio
import importlib.util
import json
import logging
import os
import platform
import re
import signal
import sys
import time
from collections import deque
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

from .api import Change, LinkKind
from .links.bluetooth import BluetoothLink
from .links.network import NetworkLink
from .node import ALWAYS_ON, PHONE, FolderInUse, Node
from .web import LinkStatus, serve

VERSION = '0.7.0.dev0'
SETTINGS, PAGE = 'program.json', 'page.json'
MAX_EVENTS = 200
RETRY_SECONDS = 30
LIBRARIES = [('bleak', 'bleak', 'MIT'), ('dbus_fast', 'dbus-fast', 'MIT'),
             ('zeroconf', 'zeroconf', 'LGPL-2.1-or-later'), ('ifaddr', 'ifaddr', 'MIT')]
_TIMES = re.compile(r'\+?\b\d+\.\d s\b')
_COUNTS = re.compile(r'\b(sent|received|bytes)=\d+')
log = logging.getLogger('dropnet')

__all__ = ['FolderInUse', 'Options', 'Program', 'erase', 'read_private']


@dataclass(frozen=True)
class Options:
    """`peers`, `port` and `loopback` are those of NetworkLink. Without a kind of link nothing tries it."""
    carrier: bool = False
    always_on: bool = False
    page: bool = True
    bluetooth: bool = True
    network: bool = True
    port: int = 0
    peers: tuple = ()
    loopback: bool = False


def read_private(folder, name):
    """A small JSON object written by write_private, or {}."""
    try:
        value = json.loads((folder / name).read_text('utf-8'))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def write_private(folder, name, value):
    temporary = folder / (name + '.tmp')
    temporary.unlink(missing_ok=True)
    with os.fdopen(os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), 'w', encoding='utf-8') as out:
        json.dump(value, out)
    os.replace(temporary, folder / name)


def erase(folder):
    """Everything of a folder that no program is using; FolderInUse otherwise."""
    Node.erase(folder)
    for name in (SETTINGS, PAGE):
        (folder / name).unlink(missing_ok=True)


def _device():
    for path in ('/sys/firmware/devicetree/base/model', '/sys/class/dmi/id/product_name'):
        with suppress(OSError, UnicodeDecodeError):
            if model := Path(path).read_text('utf-8').strip('\0 \n'):
                return ''.join(c if c.isprintable() else '?' for c in model[:80])
    return 'unknown'


class Program:
    """The Host of the page. Creating it takes the folder; `run` or `close` gives it back."""

    version = VERSION

    def __init__(self, folder, options=Options()):
        self.folder, self.options = folder, options
        self.node = self._open()
        settings = read_private(folder, SETTINGS)
        self.running = settings.get('running') is not False
        self.notices = [(name, licence) for module, name, licence in LIBRARIES if importlib.util.find_spec(module)]
        self.page = None
        with suppress(OSError):  # of a program that was killed
            (folder / PAGE).unlink(missing_ok=True)
        self._changing = asyncio.Lock()
        self._stop = asyncio.Event()
        self._due = asyncio.Event()
        self._failed = False
        self._begin()
        # Now, or a folder that only carries would not be known as such if the program does not get further.
        self._unsaved = {SETTINGS} if settings != self._contents(SETTINGS) else set()
        self._save()

    def _open(self):
        return Node(self.folder, carrier=self.options.carrier, limits=ALWAYS_ON if self.options.always_on else PHONE)

    def _begin(self):
        """What belongs to the present node."""
        self._since = time.monotonic()
        self._events = deque(maxlen=MAX_EVENTS)
        self.node.on_change = self._changed
        options, self._links = self.options, {}
        if options.bluetooth:
            # A computer that is there for DropNet may switch its radio on; that of a person never by itself.
            self._links[LinkKind.BLUETOOTH] = BluetoothLink(self.node, self._event, power_on=options.always_on)
        if options.network:
            self._links[LinkKind.NETWORK] = NetworkLink(self.node, self._event, port=options.port,
                                                        peers=options.peers, loopback=options.loopback)

    def close(self):
        self.node.close()

    def _changed(self, change):
        self._due.set()
        if change is Change.OFFER:
            for link in self._links.values():
                link.offer_changed()

    def _event(self, line):
        """Equal events in a row share a line, or a stranger who knocks without pause would push out all others."""
        kind = _TIMES.sub('', line)
        if line.endswith(' failed'):
            kind = _COUNTS.sub(r'\1', kind)
        if self._events and self._events[-1][0] == kind:
            self._events[-1][2:] = self._events[-1][2] + 1, line.partition(' ')[0]
        else:
            self._events.append([kind, line, 1, ''])
        if self.page:
            self.page.changed()

    def _note(self, text):
        self._event(f'+{time.monotonic() - self._since:.1f} s app {text}')

    # Host

    def links(self):
        return [LinkStatus(kind, link.state) for kind, link in self._links.items()]

    async def _switch(self, on):
        results = await asyncio.gather(*(link.start() if on else link.stop() for link in self._links.values()),
                                       return_exceptions=True)
        for kind, error in zip(self._links, results):  # one link never stops the rest
            if error:
                self._note(f'{kind.value} {"start" if on else "stop"} failed: {type(error).__name__}')

    async def set_running(self, on):
        async with self._changing:
            self.running = on
            await self._switch(on and not self._stop.is_set())
            self._note('on' if on else 'off')
            self._unsaved.add(SETTINGS)
            self._save()  # last: a full disk must not keep the links on
            if SETTINGS in self._unsaved:
                raise OSError('choice not saved yet')

    def _contents(self, name):
        if name == PAGE:
            page = self.page  # the secret is for the commands of the terminal, which never show it
            return {'port': page.port, 'secret': page.secret} if page else {'port': None}
        return {'running': self.running, 'carrier': self.options.carrier, 'always_on': self.options.always_on}

    def _save(self):
        """Writes the files that other commands need. Those that fail stay in `_unsaved` for the next time."""
        for name in sorted(self._unsaved):
            try:
                write_private(self.folder, name, self._contents(name))
                self._unsaved.discard(name)
            except OSError as error:  # a full disk, for example, can get better
                self._note(f'{name} not written: {type(error).__name__}')

    async def _keep_saving(self):
        while True:
            await asyncio.sleep(RETRY_SECONDS)
            self._save()

    def report(self):
        options = self.options
        kind = ('carrier' if options.carrier else 'user') + (' always-on' if options.always_on else '')
        lines = [f'DropNet {VERSION} test report', f'device: {_device()}',
                 f'system: {platform.system()} {platform.release()} {platform.machine()} '
                 f'python {platform.python_version()}',
                 f'node: {kind} {"on" if self.running else "off"}',
                 'links: ' + ' '.join(f'{s.kind.value}={s.state}' for s in self.links()),
                 'counters: ' + ' '.join(f'{name}={n}' for name, n in self.node.counters().items()),
                 'events:', *(line if n == 1 else f'{line} [x{n}, last {last} s]'
                                      for _, line, n, last in self._events)]
        return '\n'.join(lines) + '\n'

    async def erase(self):
        async with self._changing:
            await self._switch(False)
            # No await from here to the new node: the page reads `node` at any moment.
            self.node.on_change = None
            self.node.close()
            try:
                Node.erase(self.folder)
            finally:
                try:
                    self.node = self._open()
                except Exception:  # nothing works without a node
                    self._failed = True
                    self._stop.set()
                    raise
                self._begin()
                await self._switch(self.running and not self._stop.is_set())

    def quit(self):
        self._stop.set()

    # Life

    async def _upkeep(self):
        seen = due = 0
        while True:
            now = time.time()
            if self._due.is_set() or not seen <= now < due:
                try:
                    due = self.node.maintain() / 1000
                except Exception as error:  # a full disk, for example, can get better
                    self._note(f'upkeep failed: {type(error).__name__}')
                    due = now + 60
                self._due.clear()  # also what maintain itself has changed
            seen = now
            # At least one look a minute, because the clock can jump and the computer can sleep.
            with suppress(TimeoutError):
                async with asyncio.timeout(min(max(due - now, .01), 60)):
                    await self._due.wait()
                    await asyncio.sleep(2)  # several changes, one call

    async def run(self, ready=lambda program: None):
        """Until quit(); True if it ended well. Calls `ready` once, when the page is there."""
        loop = asyncio.get_running_loop()
        loop.set_exception_handler(_unexpected)
        tasks = [asyncio.create_task(self._upkeep())]
        try:
            if self.options.page:
                self.page = await serve(self)
            self._unsaved.add(PAGE)
            self._save()
            tasks.append(asyncio.create_task(self._keep_saving()))
            ready(self)
            async with self._changing:
                starting = asyncio.create_task(self._switch(self.running))
                stopping = asyncio.create_task(self._stop.wait())
                await asyncio.wait([starting, stopping], return_when=asyncio.FIRST_COMPLETED)
                stopping.cancel()
                starting.cancel()
                await asyncio.gather(starting, stopping, return_exceptions=True)
            await self._stop.wait()
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            async with self._changing:
                await self._switch(False)
            if self.page:
                await self.page.close()
            self._unsaved.discard(PAGE)
            self._save()
            try:
                (self.folder / PAGE).unlink(missing_ok=True)
            finally:
                self.close()
        return not self._failed


def _unexpected(loop, context):
    """Messages and tracebacks could hold addresses or texts."""
    error = context.get('exception')
    log.error('unexpected: %s', type(error).__name__ if error else 'event loop')


def stop_on_signals(program):
    """Ctrl+C, SIGTERM and a closed terminal end the program with order; a second Ctrl+C at once."""
    loop = asyncio.get_running_loop()

    def stop(number, frame=None):
        signal.signal(signal.SIGINT, signal.SIG_DFL)
        loop.call_soon_threadsafe(program.quit)

    names = ('SIGINT', 'SIGTERM', 'SIGBREAK') if sys.platform == 'win32' else ('SIGINT', 'SIGTERM', 'SIGHUP')
    for number in (getattr(signal, name) for name in names):
        if signal.getsignal(number) is not signal.SIG_IGN:  # started with nohup
            signal.signal(number, stop)
