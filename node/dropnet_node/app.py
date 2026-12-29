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
from contextlib import ExitStack, suppress
from dataclasses import dataclass

from .api import Change, LinkKind
from .keys import locked, sync_folder
from .links.bluetooth import BluetoothLink
from .links.network import NetworkLink
from .node import ALWAYS_ON, PHONE, FolderInUse, Node, _erase_files
from .web import LinkStatus, serve

VERSION = '0.7.0.dev0'
SETTINGS, PAGE = 'program.json', 'page.json'
MAX_EVENTS = 200
RETRY_SECONDS = 30
CLOCK_RECHECK = 5
CLOCK_FLOOR = 1_798_416_000_000  # 2026-12-28 UTC, earliest plausible time for this version
WORKING = {'on', 'incoming_only', 'scan_only'}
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
    start: bool = False  # explicit carrier command or service
    scan_every_4s: bool = False


def _unique(pairs):
    values = dict(pairs)
    if len(values) != len(pairs):
        raise ValueError('duplicate setting')
    return values


def read_private(folder, name):
    """A small JSON object written by write_private, or {}."""
    try:
        with (folder / name).open('rb') as source:
            raw = source.read(65537)
        if len(raw) > 65536:
            return {}
        value = json.loads(raw.decode('utf-8'), object_pairs_hook=_unique)
    except (OSError, ValueError, RecursionError):
        return {}
    return value if isinstance(value, dict) else {}


def write_private(folder, name, value):
    temporary = folder / (name + '.tmp')
    temporary.unlink(missing_ok=True)
    fd = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as out:
            json.dump(value, out)
        os.replace(temporary, folder / name)
    finally:
        with suppress(OSError):
            temporary.unlink(missing_ok=True)


def erase(folder):
    """Everything of a folder that no program is using; FolderInUse otherwise."""
    with locked(folder):
        _erase_files(folder)
        for name in (SETTINGS, PAGE):
            (folder / name).unlink(missing_ok=True)
            (folder / (name + '.tmp')).unlink(missing_ok=True)
        sync_folder(folder)


def _system():
    system = platform.system()
    if system == 'Darwin':
        system, release = 'macOS', platform.mac_ver()[0]
    elif system in ('Linux', 'Windows'):
        release = platform.release()
    else:
        return 'unknown'
    major = release.partition('.')[0]
    return f'{system} {major}' if re.fullmatch('[0-9]{1,3}', major) else system


class Program:
    """The Host of the page. Creating it takes the folder; `run` or `close` gives it back."""

    version = VERSION
    on_warning = None

    def __init__(self, folder, options=Options()):
        self.folder, self.options = folder, options
        self._guard_clock = options.carrier and sys.platform == 'linux'
        # The program owns the folder even while erase replaces the node.
        with ExitStack() as ownership:
            ownership.enter_context(locked(folder))
            self.node = self._open()
            self._ownership = ownership.pop_all()
        try:
            self._setup()
        except BaseException:
            self.close()
            raise

    def _setup(self):
        settings = read_private(self.folder, SETTINGS)
        # Old versions wrote running=true even on first opening, without a choice.
        # Only a pause can be inferred from those files. Never infer consent from a browser cookie.
        saved = settings.get('running')
        chosen = settings.get('chosen')
        paused = saved is False and chosen is not False
        self.running = not paused and (self.options.start or (chosen is True and saved is True))
        self.welcome = not (paused or self.running)
        self.notices = [(name, licence) for module, name, licence in LIBRARIES if importlib.util.find_spec(module)]
        self.page = None
        with suppress(OSError):  # of a program that was killed
            (self.folder / PAGE).unlink(missing_ok=True)
        self._changing = asyncio.Lock()
        self._stop = asyncio.Event()
        self._due = asyncio.Event()
        self._failed = False
        self._begin()
        # Now, or a folder that only carries would not be known as such if the program does not get further.
        self._unsaved = {SETTINGS} if settings != self._contents(SETTINGS) else set()
        self._save()

    def _open(self):
        return Node(self.folder, carrier=self.options.carrier, limits=ALWAYS_ON if self.options.always_on else PHONE,
                    _locked=True, clock_floor=CLOCK_FLOOR if self._guard_clock else 0)

    def _begin(self):
        """What belongs to the present node."""
        self.privacy_warning = None
        self._since = time.monotonic()
        self._outage = 0
        self._down_since = None
        self.clock_waiting = self.node.clock_waiting
        self._events = deque(maxlen=MAX_EVENTS)
        self.node.on_change = self._changed
        options, self._links = self.options, {}
        if options.bluetooth:
            # A computer that is there for DropNet may switch its radio on; that of a person never by itself.
            self._links[LinkKind.BLUETOOTH] = BluetoothLink(self.node, self._event, power_on=options.always_on,
                                                            scan_every_4s=options.scan_every_4s,
                                                            on_privacy=self._privacy)
        if options.network:
            self._links[LinkKind.NETWORK] = NetworkLink(self.node, self._event, port=options.port,
                                                        peers=options.peers, loopback=options.loopback)

    def close(self):
        try:
            self.node.close()
        finally:
            self._ownership.close()

    def _changed(self, change):
        self._due.set()
        if change is Change.OFFER:
            for link in self._links.values():
                link.offer_changed()

    def _event(self, line):
        """Equal events in a row share a line, or a stranger who knocks without pause would push out all others."""
        self._measure_outage(time.monotonic())
        kind = _TIMES.sub('', line)
        if line.endswith(' failed'):
            kind = _COUNTS.sub(r'\1', kind)
        if self._events and self._events[-1][0] == kind:
            self._events[-1][2:] = self._events[-1][2] + 1, line.partition(' ')[0]
        else:
            self._events.append([kind, line, 1, ''])
        if self.page:
            self.page.changed()

    def _privacy(self, enabled):
        warning = None if enabled else 'banner.privacyOff' if enabled is False else 'banner.privacyUnknown'
        if warning != self.privacy_warning:
            self.privacy_warning = warning
            self._note(f'Bluetooth address privacy {enabled if enabled is not None else "unknown"}')
            if warning and self.on_warning:
                with suppress(Exception):
                    self.on_warning(warning)

    def _note(self, text):
        self._event(f'+{time.monotonic() - self._since:.1f} s app {text}')

    # Host

    def links(self):
        return [LinkStatus(kind, link.state) for kind, link in self._links.items()]

    async def _switch(self, on):
        on = on and not self.node.clock_waiting
        self._measure_outage(time.monotonic())
        results = await asyncio.gather(*(link.start() if on else link.stop() for link in self._links.values()),
                                       return_exceptions=True)
        self._measure_outage(time.monotonic())
        if not on:
            self.privacy_warning = None
        for kind, error in zip(self._links, results):  # one link never stops the rest
            if error:
                self._note(f'{kind.value} {"start" if on else "stop"} failed: {type(error).__name__}')

    async def set_running(self, on):
        async with self._changing:
            self.running, self.welcome = on, False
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
        return {'running': self.running, 'chosen': not self.welcome, 'carrier': self.options.carrier,
                'always_on': self.options.always_on}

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

    def _measure_outage(self, now):
        if self.running and not any(link.state in WORKING for link in self._links.values()):
            if self._down_since is None:
                self._down_since = now
            return self._outage + now - self._down_since
        if self._down_since is not None:
            self._outage += now - self._down_since
            self._down_since = None
        return self._outage

    def report(self):
        options = self.options
        now = time.monotonic()
        stats = self.node.overview()
        kind = ('carrier' if options.carrier else 'user') + (' always-on' if options.always_on else '')
        lines = [f'DropNet {VERSION} test report',
                 f'system: {_system()}',
                 f'node: {kind} {"on" if self.running else "off"}',
                 'links: ' + ' '.join(f'{s.kind.value}={s.state}' for s in self.links()),
                 f'elapsed={now - self._since:.1f} s outage={self._measure_outage(now):.1f} s '
                 f'clock_waiting={int(self.node.clock_waiting)}',
                 f'encounters_last_hour={stats.encounters} carried={stats.carried} '
                 f'waiting_or_travelling={stats.travelling} capacity={stats.capacity} bytes={stats.bytes}',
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
                _erase_files(self.folder)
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
            if self.clock_waiting != self.node.clock_waiting:
                async with self._changing:
                    self.clock_waiting = self.node.clock_waiting
                    self._note('waiting for clock' if self.clock_waiting else 'clock ready')
                    if not self.clock_waiting:
                        self._due.set()
                    await self._switch(self.running and not self._stop.is_set())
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
                interval = CLOCK_RECHECK if self._guard_clock else 60
                async with asyncio.timeout(min(max(due - now, .01), interval)):
                    await self._due.wait()
                    await asyncio.sleep(2)  # several changes, one call

    async def run(self, ready=lambda program: None):
        """Until quit(); True if it ended well. Calls `ready` once, when the page is there."""
        loop = asyncio.get_running_loop()
        previous = loop.get_exception_handler()
        loop.set_exception_handler(_unexpected)
        try:
            return await self._run(ready)
        finally:
            loop.set_exception_handler(previous)
            try:
                (self.folder / PAGE).unlink(missing_ok=True)
            finally:
                self.close()

    async def _run(self, ready):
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
