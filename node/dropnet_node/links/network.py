# SPDX-License-Identifier: GPL-3.0-or-later
"""TCP between computers of one local network, found with mDNS (protocol 4, section 9).

Nothing leaves the local network: this node listens on private and link-local addresses only, and calls
only such addresses, found with mDNS or written by the user. The optional `zeroconf` library does the
mDNS part and finds the interfaces; without it only the addresses written by the user are called.

Who calls whom: of two nodes that see each other, the one with the smaller instance name calls at once,
the other only if nothing has happened for some seconds. One link per address, so a call that crosses
another is refused, and random pauses decide who comes first the next time.
"""
import asyncio
import ipaddress
import random
import secrets
import socket
import time
from collections import OrderedDict
from contextlib import suppress
from pathlib import Path

from ..api import LinkKind, Outcome
from ..frames import MAX_FRAME_BYTES
from .pauses import ReconnectPause

SERVICE = '_dropnet._tcp.local.'
MAX_LINKS = 16
MAX_CALLS = 4
MAX_FOUND = 64
MAX_ADDRESSES = 4
FRAME_SECONDS = 20
CONNECT_SECONDS = 5
YIELD_SECONDS = 5
LOOK_SECONDS = 10

LOOPBACK = [ipaddress.ip_network(n) for n in ('127.0.0.0/8', '::1/128')]
LOCAL = [ipaddress.ip_network(n) for n in ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', '169.254.0.0/16',
                                           'fe80::/10', 'fc00::/7')]
# Tunnels lead elsewhere; the others only to programs of this same computer.
_NOT_LOCAL = ('tun', 'tap', 'wg', 'ppp', 'utun', 'tailscale', 'Tailscale', 'zt', 'docker', 'br-', 'veth', 'virbr', 'vnet')
_POINT_TO_POINT = 0x10


def _within(address, networks):
    ip = ipaddress.ip_address(address)
    return any(ip.version == n.version and ip in n for n in networks)


def parse_peer(text):
    """(address, port) of `192.168.1.5:4000` or `[fe80::1%2]:4000`; ValueError if it is not a local address."""
    host, colon, port = text.rpartition(':')
    if host.startswith('[') and host.endswith(']'):
        host = host[1:-1]
    elif ':' in host:
        raise ValueError('brackets')
    if not colon or not (port.isascii() and port.isdigit()) or not 1 <= int(port) <= 65535:
        raise ValueError('port')
    if not _within(host, LOCAL + LOOPBACK):
        raise ValueError('not a local address')
    return host, int(port)


def _tunnel(name):
    if name.startswith(_NOT_LOCAL):
        return True
    try:
        return bool(int(Path('/sys/class/net', name, 'flags').read_text(), 16) & _POINT_TO_POINT)
    except (OSError, ValueError):  # not Linux
        return False


def local_addresses():
    import ifaddr
    found = set()
    for adapter in ifaddr.get_adapters():
        if not _tunnel(adapter.nice_name):
            for ip in adapter.ips:
                host = ip.ip if ip.is_IPv4 else ip.ip[0] + (f'%{ip.ip[2]}' if ip.ip[2] else '')
                if _within(host, LOCAL):
                    found.add(host)
    return sorted(found)


def _key(address):
    return str(ipaddress.ip_address(address.partition('%')[0]))


async def _server(accept, address, port):
    host, _, scope = address.partition('%')
    v6 = ':' in host
    sock = socket.create_server((host, port, 0, int(scope or 0)) if v6 else (host, port),
                                family=socket.AF_INET6 if v6 else socket.AF_INET, backlog=MAX_LINKS)
    try:
        return await asyncio.start_server(accept, sock=sock, limit=2 * MAX_FRAME_BYTES), sock.getsockname()[1]
    except BaseException:
        sock.close()
        raise


class _Meeting:
    """Frames of one connection; `run` returns or raises when the connection is over."""

    def __init__(self, session, reader, writer):
        self.session, self.reader, self.writer = session, reader, writer
        self.sent = self.received = self.bytes = 0
        self._ready = asyncio.Event()

    async def _read(self):
        while self.session.closed is None:
            size = int.from_bytes(await self.reader.readexactly(2), 'big')
            if not 1 <= size <= MAX_FRAME_BYTES:
                raise ValueError('frame size')
            frame = await self.reader.readexactly(size)
            self.received += 1
            self.bytes += 2 + size
            self.session.received(frame)
            self._ready.set()
            await asyncio.sleep(0)  # a full buffer must not keep the loop busy
        await asyncio.Future()  # what is left to send decides the end

    async def _write(self):
        self.writer.transport.set_write_buffer_limits(0)  # drain() waits until the frame has left
        while True:
            if (frame := self.session.poll()) is not None:
                self.writer.write(len(frame).to_bytes(2, 'big') + frame)
                async with asyncio.timeout(FRAME_SECONDS):
                    await self.writer.drain()
                self.sent += 1
                self.bytes += 2 + len(frame)
                await asyncio.sleep(0)
            elif self.session.closed is not None:
                return
            else:
                self._ready.clear()
                await self._ready.wait()

    async def _clock(self):
        while True:
            await asyncio.sleep(1)
            self.session.tick()
            self._ready.set()

    async def run(self):
        self.session.start()
        tasks = [asyncio.create_task(c) for c in (self._write(), self._read(), self._clock())]
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)


class _Found:
    """A neighbour announced with mDNS, or written by the user."""

    def __init__(self, name, addresses, port, wait):
        self.name, self.addresses, self.port, self.wait = name, addresses, port, wait
        self.since = time.monotonic()


class NetworkLink:
    """Await start/stop on the node loop. Forward Change.OFFER to offer_changed().

    on_event takes one address-free report line. `peers` are pairs of parse_peer. `loopback` stays inside
    this computer, for tests.
    """

    def __init__(self, node, on_event=None, *, port=0, peers=(), loopback=False):
        self.node, self.on_event, self.loopback = node, on_event, loopback
        self.state = 'off'
        self.port = port
        self.name = ''
        self._peers = [_Found(f'{host} {number}', [host], number, 0) for host, number in peers]
        self._tasks = []
        self._servers = {}
        self._mdns = None
        self._found = {}
        self._resolving = set()
        self._active = {}
        self._calls = set()
        self._labels = OrderedDict()
        self._pauses = ReconnectPause()
        self._revision = 0
        self._since = time.monotonic()

    def offer_changed(self):
        self._revision += 1

    def _label(self, key):
        label = self._labels.pop(key, None) or secrets.token_hex(16)
        self._labels[key] = label
        if len(self._labels) > 256:
            self._labels.popitem(last=False)
        return label

    def _emit(self, text):
        if self.on_event:
            with suppress(Exception):
                self.on_event(f'+{time.monotonic() - self._since:.1f} s net {text}')

    def _state(self, state):
        if self.state != state:
            self.state = state
            self._emit(state)
        self._started.set()

    async def start(self):
        if not self._tasks:
            self._started = asyncio.Event()
            self._tasks = [asyncio.create_task(self._look()), asyncio.create_task(self._call())]
        await self._started.wait()

    async def stop(self):
        if not self._tasks:
            return
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks = []
        for server in self._servers.values():
            server.close()
        self._servers.clear()
        meetings = [*self._calls, *self._active.values()]
        for task in meetings:
            task.cancel()
        await asyncio.gather(*meetings, self._silence(), return_exceptions=True)
        self._state('off')
        self._pauses = ReconnectPause()
        self._labels.clear()

    # Listening and mDNS

    async def _look(self):
        try:
            import ifaddr  # noqa: F401
            import zeroconf.asyncio  # noqa: F401
        except ImportError:
            self._state('unsupported')
            return
        announced = None
        while True:
            try:
                addresses = await self._listen(['127.0.0.1'] if self.loopback else local_addresses())
                if addresses != announced:  # a new network gets a new name
                    announced = None
                    await self._silence()
                    if addresses:
                        async with asyncio.timeout(15):
                            await self._announce(addresses)
                        announced = addresses
                self._state('on' if addresses else 'no_adapter')
            except Exception as error:
                self._state('denied' if isinstance(error, PermissionError) else 'unavailable')
            await asyncio.sleep(LOOK_SECONDS)

    async def _listen(self, addresses):
        """Listens on exactly these addresses, all with one port; returns those that work."""
        for address in set(self._servers) - set(addresses):
            self._servers.pop(address).close()
        denied = None
        for address in addresses:
            if address not in self._servers:
                try:
                    self._servers[address], self.port = await _server(self._accept, address, self.port)
                except PermissionError as error:
                    denied = error
                except OSError:  # not ready yet, or the port is taken there: tried again at the next look
                    pass
        if denied and not self._servers:
            raise denied
        return sorted(self._servers)

    async def _announce(self, addresses):
        from zeroconf.asyncio import AsyncServiceBrowser, AsyncServiceInfo, AsyncZeroconf
        plain = [a.partition('%')[0] for a in addresses]
        self._mdns = AsyncZeroconf(interfaces=plain)
        # The host name is random as well: that of the computer often tells whose it is.
        self.name = f'{secrets.token_hex(8)}.{SERVICE}'
        info = AsyncServiceInfo(SERVICE, self.name, port=self.port, parsed_addresses=plain, properties={'v': '4'},
                                server=f'{secrets.token_hex(8)}.local.')
        AsyncServiceBrowser(self._mdns.zeroconf, SERVICE, handlers=[self._seen])
        await (await self._mdns.async_register_service(info))

    async def _silence(self):
        self._found.clear()
        for task in self._resolving:
            task.cancel()
        if self._mdns is not None:
            with suppress(Exception):
                async with asyncio.timeout(3):
                    await self._mdns.async_close()
            self._mdns = None  # not reached when stop() interrupts this: it closes again

    def _seen(self, zeroconf, service_type, name, state_change):
        if state_change.name == 'Removed':
            self._found.pop(name, None)
        elif name != self.name and len(self._resolving) < MAX_FOUND:
            task = asyncio.get_running_loop().create_task(self._resolve(zeroconf, name))
            self._resolving.add(task)
            task.add_done_callback(self._resolving.discard)

    async def _resolve(self, zeroconf, name):
        from zeroconf.asyncio import AsyncServiceInfo
        with suppress(Exception):  # whatever a neighbour announces
            info = AsyncServiceInfo(SERVICE, name)
            for _ in range(3):
                if await info.async_request(zeroconf, 3000):
                    break
            if info.properties.get(b'v') != b'4':
                return
            # An announcement must not make this node talk to services of this computer or to Internet.
            addresses = [a for a in info.parsed_scoped_addresses() if _within(a, LOOPBACK if self.loopback else LOCAL)]
            if addresses and info.port >= 1024:
                self._found.pop(name, None)
                if len(self._found) >= MAX_FOUND:
                    del self._found[random.choice(list(self._found))]
                addresses.sort(key=lambda a: ':' in a)
                self._found[name] = _Found(name, addresses[:MAX_ADDRESSES], info.port,
                                           0 if self.name < name else YIELD_SECONDS)

    # Encounters

    def _busy(self, key):
        return key in self._active or len(self._active) >= MAX_LINKS

    def _due(self, found, now):
        # Asking about an earlier moment lets the other side come first after a pause, too.
        now -= found.wait
        keys = [_key(a) for a in found.addresses]
        return (now >= found.since and not any(self._busy(k) for k in keys)
                and not any(self._pauses.blocked(k, now, self._revision) for k in (found.name, *keys)))

    async def _call(self):
        while True:
            await asyncio.sleep(1)
            due = [f for f in (*self._peers, *self._found.values()) if self._due(f, time.monotonic())]
            random.shuffle(due)
            for found in due[:MAX_CALLS - len(self._calls)]:
                task = asyncio.create_task(self._reach(found))
                self._calls.add(task)
                task.add_done_callback(self._calls.discard)
                await asyncio.sleep(random.random() / 2)

    async def _reach(self, found):
        outcome = Outcome.FAILED
        for address in found.addresses:
            key = _key(address)
            if self._busy(key):
                return
            self._active[key] = asyncio.current_task()
            try:
                async with asyncio.timeout(CONNECT_SECONDS):
                    reader, writer = await asyncio.open_connection(address, found.port, limit=2 * MAX_FRAME_BYTES)
                outcome = await self._meet(key, reader, writer, True)
                break
            except (OSError, TimeoutError):
                self._emit('initiator unreachable')
            finally:
                del self._active[key]
        self._pause(found.name, outcome)

    async def _accept(self, reader, writer):
        try:
            address = writer.get_extra_info('peername')[0]
            key = _key(address)
            if _within(address, LOCAL + LOOPBACK) and not self._busy(key) and self._tasks:
                self._active[key] = asyncio.current_task()
                try:
                    await self._meet(key, reader, writer, False)
                finally:
                    del self._active[key]
        except asyncio.CancelledError:  # stop(); asyncio would report a cancelled handler as an error
            pass
        finally:
            writer.transport.abort()

    async def _meet(self, key, reader, writer, initiator):
        started, outcome = time.monotonic(), Outcome.FAILED
        meeting = session = None
        try:
            session = self.node.open(initiator, self._label(key), LinkKind.NETWORK)
            if session is not None:
                meeting = _Meeting(session, reader, writer)
                await meeting.run()
                async with asyncio.timeout(2):
                    writer.close()
                    await writer.wait_closed()
        except Exception:  # the connection broke or the neighbour does not speak the protocol
            pass
        finally:
            writer.transport.abort()
            if session is not None:
                with suppress(Exception):
                    outcome = session.end()
                self._emit(f'{"initiator" if initiator else "responder"} sent={meeting.sent} '
                           f'received={meeting.received} bytes={meeting.bytes} '
                           f'{time.monotonic() - started:.1f} s {outcome.value}')
            # Anybody can announce the address of somebody else: a call that fails counts against the
            # announcement only (see _reach), or it would keep this node away from a good neighbour.
            if not initiator or outcome != Outcome.FAILED:
                self._pause(key, outcome)
        return outcome

    def _pause(self, peer, outcome):
        self._pauses.record(peer, time.monotonic(), self._revision, outcome, secrets.randbelow(3000) / 1000)
