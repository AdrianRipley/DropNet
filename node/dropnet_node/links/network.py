# SPDX-License-Identifier: GPL-3.0-or-later
"""TCP between computers of one local network, found with mDNS (protocol 4, section 9).

Nothing leaves the local network: this node listens on private and link-local addresses only. Of what
mDNS announces it calls only addresses inside the subnet of an interface it listens on, from the address
of that interface; addresses written by the user are called as they are. The optional `zeroconf` library
does the mDNS part and finds the interfaces; without it only the addresses written by the user are called.

Who calls whom: of two nodes that see each other, the one with the smaller instance name calls at once,
the other only if nothing has happened for some seconds. One link per address, so a call that crosses
another is refused, and random pauses decide who comes first the next time.

Anybody on the network can announce anything and connect from many addresses (ARCHITECTURE, section 10):
an announcement is forgotten when its calls fail or nobody confirms it, an address whose incoming link
failed waits before the next one, and a connection that stays mute gives its place to a new one.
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
MAX_RESOLVING = 16
MAX_QUEUE = 256
MAX_REFUSED = 1024
FRAME_SECONDS = 20
CONNECT_SECONDS = 5
YIELD_SECONDS = 5
LOOK_SECONDS = 10
MUTE_SECONDS = 2
FORGET_FAILURES = 3
FORGET_SECONDS = 600
CONFIRM_SECONDS = 480
ASK_SECONDS = 60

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
    """The addresses to listen on, each with the subnet of its interface."""
    import ifaddr
    found = {}
    for adapter in ifaddr.get_adapters():
        if not _tunnel(adapter.nice_name):
            for ip in adapter.ips:
                host, scope = (ip.ip, 0) if ip.is_IPv4 else (ip.ip[0], ip.ip[2])
                if _within(host, LOCAL):
                    host = str(ipaddress.ip_address(host))
                    subnet = ipaddress.ip_network(f'{host}/{ip.network_prefix}', strict=False)
                    found[host + (f'%{scope}' if scope else '')] = subnet
    return dict(sorted(found.items()))


def _source(address, subnets, own=()):
    """The listening address whose subnet holds this announced address, or None: it is not called."""
    try:
        key = _key(address)
        host, _, scope = key.partition('%')
        ip = ipaddress.ip_address(host)
    except ValueError:
        return None
    if not _within(ip, LOCAL + LOOPBACK):
        return None
    if not ip.is_loopback and (key in subnets or key in own):
        return None
    for local, subnet in subnets.items():
        if ip.version == subnet.version and ip in subnet and local.partition('%')[2] == scope:
            if ip.is_loopback != ipaddress.ip_address(local).is_loopback:
                continue
            if subnet.num_addresses > 2 and ip in (subnet.network_address, subnet.broadcast_address):
                return None
            return local
    return None


def _key(address):
    return str(ipaddress.ip_address(address))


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

    def __init__(self, session, reader, writer, place):
        self.session, self.reader, self.writer, self.place = session, reader, writer, place
        self.sent = self.received = self.bytes = 0
        self._ready = asyncio.Event()

    async def _read(self):
        while self.session.closed is None:
            size = int.from_bytes(await self.reader.readexactly(2), 'big')
            if not 1 <= size <= MAX_FRAME_BYTES:
                raise ValueError('frame size')
            frame = await self.reader.readexactly(size)
            if self.session.closed is not None:
                break
            self.received += 1
            self.bytes += 2 + size
            self.session.received(frame)
            if self.session.closed is None:  # the first frame a session takes is a valid HELLO
                self.place.greeted = True
            self._ready.set()
            await asyncio.sleep(0)  # a full buffer must not keep the loop busy
        if self.session.closed == 'done':
            await asyncio.Future()  # let the writer finish the last frame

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
            if self.session.closed not in (None, 'done'):
                return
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
    """A neighbour announced with mDNS, or written by the user. `addresses` are pairs: the address to call
    and the address of this node to call it from (None: the system chooses)."""

    def __init__(self, name, addresses, port, wait):
        self.name, self.addresses, self.port, self.wait = name, addresses, port, wait
        self.since = self.confirmed = time.monotonic()
        self.asked = 0.0
        self.failures = 0
        self.met = False


class _Place:
    """One connection that takes a place among the links."""

    def __init__(self, initiator):
        self.initiator, self.task, self.since = initiator, asyncio.current_task(), time.monotonic()
        self.greeted = False


class _Refusals:
    """Addresses whose incoming link failed, and until when no other is accepted from them."""

    def __init__(self):
        self._states = OrderedDict()

    def failed(self, address, now):
        streak = min(self._states.pop(address, (-1, 0))[0] + 1, 5)
        if len(self._states) >= MAX_REFUSED:
            over = next((a for a, (_, end) in self._states.items() if end <= now), next(iter(self._states)))
            del self._states[over]
        self._states[address] = streak, now + min(10 << streak, 300)

    def completed(self, address):
        self._states.pop(address, None)

    def blocked(self, address, now):
        return now < self._states.get(address, (0, 0))[1]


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
        self._peers = [_Found(f'{host} {number}', [(host, None)], number, 0) for host, number in peers]
        self._tasks = []
        self._servers = {}
        self._subnets = {}
        self._own = set()
        self._mdns = None
        self._listening = None
        self._visible = False
        self._found = {}
        self._queue = {}
        self._resolving = {}
        self._active = {}
        self._calls = set()
        self._labels = OrderedDict()
        self._pauses = ReconnectPause()
        self._refused = _Refusals()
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
        meetings = [*self._calls, *(place.task for place in self._active.values())]
        for task in meetings:
            task.cancel()
        await asyncio.gather(*meetings, self._silence(), return_exceptions=True)
        self._state('off')
        self._pauses = ReconnectPause()
        self._refused = _Refusals()
        self._labels.clear()

    # Listening and mDNS

    async def _look(self):
        try:
            import ifaddr  # noqa: F401
            import zeroconf.asyncio  # noqa: F401
        except ImportError:
            self._state('unsupported')
            return
        announced = failed = None
        while True:
            try:
                await self._listen({'127.0.0.1': LOOPBACK[0]} if self.loopback else local_addresses())
                subnets = dict(self._subnets)
                # A neighbour can call before the announcement is out: the link is on as soon as it listens.
                if subnets != failed:
                    self._state('on' if subnets else 'no_adapter')
                if subnets != announced:  # a new network gets a new name
                    announced, failed = None, subnets
                    await self._silence()
                    if subnets:
                        async with asyncio.timeout(15):
                            await self._announce(list(subnets))
                        self._visible = True
                    announced, failed = subnets, None
                    self._state('on' if subnets else 'no_adapter')
            except Exception as error:
                self._state('denied' if isinstance(error, PermissionError) else 'unavailable')
            await asyncio.sleep(LOOK_SECONDS)

    async def _listen(self, subnets):
        """Listens on exactly these addresses, all with one port; `_subnets` has those that work."""
        self._own = set(subnets)  # includes local addresses where the port is taken
        for address in set(self._servers) - set(subnets):
            self._servers.pop(address).close()
        denied = None
        for address in subnets:
            if address not in self._servers:
                try:
                    self._servers[address], self.port = await _server(self._accept, address, self.port)
                except PermissionError as error:
                    denied = error
                except OSError:  # not ready yet, or the port is taken there: tried again at the next look
                    pass
        self._subnets = {address: subnets[address] for address in sorted(self._servers)}
        if denied and not self._servers:
            raise denied

    async def _announce(self, addresses):
        from zeroconf.asyncio import AsyncServiceBrowser, AsyncServiceInfo, AsyncZeroconf
        plain = [a.partition('%')[0] for a in addresses]
        self._mdns = AsyncZeroconf(interfaces=plain)
        # The host name is random as well: that of the computer often tells whose it is.
        self.name = f'{secrets.token_hex(8)}.{SERVICE}'
        info = AsyncServiceInfo(SERVICE, self.name, port=self.port, parsed_addresses=plain, properties={'v': '4'},
                                server=f'{secrets.token_hex(8)}.local.')
        self._listening = self._mdns.zeroconf

        def seen(zeroconf, service_type, name, state_change):
            if self._listening is zeroconf:
                self._seen(zeroconf, service_type, name, state_change)

        AsyncServiceBrowser(self._mdns.zeroconf, SERVICE, handlers=[seen])
        await (await self._mdns.async_register_service(info))

    async def _silence(self):
        self._visible = False
        self._listening = None
        self._found.clear()
        self._queue.clear()
        resolving = list(self._resolving.values())
        for task in resolving:
            task.cancel()
        await asyncio.gather(*resolving, return_exceptions=True)
        if self._mdns is not None:
            with suppress(Exception):
                async with asyncio.timeout(3):
                    await self._mdns.async_close()
            self._mdns = None  # not reached when stop() interrupts this: it closes again

    def _seen(self, zeroconf, service_type, name, state_change):
        if state_change.name == 'Removed':
            self._found.pop(name, None)
            self._queue.pop(name, None)
            if name in self._resolving:
                self._resolving[name].cancel()
        elif name != self.name and not self._whole(zeroconf, name) and name not in self._resolving:
            # Names that came without the rest wait for their turn to be asked about, the newest first:
            # a burst of false ones delays a true one that comes later, it does not make this node deaf.
            self._queue.pop(name, None)
            if len(self._queue) >= MAX_QUEUE:
                del self._queue[random.choice(list(self._queue))]
            self._queue[name] = zeroconf
            self._next()

    def _whole(self, zeroconf, name):
        """Takes at once an announcement that came with all its parts, as those of this program do."""
        from zeroconf.asyncio import AsyncServiceInfo
        with suppress(Exception):
            info = AsyncServiceInfo(SERVICE, name)
            if info.load_from_cache(zeroconf):
                self._queue.pop(name, None)
                if name in self._resolving:
                    self._resolving[name].cancel()
                self._take(name, info)
                return True
        return False

    def _next(self, *_):
        while self._queue and len(self._resolving) < MAX_RESOLVING:
            name, zeroconf = self._queue.popitem()
            self._ask(zeroconf, name, False)

    def _ask(self, zeroconf, name, again):
        task = asyncio.get_running_loop().create_task(self._resolve(zeroconf, name, again))
        self._resolving[name] = task
        task.add_done_callback(lambda _: (self._resolving.pop(name, None), self._next()))

    async def _resolve(self, zeroconf, name, again=False):
        from zeroconf.asyncio import AsyncServiceInfo
        with suppress(Exception):  # whatever a neighbour announces
            if again:  # what is still remembered of an old answer confirms nothing
                with suppress(Exception):
                    zeroconf.cache.async_remove_records(list(zeroconf.cache.async_entries_with_name(name)))
            info = AsyncServiceInfo(SERVICE, name)
            for _ in range(3):
                if await info.async_request(zeroconf, 3000):
                    break
            else:
                return
            self._take(name, info)

    def _take(self, name, info):
        old = self._found.pop(name, None)
        if info.properties.get(b'v') != b'4' or not info.port or not 1024 <= info.port <= 65535:
            return
        # An announcement must not make this node talk to services of this computer, to other networks
        # that this computer reaches, or to Internet.
        addresses = list(dict.fromkeys((a, source) for a in info.parsed_scoped_addresses()
                                       if (source := _source(a, self._subnets, self._own))))
        if not addresses:
            return
        addresses.sort(key=lambda pair: ':' in pair[0])
        del addresses[MAX_ADDRESSES:]
        if old and (old.addresses, old.port) == (addresses, info.port):
            old.confirmed = time.monotonic()
            self._found[name] = old
            return
        if len(self._found) >= MAX_FOUND:
            del self._found[self._least()]
        self._found[name] = _Found(name, addresses, info.port, 0 if self.name < name else YIELD_SECONDS)

    def _least(self):
        """The announcement that gives way to a new one: one whose calls fail, else one never met."""
        worst = max(self._found.values(), key=lambda found: found.failures)
        if worst.failures:
            return worst.name
        return random.choice([f.name for f in self._found.values() if not f.met] or list(self._found))

    def _confirm(self, now):
        """Forgets what nobody has confirmed for too long, after asking again in time."""
        for name, found in list(self._found.items()):
            if now - found.confirmed >= FORGET_SECONDS:
                del self._found[name]
            elif (now - found.confirmed >= CONFIRM_SECONDS and now - found.asked >= ASK_SECONDS
                  and self._mdns is not None and name not in self._resolving
                  and len(self._resolving) < MAX_RESOLVING):
                found.asked = now
                self._queue.pop(name, None)
                self._ask(self._mdns.zeroconf, name, True)

    # Encounters

    def _busy(self, key):
        return key in self._active or len(self._active) >= MAX_LINKS

    def _due(self, found, now):
        # Asking about an earlier moment lets the other side come first after a pause, too.
        now -= found.wait
        keys = [_key(address) for address, _ in found.addresses]
        return (now >= found.since and not any(self._busy(k) for k in keys)
                and not any(self._pauses.blocked(k, now, self._revision) for k in (found.name, *keys)))

    async def _call(self):
        while True:
            await asyncio.sleep(1)
            self._confirm(time.monotonic())
            due = [f for f in (*self._peers, *self._found.values()) if self._due(f, time.monotonic())]
            random.shuffle(due)
            remaining = MAX_CALLS - len(self._calls)
            used = set()
            for found in due:
                if remaining <= 0:
                    break
                if self._found.get(found.name) is not found and found not in self._peers:
                    continue
                keys = {_key(address) for address, _ in found.addresses}
                if used.intersection(keys) or not self._due(found, time.monotonic()):
                    continue
                used.update(keys)
                remaining -= 1
                task = asyncio.create_task(self._reach(found))
                self._calls.add(task)
                task.add_done_callback(self._calls.discard)
                await asyncio.sleep(random.random() / 2)

    async def _reach(self, found):
        revision = self._revision
        tried, outcome = False, None
        for address, source in found.addresses:
            if source and not self.loopback and _source(address, self._subnets, self._own) != source:
                continue  # the interface may have changed during the previous attempt
            key = _key(address)
            if self._busy(key):
                break
            tried, place = True, _Place(True)
            self._active[key] = place
            try:
                async with asyncio.timeout(CONNECT_SECONDS):
                    reader, writer = await asyncio.open_connection(
                        address, found.port, limit=2 * MAX_FRAME_BYTES, local_addr=(source, 0) if source else None)
                outcome = await self._meet(key, place, reader, writer, revision)
                break
            except (OSError, TimeoutError):
                outcome = Outcome.FAILED
                self._emit('initiator unreachable')
            finally:
                del self._active[key]
        if not tried:
            return
        self._pause(found.name, outcome or Outcome.FAILED, revision)
        if outcome == Outcome.FAILED:
            found.failures += 1
            if found.failures >= FORGET_FAILURES and self._found.get(found.name) is found:
                del self._found[found.name]
        elif outcome is not None:  # None: this node had no place, which says nothing about the announcement
            found.failures, found.met = 0, True

    async def _accept(self, reader, writer):
        try:
            peer = writer.get_extra_info('peername')
            address = peer[0]
            if len(peer) == 4 and peer[3] and '%' not in address:
                address += f'%{peer[3]}'
            key = _key(address)
            if (not self._tasks or not _within(address, LOCAL + LOOPBACK) or key in self._active
                    or self._refused.blocked(key, time.monotonic())):
                return
            if len(self._active) >= MAX_LINKS and not (await self._make_room() and self._tasks and not self._busy(key)):
                return
            place = self._active[key] = _Place(False)
            try:
                await self._meet(key, place, reader, writer)
            finally:
                del self._active[key]
        except asyncio.CancelledError:  # stop(), or a newer connection took the place
            pass
        finally:
            writer.transport.abort()

    async def _make_room(self):
        """Closes the oldest incoming connection that has not said a valid HELLO in time; False without one."""
        now = time.monotonic()
        mute = [place for place in self._active.values()
                if not place.initiator and not place.greeted and now - place.since >= MUTE_SECONDS]
        if not mute:
            return False
        place = min(mute, key=lambda place: place.since)
        place.task.cancel()
        await asyncio.wait([place.task])
        return True

    async def _meet(self, key, place, reader, writer, revision=0):
        """The outcome of one encounter, or None if the node had no place for it."""
        started, outcome = time.monotonic(), Outcome.FAILED
        session = None
        try:
            session = self.node.open(place.initiator, self._label(key), LinkKind.NETWORK)
            if session is None and not place.initiator and await self._make_room():
                session = self.node.open(False, self._label(key), LinkKind.NETWORK)
            if session is not None:
                meeting = _Meeting(session, reader, writer, place)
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
                self._emit(f'{"initiator" if place.initiator else "responder"} sent={meeting.sent} '
                           f'received={meeting.received} bytes={meeting.bytes} '
                           f'{time.monotonic() - started:.1f} s {outcome.value}')
                if outcome != Outcome.FAILED:
                    self._refused.completed(key)
                    # An encounter started by the other side sets no pause for calling. Anybody can announce
                    # the address of somebody else: a call that fails counts against the announcement only
                    # (see _reach), or it would keep this node away from a good neighbour.
                    if place.initiator:
                        self._pause(key, outcome, revision)
                elif not place.initiator:
                    self._refused.failed(key, time.monotonic())
        return outcome if session is not None else None

    def _pause(self, peer, outcome, revision):
        self._pauses.record(peer, time.monotonic(), revision, outcome, secrets.randbelow(3000) / 1000,
                            hidden=not self._visible)
