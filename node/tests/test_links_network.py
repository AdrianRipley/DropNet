# SPDX-License-Identifier: GPL-3.0-or-later
"""TCP and mDNS inside this computer: whole encounters, hostile neighbours, who calls whom."""
import asyncio
import importlib.util
import ipaddress
import os
import random
import secrets
import socket
import sys
import time
import unittest
from unittest import mock

from dropnet_node.api import LinkKind, Outcome
from dropnet_node.encounter import Encounter, Limits
from dropnet_node.frames import Hello
from dropnet_node.links import network
from dropnet_node.links.network import NetworkLink, _Found, parse_peer
from memory import HOUR, MemoryNode, fake_envelope

network.SERVICE = f'_dn{secrets.token_hex(5)}._tcp.local.'  # other tests may run at the same time
ZEROCONF = importlib.util.find_spec('zeroconf') is not None
needs_zeroconf = unittest.skipUnless(ZEROCONF, 'needs zeroconf')


def _several_addresses():
    """All of 127.0.0.0/8 is there on Linux and Windows; a Mac has only 127.0.0.1 until lo0 gets more."""
    with socket.socket() as probe:
        try:
            probe.bind(('127.0.0.2', 0))
        except OSError:
            return False
    return True


needs_addresses = unittest.skipUnless(_several_addresses(), 'needs 127.0.0.2 and more: sudo ifconfig lo0 alias 127.0.0.2')
INSIDE = {'127.0.0.1': ipaddress.ip_network('127.0.0.0/8')}
HOME = {'192.168.1.9': ipaddress.ip_network('192.168.1.0/24'), 'fe80::9%2': ipaddress.ip_network('fe80::/64'),
        'fd00:1::9': ipaddress.ip_network('fd00:1::/64')}


class Session:
    def __init__(self, memory, initiator, limits):
        self.engine = Encounter(memory, initiator, HOUR, limits=limits)
        self.ended = 0

    closed = property(lambda self: self.engine.closed)

    def start(self):
        self.engine.start(time.monotonic())

    def received(self, frame):
        self.engine.receive(frame, time.monotonic())

    def tick(self):
        self.engine.tick(time.monotonic())

    def poll(self):
        return self.engine.poll(time.monotonic())

    def end(self):
        self.ended += 1
        return Outcome.IDLE if self.engine.complete else Outcome.FAILED


class Node:
    def __init__(self, count=0, seed=0, limits=Limits(total_seconds=300), full=False, places=99):
        rng = random.Random(seed)
        self.memory = MemoryNode()
        self.limits, self.full, self.places, self.opened = limits, full, places, []
        for _ in range(count):
            self.memory.add(fake_envelope(rng, rng.randbytes(16), size=1013))

    def open(self, initiator, neighbour, kind):
        if self.full or sum(not session.ended for *_, session in self.opened) >= self.places:
            return None
        session = Session(self.memory, initiator, self.limits)
        self.opened.append((initiator, neighbour, kind, session))
        return session


async def until(condition, seconds=10):
    async with asyncio.timeout(seconds):
        while not condition():
            await asyncio.sleep(.02)


class Case(unittest.IsolatedAsyncioTestCase):
    async def link(self, node, mdns=False, **options):
        logs = []
        link = NetworkLink(node, logs.append, loopback=True, **options)
        if not mdns:
            link._announce = mock.AsyncMock()
        link.logs = logs
        self.addAsyncCleanup(link.stop)
        await link.start()
        await until(lambda: link._visible or link.state != 'on')
        return link

    async def connect(self, link, source=1):
        """A connection from one of the addresses of this computer: each is a different neighbour."""
        reader, writer = await asyncio.open_connection('127.0.0.1', link.port, local_addr=(f'127.0.0.{source}', 0))
        self.addCleanup(writer.close)
        return reader, writer

    async def closed(self, reader, seconds=1):
        async with asyncio.timeout(seconds):
            try:
                return await reader.read() == b''
            except ConnectionError:
                return True


def greeting():
    hello = Hello(os.urandom(8), HOUR, 0, 64, os.urandom(8)).encode()
    return len(hello).to_bytes(2, 'big') + hello


class AddressTest(unittest.TestCase):
    def test_only_local_addresses(self):
        for good in ('10.1.2.3', '172.16.0.1', '192.168.1.5', '169.254.7.7', '127.0.0.1'):
            self.assertEqual((good, 4000), parse_peer(f'{good}:4000'))
        for good in ('fe80::1', 'fe80::1%2', 'fd00::5', '::1'):
            self.assertEqual((good, 4000), parse_peer(f'[{good}]:4000'))
        for bad in ('8.8.8.8:4000', '172.32.0.1:4000', '100.64.0.1:4000', '0.0.0.0:4000', '224.0.0.251:4000',
                    '[2001:db8::1]:4000', '[::ffff:8.8.8.8]:4000', '[::]:4000', 'fe80::1:4000', 'example.org:4000',
                    '10.1.2.3', '10.1.2.3:', '10.1.2.3:0', '10.1.2.3:65536', '10.1.2.3:x', ''):
            with self.subTest(bad):
                self.assertRaises(ValueError, parse_peer, bad)

    @needs_zeroconf
    def test_interfaces(self):
        import ifaddr

        def adapter(name, *addresses):
            return ifaddr.Adapter(name, name, [ifaddr.IP(a, 20 if isinstance(a, str) else 64, name)
                                               for a in addresses], 1)

        found = [adapter('eth0', '192.168.17.5', '93.184.216.34', ('fe80::1', 0, 2), ('2001:db8::1', 0, 0)),
                 adapter('lo', '127.0.0.1'), adapter('tun0', '10.8.0.2'), adapter('docker0', '172.17.0.1')]
        with mock.patch('ifaddr.get_adapters', return_value=found):
            self.assertEqual({'192.168.17.5': ipaddress.ip_network('192.168.16.0/20'),
                              'fe80::1%2': ipaddress.ip_network('fe80::/64')}, network.local_addresses())

    def test_only_inside_the_subnets_of_the_interfaces(self):
        for address, source in (('192.168.1.7', '192.168.1.9'), ('192.168.1.254', '192.168.1.9'),
                                ('fe80::7%2', 'fe80::9%2'), ('fd00:1::7', 'fd00:1::9')):
            self.assertEqual(source, network._source(address, HOME), address)
        for bad in ('192.168.2.7', '10.99.0.1', '172.31.255.1', '169.254.169.254', 'fd00::1', 'fd00:2::7',
                    '192.168.1.255', '192.168.1.0', 'fe80::7', 'fe80::7%3', '192.168.1.7%2', '::ffff:192.168.1.7',
                    '8.8.8.8', '127.0.0.1', '::1', '2001:db8::1', 'nonsense', ''):
            self.assertIsNone(network._source(bad, HOME), bad)
        self.assertIsNone(network._source('192.168.1.7', {}))

    def test_an_overly_wide_netmask_does_not_allow_public_addresses(self):
        for address, local, mask in [('8.8.8.8', '10.0.0.1', '0.0.0.0/0'),
                                     ('2001:db8::1', 'fd00::7', '::/0')]:
            self.assertIsNone(network._source(address, {local: ipaddress.ip_network(mask)}))

    def test_link_local_addresses_on_different_interfaces_are_distinct(self):
        self.assertNotEqual(network._key('fe80::1%2'), network._key('fe80::1%3'))
        self.assertIsNone(network._source('192.168.1.7%', HOME))


@needs_zeroconf
class MeetingTest(Case):
    async def test_two_nodes_find_each_other_and_meet_once(self):
        a, b = Node(40, 1), Node(30, 2)
        first, second = await asyncio.gather(self.link(a, True), self.link(b, True))
        self.assertEqual(('on', 'on'), (first.state, second.state))
        await until(lambda: len(a.memory.envelopes) == len(b.memory.envelopes) == 70, 15)
        await until(lambda: a.opened[-1][3].ended and b.opened[-1][3].ended)
        self.assertEqual((1, 1), (len(a.opened), len(b.opened)), 'one encounter, not one in each direction')
        self.assertNotEqual(a.opened[0][0], b.opened[0][0])
        self.assertIs(LinkKind.NETWORK, a.opened[0][2])
        log = str(first.logs + second.logs)
        self.assertIn('initiator sent=', log)
        for secret in ('127.0.0.1', str(first.port), first.name.partition('.')[0], a.opened[0][1]):
            self.assertNotIn(secret, log)
        await first.stop()
        await until(lambda: not second._found)
        self.assertEqual('off', first.state)

    async def test_names_are_random_and_say_nothing(self):
        link = await self.link(Node(), True)
        info, = link._mdns.zeroconf.registry.async_get_service_infos()
        name = link.name
        self.assertRegex(name, r'^[0-9a-f]{16}\.' + network.SERVICE)
        self.assertRegex(info.server, r'^[0-9a-f]{16}\.local\.$')
        self.assertNotEqual(name.partition('.')[0], info.server.partition('.')[0])
        self.assertEqual({b'v': b'4'}, info.properties)
        self.assertEqual(['127.0.0.1'], info.parsed_addresses())
        await link.stop()
        await link.start()
        await until(lambda: link._visible)
        self.assertNotEqual(name, link.name)

    async def test_on_as_soon_as_it_listens(self):
        node, wait = Node(), asyncio.Event()
        link = NetworkLink(node, loopback=True)
        link._announce = lambda addresses: wait.wait()
        self.addAsyncCleanup(link.stop)
        async with asyncio.timeout(2):
            await link.start()
        self.assertEqual(('on', False), (link.state, link._visible), 'an encounter can come before the announcement')
        _, writer = await self.connect(link)
        writer.write(greeting())
        await until(lambda: node.opened and node.opened[0][3].engine.peer)
        wait.set()
        await until(lambda: link._visible)
        self.assertEqual('on', link.state)

    async def test_an_announcement_that_fails_is_said_once_and_tried_again(self):
        logs, fails = [], True

        async def announce(addresses):
            if fails:
                raise OSError('no multicast here')

        with mock.patch.object(network, 'LOOK_SECONDS', .02):
            link = NetworkLink(Node(), logs.append, loopback=True)
            link._announce = announce
            self.addAsyncCleanup(link.stop)
            await link.start()
            await until(lambda: link.state == 'unavailable')
            await asyncio.sleep(.2)
            self.assertEqual(('unavailable', 1, 1), (link.state, str(logs).count('net on'), str(logs).count('unavail')))
            self.assertTrue(link._servers, 'neighbours that know the address are still heard')
            fails = False
            await until(lambda: link.state == 'on' and link._visible)

    async def test_address_written_by_the_user(self):
        a, b = Node(3, 1), Node(2, 2)
        other = await self.link(b)
        with mock.patch.dict(sys.modules, {'zeroconf': None, 'zeroconf.asyncio': None}):
            link = NetworkLink(a, loopback=True, peers=[('127.0.0.1', other.port)])
            self.addAsyncCleanup(link.stop)
            await link.start()
            self.assertEqual('unsupported', link.state)
            self.assertFalse(link._servers)
            await until(lambda: len(a.memory.envelopes) == 5)

    @needs_addresses
    async def test_a_new_network_gets_a_new_name_and_keeps_the_port(self):
        with mock.patch.object(network, 'LOOK_SECONDS', .05), \
                mock.patch.object(network, 'local_addresses', return_value=[]) as addresses:
            link = NetworkLink(Node())
            self.addAsyncCleanup(link.stop)
            await link.start()
            self.assertEqual('no_adapter', link.state)
            inside = INSIDE['127.0.0.1']
            addresses.return_value = {'127.0.0.1': inside}
            await until(lambda: link.state == 'on' and link._visible)
            name, port = link.name, link.port
            addresses.return_value = {'127.0.0.1': inside, '127.0.0.2': inside}
            await until(lambda: link.name != name and link._visible)
            self.assertEqual({'127.0.0.1', '127.0.0.2'}, set(link._servers))
            self.assertEqual(port, link.port)
            addresses.return_value = {'127.0.0.2': inside}
            await until(lambda: set(link._servers) == {'127.0.0.2'})
            self.assertEqual({'127.0.0.2': inside}, link._subnets)
            with self.assertRaises(OSError):
                await asyncio.open_connection('127.0.0.1', port)


@needs_zeroconf
class AnnouncementTest(Case):
    def quiet(self, subnets=INSIDE, node=None):
        """A link that neither listens nor calls by itself."""
        link = NetworkLink(node or Node(), loopback=True)
        link.name = '8' * 16 + '.' + network.SERVICE
        link._subnets = subnets
        link._visible = True
        return link

    async def announced(self, link, keep=False, again=False, **changes):
        """What the link makes of an announcement."""
        fields = {'addresses': ['127.0.0.1'], 'port': 4000, 'properties': {b'v': b'4'}, 'answers': True, **changes}

        class Info:
            port, properties = fields['port'], fields['properties']

            def __init__(self, service, name):
                pass

            async def async_request(self, zeroconf, timeout):
                return fields['answers']

            def load_from_cache(self, zeroconf):
                return fields.get('whole', False)

            def parsed_scoped_addresses(self):
                return fields['addresses']

        name = fields.get('name', 'f' * 16 + '.' + network.SERVICE)
        with mock.patch('zeroconf.asyncio.AsyncServiceInfo', Info):
            if 'whole' in fields:
                change = mock.Mock()
                change.name = 'Added'
                link._seen(mock.Mock(), network.SERVICE, name, change)
            else:
                await link._resolve(mock.Mock(), name, again)
        return link._found.get(name) if keep else link._found.pop(name, None)

    async def test_what_is_called(self):
        link = self.quiet(HOME)
        good = {'addresses': ['fe80::1%2', '192.168.1.5']}
        self.assertEqual([('192.168.1.5', '192.168.1.9'), ('fe80::1%2', 'fe80::9%2')],
                         (await self.announced(link, **good)).addresses)
        mixed = ['8.8.8.8', '10.0.0.1', '192.168.1.7', '192.168.2.7', 'fd00::1']
        self.assertEqual([('192.168.1.7', '192.168.1.9')], (await self.announced(link, addresses=mixed)).addresses)
        many = [f'192.168.1.{n}' for n in range(20, 30)]
        self.assertEqual(network.MAX_ADDRESSES, len((await self.announced(link, addresses=many)).addresses))
        # Other private networks that this computer may reach through a tunnel or a second interface, too.
        for bad in ({'addresses': ['127.0.0.1']}, {'addresses': ['::1']}, {'addresses': ['8.8.8.8']},
                    {'addresses': ['10.99.0.1']}, {'addresses': ['172.31.255.1']}, {'addresses': ['192.168.2.1']},
                    {'addresses': ['169.254.169.254']}, {'addresses': ['fd00::1']}, {'addresses': ['192.168.1.255']},
                    {'addresses': ['fe80::1']}, {'addresses': ['fe80::1%3']},
                    {'addresses': ['2001:db8::1']}, {'addresses': ['nonsense']}, {'addresses': []},
                    {**good, 'port': 631}, {**good, 'port': None}, {**good, 'properties': {}},
                    {**good, 'properties': {b'v': b'5'}}, {**good, 'answers': False}):
            with self.subTest(bad):
                self.assertIsNone(await self.announced(link, **bad))
        self.assertIsNone(await self.announced(self.quiet({}), **good), 'nothing is called where nothing listens')

    async def test_announcements_cannot_target_this_host(self):
        link = self.quiet(HOME)
        for address in HOME:
            with self.subTest(address):
                self.assertIsNone(await self.announced(link, addresses=[address]))
        for address in ('192.168.1.7', 'fd00:1::7'):
            mixed = [*HOME, address, address]
            found = await self.announced(link, addresses=mixed, keep=True)
            self.assertEqual([a for a, _ in found.addresses], [address])
            self.assertIsNone(await self.announced(link, keep=True, port=80), 'withdraw a stale destination')

    async def test_new_subnet_checked_before_each_address(self):
        link = self.quiet(HOME)
        link.loopback = False
        found = await self.announced(link, addresses=['192.168.1.7', '192.168.1.8'], keep=True)

        async def change(*args, **kwargs):
            link._subnets = {}
            raise OSError

        with mock.patch('asyncio.open_connection', side_effect=change) as dial:
            await link._reach(found)
            self.assertEqual(dial.await_count, 1)

    async def test_removed_announcement_cancels_pending_lookup(self):
        link = self.quiet()
        change = mock.Mock()
        change.name = 'Removed'
        with mock.patch.object(link, '_resolve', side_effect=lambda *args: None):
            link._ask(None, 'gone', False)
            task = link._resolving['gone']
            link._seen(None, network.SERVICE, 'gone', change)
            await asyncio.gather(task, return_exceptions=True)
            self.assertTrue(task.cancelled())

    async def test_full_update_replaces_an_incomplete_lookup(self):
        link = self.quiet()
        link._ask(None, 'back', False)
        task = link._resolving['back']
        found = await self.announced(link, name='back', whole=True, keep=True)
        self.assertIsNotNone(found)
        await asyncio.gather(task, return_exceptions=True)
        self.assertTrue(task.cancelled())

    async def test_local_addresses_are_protected_even_if_listening_fails(self):
        link = self.quiet()
        local = '192.168.1.8'
        subnets = {**HOME, local: HOME['192.168.1.9']}

        async def listen(accept, address, port):
            if address == local:
                raise OSError
            return mock.Mock(), 4000

        with mock.patch.object(network, '_server', listen):
            await link._listen(subnets)
        self.assertNotIn(local, link._subnets)
        self.assertIsNone(await self.announced(link, addresses=[local]))

    async def test_confirmation_obeys_resolution_limit(self):
        link = self.quiet()
        for i in range(network.MAX_FOUND):
            await self.announced(link, name=str(i), keep=True)
        link._mdns = mock.Mock()
        try:
            link._confirm(time.monotonic() + network.CONFIRM_SECONDS + 1)
            self.assertEqual(len(link._resolving), network.MAX_RESOLVING)
        finally:
            link._mdns = None
            await link._silence()

    async def test_aliases_do_not_take_every_call_in_one_round(self):
        link = self.quiet()
        for i in range(network.MAX_CALLS + 2):
            await self.announced(link, name='z' + str(i), keep=True)
        await self.announced(link, name='z-other', addresses=['127.0.0.2'], keep=True)
        dialled = []

        async def dial(found):
            dialled.append(found.addresses[0][0])

        with (mock.patch.object(link, '_reach', dial), mock.patch.object(random, 'shuffle'),
              mock.patch.object(random, 'random', return_value=0)):
            task = asyncio.create_task(link._call())
            try:
                await until(lambda: dialled, 3)
                await asyncio.sleep(.05)
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        self.assertCountEqual(dialled, ['127.0.0.1', '127.0.0.2'])

    @needs_addresses
    async def test_a_call_leaves_from_the_address_that_listens_there(self):
        seen = []

        async def neighbour(reader, writer):
            seen.append(writer.get_extra_info('peername')[0])
            writer.close()
        server = await asyncio.start_server(neighbour, '127.0.0.1', 0)
        self.addCleanup(server.close)
        link = self.quiet({'127.0.0.7': INSIDE['127.0.0.1']})
        found = await self.announced(link, port=server.sockets[0].getsockname()[1])
        self.assertEqual([('127.0.0.1', '127.0.0.7')], found.addresses)
        await link._reach(found)
        self.assertEqual(['127.0.0.7'], seen)

    async def test_a_full_table_forgets_first_who_failed_then_who_was_never_met(self):
        link = self.quiet()
        for i in range(network.MAX_FOUND):
            link._found[str(i)] = _Found(str(i), [('127.0.0.1', '127.0.0.1')], 4000, 0)
            link._found[str(i)].met = i >= 2
        link._found['20'].failures, link._found['30'].failures = 1, 2
        for gone in ('30', '20'):
            self.assertIsNotNone(await self.announced(link, keep=True, name=f'new{gone}'))
            self.assertEqual(network.MAX_FOUND, len(link._found))
            self.assertNotIn(gone, link._found)
        for i in range(3):
            await self.announced(link, keep=True, name=f'more{i}')
        self.assertEqual(network.MAX_FOUND, len(link._found))
        self.assertFalse({'0', '1', 'new30', 'new20'} <= set(link._found), 'those never met go before the others')
        self.assertTrue({str(i) for i in range(2, network.MAX_FOUND)} - {'20', '30'} <= set(link._found))

    async def test_many_names_wait_for_their_turn(self):
        link = self.quiet()
        asked, changed, removed = [], mock.Mock(), mock.Mock()
        changed.name, removed.name = 'Added', 'Removed'

        async def resolve(zeroconf, name, again):
            asked.append(name)
            await asyncio.sleep(60)

        with mock.patch.object(link, '_resolve', resolve):
            for i in range(1000):
                link._seen(None, network.SERVICE, f'false{i}', changed)
            self.assertEqual((network.MAX_RESOLVING, network.MAX_QUEUE), (len(link._resolving), len(link._queue)))
            link._seen(None, network.SERVICE, 'late', changed)
            link._seen(None, network.SERVICE, 'late', removed)
            self.assertEqual((network.MAX_QUEUE - 1, False), (len(link._queue), 'late' in link._queue))
            link._seen(None, network.SERVICE, 'other', changed)
            link._seen(None, network.SERVICE, 'true', changed)
            self.assertEqual(network.MAX_QUEUE, len(link._queue))
            self.assertIn('true', link._queue, 'a name is not thrown away because others wait')
            await asyncio.sleep(0)
            link._resolving['false0'].cancel()
            await until(lambda: 'true' in asked)
            self.assertEqual(network.MAX_RESOLVING + 1, len(asked), 'the newest name goes first')
            self.assertEqual(network.MAX_RESOLVING, len(link._resolving))
            link._seen(None, network.SERVICE, 'true', changed)
            self.assertNotIn('true', link._queue, 'not twice at the same time')
            # An announcement that came with all its parts needs no question and does not wait.
            self.assertIsNotNone(await self.announced(link, keep=True, name='whole', whole=True))
            self.assertIsNone(await self.announced(link, keep=True, name='bad', whole=True, port=80))
            self.assertIsNone(await self.announced(link, keep=True, name='part', whole=False))
            self.assertEqual((False, False, True), tuple(name in link._queue for name in ('whole', 'bad', 'part')))
            self.assertEqual(network.MAX_RESOLVING, len(link._resolving))
            await link._silence()
            self.assertFalse(link._queue)
            await until(lambda: not link._resolving)

    async def test_the_smaller_name_calls_first(self):
        link = self.quiet()
        now = time.monotonic()
        larger = await self.announced(link, name='9' * 16 + '.' + network.SERVICE)
        smaller = await self.announced(link, name='7' * 16 + '.' + network.SERVICE)
        self.assertTrue(link._due(larger, now + 1))
        self.assertFalse(link._due(smaller, now + 1))
        self.assertTrue(link._due(smaller, now + network.YIELD_SECONDS + 1), 'the other side may be unable to call')
        # The same after a pause: a quarter of an hour when the encounter moved nothing.
        link._pauses.record('127.0.0.1', now, 0, Outcome.IDLE)
        self.assertFalse(link._due(larger, now + 899))
        self.assertTrue(link._due(larger, now + 901))
        self.assertFalse(link._due(smaller, now + 901))
        self.assertTrue(link._due(smaller, now + 901 + network.YIELD_SECONDS))
        # Ten seconds once there is something to offer that was not there when that encounter started.
        link.offer_changed()
        self.assertFalse(link._due(larger, now + 9))
        self.assertTrue(link._due(larger, now + 11))
        self.assertFalse(link._due(smaller, now + 11))
        self.assertTrue(link._due(smaller, now + 11 + network.YIELD_SECONDS))

    async def test_pauses_after_a_call_and_none_after_an_incoming_link(self):
        other = await self.link(Node())
        node = Node()
        link = self.quiet(node=node)
        found = _Found('name', [('127.0.0.1', '127.0.0.1')], other.port, 0)

        def blocked(peer, seconds, revision=0):
            return link._pauses.blocked(peer, time.monotonic() + seconds, revision)

        async def call():
            await link._reach(found)
            await until(lambda: not other._active)

        await call()
        self.assertEqual(Outcome.IDLE, node.opened[0][3].end())
        for peer in ('name', '127.0.0.1'):
            self.assertEqual((True, False), (blocked(peer, 895), blocked(peer, 904)), 'a quarter of an hour')
        self.assertFalse(link._due(found, time.monotonic() + 800))
        self.assertEqual({}, other._pauses._states, 'an encounter started by the other side sets no pause')
        self.assertTrue(other._due(_Found('back', [('127.0.0.1', '127.0.0.1')], 4000, 0), time.monotonic()))

        link._visible = False  # nobody can find this node: it must call again sooner
        await call()
        self.assertEqual((True, False), (blocked('127.0.0.1', 295), blocked('127.0.0.1', 304)), 'five minutes')

        # What matters is what this node had to offer when the encounter started, not when it ended.
        link._visible = True
        link.offer_changed()
        await call()
        self.assertTrue(blocked('127.0.0.1', 800, link._revision))
        with mock.patch.object(node, 'open', lambda *a: link.offer_changed() or Node.open(node, *a)):
            await call()
        self.assertEqual((True, False), (blocked('127.0.0.1', 5, link._revision), blocked('127.0.0.1', 14, link._revision)))

    async def test_own_announcement(self):
        link = self.quiet()
        changed = mock.Mock()
        changed.name = 'Added'
        link._seen(None, network.SERVICE, link.name, changed)
        self.assertFalse(link._resolving or link._queue)

    async def hostile(self, answers=True):
        """The port of something that does not speak the protocol, or of nothing at all."""
        async def hostile(reader, writer):
            writer.write(b'\x00\x01x')
            writer.close()
        server = await asyncio.start_server(hostile, '127.0.0.1', 0)
        self.addCleanup(server.close)
        port = server.sockets[0].getsockname()[1]
        if not answers:
            server.close()
            await server.wait_closed()
        return port

    async def test_announcing_the_address_of_a_neighbour_does_not_keep_it_away(self):
        link = self.quiet()
        for port in (await self.hostile(), await self.hostile(False)):
            await link._reach(_Found('false', [('127.0.0.1', '127.0.0.1')], port, 0))
            now = time.monotonic()
            self.assertTrue(link._pauses.blocked('false', now, 0))
            self.assertFalse(link._refused.blocked('127.0.0.1', now), 'nor does it close the door to its own calls')
            self.assertTrue(link._due(_Found('good', [('127.0.0.1', '127.0.0.1')], 4000, 0), time.monotonic()))

    async def test_forgotten_after_three_calls_in_a_row_that_failed(self):
        other = await self.link(Node())
        link = self.quiet()
        for port in (await self.hostile(), await self.hostile(False)):
            false = await self.announced(link, keep=True, name='false', port=port)
            for left in (True, True, False):
                await link._reach(false)
                self.assertEqual(left, 'false' in link._found)
        good = await self.announced(link, keep=True, name='good', port=other.port)
        with mock.patch.object(good, 'port', 1):
            await link._reach(good)
            await link._reach(good)
        await link._reach(good)
        self.assertEqual((0, True), (good.failures, good.met), 'not in a row')
        with mock.patch.object(good, 'port', 1):
            await link._reach(good)
            await link._reach(good)
        self.assertIs(good, link._found['good'])
        # A later announcement with the same name is another one.
        again = await self.announced(link, keep=True, name='false', port=port)
        await link._reach(false)
        self.assertIs(again, link._found['false'])

    async def test_a_node_without_place_does_not_blame_the_announcement(self):
        other = await self.link(Node())
        link = self.quiet(node=Node(full=True))
        found = await self.announced(link, keep=True, port=other.port)
        for _ in range(4):
            await link._reach(found)
        self.assertEqual((0, False, [found]), (found.failures, found.met, list(link._found.values())))
        self.assertTrue(link._pauses.blocked(found.name, time.monotonic(), 0), 'but it does not call without rest')

    async def test_forgotten_ten_minutes_after_the_last_confirmation(self):
        link = self.quiet()
        link._mdns = mock.Mock()
        found = await self.announced(link, keep=True)
        # Whole seconds, so that the sums below are exact, and before now also where the clock ticks slowly (Windows).
        born = found.confirmed = float(int(found.confirmed) - 1)
        found.failures, name = 2, found.name
        asked = []
        with mock.patch.object(link, '_ask', lambda zeroconf, name, again: asked.append((name, again))):
            link._confirm(born + network.CONFIRM_SECONDS - 1)
            self.assertEqual([], asked)
            link._confirm(born + network.CONFIRM_SECONDS)
            link._confirm(born + network.CONFIRM_SECONDS + network.ASK_SECONDS - 1)
            self.assertEqual([(name, True)], asked, 'asked again in time, and not at every look')
            link._confirm(born + network.CONFIRM_SECONDS + network.ASK_SECONDS)
            self.assertEqual(2, len(asked))
        self.assertEqual((600, True), (network.FORGET_SECONDS, network.CONFIRM_SECONDS < network.FORGET_SECONDS))
        # An answer keeps it, with what is known of it; silence does not.
        await self.announced(link, keep=True, again=True, answers=False)
        self.assertEqual(born, found.confirmed)
        self.assertIs(found, await self.announced(link, keep=True, again=True))
        self.assertGreater(found.confirmed, born)
        self.assertEqual(2, found.failures)
        found.confirmed = float(int(found.confirmed))
        link._confirm(found.confirmed + network.FORGET_SECONDS - 1)
        self.assertIn(name, link._found)
        link._confirm(found.confirmed + network.FORGET_SECONDS)
        self.assertEqual({}, link._found)

    async def test_what_the_cache_remembers_is_no_confirmation(self):
        with mock.patch.object(network, 'CONFIRM_SECONDS', .5), mock.patch.object(network, 'ASK_SECONDS', .5), \
                mock.patch.object(network, 'FORGET_SECONDS', 8):
            first, second = await asyncio.gather(self.link(Node(), True), self.link(Node(), True))
            await until(lambda: first._found and second._found, 15)
            found, = first._found.values()
            born = found.confirmed
            await until(lambda: found.confirmed > born + 2, 15)
            self.assertIs(found, first._found[second.name], 'a neighbour that answers stays')
            # The neighbour vanishes without saying goodbye; its last answer is remembered for two minutes.
            zeroconf = second._mdns.zeroconf
            zeroconf.registry.async_remove(zeroconf.registry.async_get_service_infos())
            last = found.confirmed
            await until(lambda: not first._found, 20)
            self.assertLess(time.monotonic() - last, 12)


@needs_zeroconf
class HostileTest(Case):
    @needs_addresses
    async def test_false_lengths(self):
        node = Node()
        link = await self.link(node)
        for source, data in enumerate((b'\x00\x00', b'\x04\x01' + bytes(1025), b'\xff\xff', b'\x00\x01\x63',
                                       b'GET / HTTP/1.1\r\n\r\n'), 1):
            with self.subTest(data[:4]):
                before = len(node.opened)
                reader, writer = await self.connect(link, source)
                writer.write(data)
                async with asyncio.timeout(3):
                    try:
                        self.assertEqual(b'', await reader.read())
                    except ConnectionError:
                        pass
                await until(lambda: len(node.opened) == before + 1 and node.opened[-1][3].ended == 1)
                self.assertFalse(link._active)

    async def test_the_length_is_checked_before_reading(self):
        link = await self.link(Node())
        reader, writer = await self.connect(link)
        writer.write(b'\x04\x01')  # and nothing else
        async with asyncio.timeout(1):
            self.assertEqual(b'', await reader.read())

    async def silent(self, fragments):
        node = Node(limits=Limits(hello_seconds=1.5, silence_seconds=1.5))
        reader, writer = await self.connect(await self.link(node))
        started = time.monotonic()
        writer.write(b'\x00\x28')
        while not reader.at_eof() and time.monotonic() - started < 5:
            if fragments:
                writer.write(b'\x01')
            await asyncio.sleep(.13)
        self.assertLess(time.monotonic() - started, 4, 'single bytes do not keep the link alive')
        self.assertEqual('silence', node.opened[0][3].closed)

    async def test_slow_fragments_and_silence(self):
        await asyncio.gather(self.silent(True), self.silent(False))

    async def test_neighbour_that_does_not_read(self):
        class Talker(Session):
            def poll(self):
                return bytes(1024)
        node = Node()
        with mock.patch.object(network, 'FRAME_SECONDS', .5), \
                mock.patch.object(node, 'open', lambda *_: node.opened.append(Talker(node.memory, True, Limits()))
                                  or node.opened[-1]):
            link = await self.link(node)
            await self.connect(link)
            await until(lambda: node.opened and node.opened[0].ended, 8)

    async def test_failed_session_does_not_wait_for_a_blocked_drain(self):
        for rejected in (False, True):
            with self.subTest(rejected=rejected):
                node = Node(limits=Limits(hello_seconds=.1))
                session = node.open(True, 'neighbour', LinkKind.NETWORK)
                reader, writer = asyncio.StreamReader(), mock.Mock()

                async def blocked():
                    if rejected:
                        reader.feed_data(b'\x00\x01x')
                    await asyncio.Future()

                writer.drain = blocked
                meeting = network._Meeting(session, reader, writer, network._Place(True))
                await asyncio.wait_for(meeting.run(), 1.8)
                self.assertTrue(session.closed.startswith('error:') if rejected else session.closed == 'silence')

    @needs_addresses
    async def test_many_connections(self):
        node = Node()
        link = await self.link(node)
        kept = [await self.connect(link) for _ in range(5)]
        await until(lambda: node.opened)
        for reader, _ in kept[1:]:
            async with asyncio.timeout(1):
                self.assertEqual(b'', await reader.read(), 'one link per address')
        self.assertEqual((1, 1), (len(node.opened), len(link._active)))
        self.assertFalse(kept[0][0].at_eof())

        calls = {str(i): network._Place(True) for i in range(network.MAX_LINKS)}
        with mock.patch.object(link, '_active', calls), mock.patch.object(network, 'MUTE_SECONDS', 0):
            reader, _ = await self.connect(link, 2)
            self.assertTrue(await self.closed(reader), 'no more links than the limit, and calls keep their place')
        self.assertEqual(1, len(node.opened))

    @needs_addresses
    async def test_an_address_whose_link_failed_waits(self):
        node = Node()
        link = await self.link(node)
        reader, writer = await self.connect(link, 2)
        writer.write(b'\x00\x00')
        self.assertTrue(await self.closed(reader))
        await until(lambda: not link._active)
        for _ in range(3):
            reader, _ = await self.connect(link, 2)
            self.assertTrue(await self.closed(reader))
        self.assertEqual(1, len(node.opened), 'refused before anything is opened or written for it')
        now = time.monotonic()
        self.assertEqual((True, False), (link._refused.blocked('127.0.0.2', now + 9), link._refused.blocked('127.0.0.2', now + 10)))
        # Each address by itself.
        _, writer = await self.connect(link, 3)
        writer.write(greeting())
        await until(lambda: len(node.opened) == 2 and node.opened[1][3].engine.peer)
        # A link that this node could not take says nothing against the address.
        node.full = True
        reader, _ = await self.connect(link, 4)
        self.assertTrue(await self.closed(reader))
        self.assertFalse(link._refused.blocked('127.0.0.4', time.monotonic()))

    def test_the_wait_doubles_and_a_completed_encounter_clears_it(self):
        refused = network._Refusals()
        now = 1000.0
        for wait in (10, 20, 40, 80, 160, 300, 300):
            self.assertFalse(refused.blocked('a', now))
            refused.failed('a', now)
            self.assertEqual((True, False, False), (refused.blocked('a', now + wait - .1), refused.blocked('a', now + wait),
                                                    refused.blocked('b', now)))
            now += wait + 3600  # the failures are in a row however far apart
        refused.completed('a')
        refused.failed('a', now)
        self.assertEqual((True, False), (refused.blocked('a', now + 9), refused.blocked('a', now + 10)))
        # The table is limited: waits that are over go first, then the oldest.
        with mock.patch.object(network, 'MAX_REFUSED', 50):
            refused = network._Refusals()
            refused.failed('long', now)
            for i in range(49):
                refused.failed(f'over{i}', now - 1000)
            for i in range(49):
                refused.failed(f'new{i}', now + 1)
            self.assertEqual(50, len(refused._states))
            self.assertTrue(refused.blocked('long', now + 9))
            refused.failed('one more', now + 1)
            self.assertEqual((50, False), (len(refused._states), refused.blocked('long', now + 9)))

    async def test_only_a_frame_that_the_session_takes_is_a_hello(self):
        for closed, greeted in ((None, True), ('error: unexpected frame', False)):
            session = mock.Mock(closed=None)
            session.received = lambda frame: setattr(session, 'closed', closed)
            reader = asyncio.StreamReader()
            reader.feed_data(b'\x00\x01x')
            place = network._Place(False)
            task = asyncio.create_task(network._Meeting(session, reader, None, place)._read())
            await asyncio.sleep(.01)
            task.cancel()
            self.assertEqual(greeted, place.greeted)

    async def test_a_completed_encounter_clears_the_wait(self):
        link = await self.link(Node())
        other = NetworkLink(Node(), loopback=True)
        link._refused.failed('127.0.0.1', time.monotonic() - 11)
        link._refused.failed('127.0.0.1', time.monotonic() - 30)
        self.assertIn('127.0.0.1', link._refused._states)
        await other._reach(_Found('name', [('127.0.0.1', '127.0.0.1')], link.port, 0))
        await until(lambda: not link._active)
        self.assertEqual({}, link._refused._states)

    @needs_addresses
    async def test_a_mute_connection_gives_its_place_to_a_new_one(self):
        for limit in ('node', 'link'):
            with self.subTest(limit), mock.patch.object(network, 'MUTE_SECONDS', .4), \
                    mock.patch.object(network, 'MAX_LINKS', 3 if limit == 'link' else 16):
                node = Node(places=3 if limit == 'node' else 99)
                link = await self.link(node)
                spoke, writer = await self.connect(link, 2)
                writer.write(greeting())
                oldest, _ = await self.connect(link, 3)
                await asyncio.sleep(.1)
                newer, _ = await self.connect(link, 4)
                await until(lambda: len(node.opened) == 3 and node.opened[0][3].engine.peer)
                early, _ = await self.connect(link, 5)
                self.assertTrue(await self.closed(early), 'nobody has been mute for long enough yet')
                await asyncio.sleep(.5)  # now two have: the older one goes
                reader, writer = await self.connect(link, 6)
                self.assertTrue(await self.closed(oldest))
                self.assertFalse(newer.at_eof())
                writer.write(greeting())
                await until(lambda: len(node.opened) == 4 and node.opened[3][3].engine.peer)
                self.assertEqual({'127.0.0.2', '127.0.0.4', '127.0.0.6'}, set(link._active))
                self.assertTrue(link._refused.blocked('127.0.0.3', time.monotonic()), 'and its address waits')
                await asyncio.sleep(.4)
                reader, _ = await self.connect(link, 7)
                self.assertTrue(await self.closed(newer))
                await until(lambda: set(link._active) == {'127.0.0.2', '127.0.0.6', '127.0.0.7'})
                await asyncio.sleep(.5)
                last, _ = await self.connect(link, 8)
                self.assertTrue(await self.closed(reader), 'in turn')
                await asyncio.sleep(.5)
                over, _ = await self.connect(link, 9)
                self.assertTrue(await self.closed(last))
                await asyncio.sleep(.5)
                # Whoever said a valid HELLO stays, however old.
                self.assertEqual({'127.0.0.2', '127.0.0.6', '127.0.0.9'}, set(link._active))
                self.assertFalse(spoke.at_eof())
                await link.stop()

    async def test_only_local_neighbours(self):
        node = Node()
        link = await self.link(node)
        writer = mock.Mock()
        for address in ('8.8.8.8', '2001:db8::1'):
            writer.get_extra_info.return_value = (address, 4000)
            await link._accept(None, writer)
        self.assertEqual(2, writer.transport.abort.call_count)
        self.assertFalse(node.opened)

    async def test_node_that_wants_no_link(self):
        link = await self.link(Node(full=True))
        reader, _ = await self.connect(link)
        async with asyncio.timeout(1):
            self.assertEqual(b'', await reader.read())

    async def test_stop_during_an_encounter(self):
        node = Node()
        link = await self.link(node)
        reader, _ = await self.connect(link)
        await until(lambda: node.opened)
        async with asyncio.timeout(4):
            await link.stop()
            try:
                self.assertEqual(b'', await reader.read())
            except ConnectionError:
                pass
        self.assertEqual(1, node.opened[0][3].ended)
        self.assertFalse(link._active)
        with self.assertRaises(OSError):
            await self.connect(link)


class WithoutLibraryTest(Case):
    async def test_state(self):
        with mock.patch.dict(sys.modules, {'zeroconf': None, 'zeroconf.asyncio': None}):
            link = await self.link(Node())
            self.assertEqual('unsupported', link.state)
            self.assertFalse(link._servers)
            await link.stop()
            self.assertEqual('off', link.state)


if __name__ == '__main__':
    unittest.main()
