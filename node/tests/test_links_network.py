# SPDX-License-Identifier: GPL-3.0-or-later
"""TCP and mDNS inside this computer: whole encounters, hostile neighbours, who calls whom."""
import asyncio
import importlib.util
import random
import secrets
import sys
import time
import unittest
from unittest import mock

from dropnet_node.api import LinkKind, Outcome
from dropnet_node.encounter import Encounter, Limits
from dropnet_node.links import network
from dropnet_node.links.network import NetworkLink, parse_peer
from memory import HOUR, MemoryNode, fake_envelope

network.SERVICE = f'_dn{secrets.token_hex(5)}._tcp.local.'  # other tests may run at the same time
ZEROCONF = importlib.util.find_spec('zeroconf') is not None
needs_zeroconf = unittest.skipUnless(ZEROCONF, 'needs zeroconf')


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
    def __init__(self, count=0, seed=0, limits=Limits(total_seconds=300), full=False):
        rng = random.Random(seed)
        self.memory = MemoryNode()
        self.limits, self.full, self.opened = limits, full, []
        for _ in range(count):
            self.memory.add(fake_envelope(rng, rng.randbytes(16), size=1013))

    def open(self, initiator, neighbour, kind):
        if self.full:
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
        return link

    async def connect(self, link):
        reader, writer = await asyncio.open_connection('127.0.0.1', link.port)
        self.addCleanup(writer.close)
        return reader, writer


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
            return ifaddr.Adapter(name, name, [ifaddr.IP(a, 24, name) for a in addresses], 1)

        found = [adapter('eth0', '192.168.1.5', '93.184.216.34', ('fe80::1', 0, 2), ('2001:db8::1', 0, 0)),
                 adapter('lo', '127.0.0.1'), adapter('tun0', '10.8.0.2'), adapter('docker0', '172.17.0.1')]
        with mock.patch('ifaddr.get_adapters', return_value=found):
            self.assertEqual(['192.168.1.5', 'fe80::1%2'], network.local_addresses())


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
        self.assertNotEqual(name, link.name)

    async def test_address_written_by_the_user(self):
        a, b = Node(3, 1), Node(2, 2)
        other = await self.link(b)
        with mock.patch.dict(sys.modules, {'zeroconf': None, 'zeroconf.asyncio': None}):
            link = await self.link(a, peers=[('127.0.0.1', other.port)])
            self.assertEqual('unsupported', link.state)
            self.assertFalse(link._servers)
            await until(lambda: len(a.memory.envelopes) == 5)

    async def test_a_new_network_gets_a_new_name_and_keeps_the_port(self):
        with mock.patch.object(network, 'LOOK_SECONDS', .05), \
                mock.patch.object(network, 'local_addresses', return_value=[]) as addresses:
            link = NetworkLink(Node())
            self.addAsyncCleanup(link.stop)
            await link.start()
            self.assertEqual('no_adapter', link.state)
            addresses.return_value = ['127.0.0.1']
            await until(lambda: link.state == 'on')
            name, port = link.name, link.port
            addresses.return_value = ['127.0.0.1', '127.0.0.2']
            await until(lambda: link.name != name)
            self.assertEqual({'127.0.0.1', '127.0.0.2'}, set(link._servers))
            self.assertEqual(port, link.port)
            addresses.return_value = ['127.0.0.2']
            await until(lambda: set(link._servers) == {'127.0.0.2'})
            with self.assertRaises(OSError):
                await asyncio.open_connection('127.0.0.1', port)


@needs_zeroconf
class AnnouncementTest(Case):
    async def announced(self, link, **changes):
        """What the link makes of an announcement."""
        fields = {'addresses': ['127.0.0.1'], 'port': 4000, 'properties': {b'v': b'4'}, 'answers': True, **changes}

        class Info:
            port, properties = fields['port'], fields['properties']

            def __init__(self, service, name):
                pass

            async def async_request(self, zeroconf, timeout):
                return fields['answers']

            def parsed_scoped_addresses(self):
                return fields['addresses']

        name = fields.get('name', 'f' * 16 + '.' + network.SERVICE)
        with mock.patch('zeroconf.asyncio.AsyncServiceInfo', Info):
            await link._resolve(None, name)
        return link._found.pop(name, None)

    async def test_what_is_called(self):
        link = NetworkLink(Node())
        link.name = '8' * 16 + '.' + network.SERVICE
        good = {'addresses': ['fe80::1%2', '192.168.1.5']}
        self.assertEqual(['192.168.1.5', 'fe80::1%2'], (await self.announced(link, **good)).addresses)
        self.assertEqual(['10.0.0.1'], (await self.announced(link, addresses=['8.8.8.8', '10.0.0.1'])).addresses)
        for bad in ({'addresses': ['127.0.0.1']}, {'addresses': ['::1']}, {'addresses': ['8.8.8.8']},
                    {'addresses': ['2001:db8::1']}, {'addresses': ['nonsense']}, {'addresses': []},
                    {**good, 'port': 631}, {**good, 'port': None}, {**good, 'properties': {}},
                    {**good, 'properties': {b'v': b'5'}}, {**good, 'properties': {}, 'answers': False}):
            with self.subTest(bad):
                self.assertIsNone(await self.announced(link, **bad))

    async def test_many_announcements(self):
        link = NetworkLink(Node(), loopback=True)
        for i in range(network.MAX_FOUND + 20):
            link._found[str(i)] = network._Found(str(i), ['127.0.0.1'], 4000, 0)
            await self.announced(link, name=f'{i}x')
        self.assertLessEqual(len(link._found), network.MAX_FOUND + 20)
        changed = mock.Mock()
        changed.name = 'Added'
        with mock.patch.object(link, '_resolve', lambda *_: asyncio.sleep(60)):
            for i in range(200):
                link._seen(None, network.SERVICE, str(i), changed)
        self.assertEqual(network.MAX_FOUND, len(link._resolving))
        for task in link._resolving:
            task.cancel()

    async def test_the_smaller_name_calls_first(self):
        link = NetworkLink(Node(), loopback=True)
        link.name = '8' * 16 + '.' + network.SERVICE
        now = time.monotonic()
        larger = await self.announced(link, name='9' * 16 + '.' + network.SERVICE)
        smaller = await self.announced(link, name='7' * 16 + '.' + network.SERVICE)
        self.assertTrue(link._due(larger, now + 1))
        self.assertFalse(link._due(smaller, now + 1))
        self.assertTrue(link._due(smaller, now + network.YIELD_SECONDS + 1), 'the other side may be unable to call')
        # The same after a pause.
        link._pauses.record('127.0.0.1', now, 0, Outcome.IDLE)
        self.assertFalse(link._due(larger, now + 9))
        self.assertTrue(link._due(larger, now + 11))
        self.assertFalse(link._due(smaller, now + 11))
        self.assertTrue(link._due(smaller, now + 11 + network.YIELD_SECONDS))

    async def test_own_announcement(self):
        link = NetworkLink(Node(), loopback=True)
        link.name = 'me'
        changed = mock.Mock()
        changed.name = 'Added'
        link._seen(None, network.SERVICE, 'me', changed)
        self.assertFalse(link._resolving)

    async def test_announcing_the_address_of_a_neighbour_does_not_keep_it_away(self):
        async def hostile(reader, writer):
            writer.write(b'\x00\x01x')
            writer.close()
        server = await asyncio.start_server(hostile, '127.0.0.1', 0)
        self.addCleanup(server.close)
        link = NetworkLink(Node(), loopback=True)
        for port in (server.sockets[0].getsockname()[1], 1):
            await link._reach(network._Found('false', ['127.0.0.1'], port, 0))
            now = time.monotonic()
            self.assertTrue(link._pauses.blocked('false', now, 0))
            self.assertTrue(link._due(network._Found('good', ['127.0.0.1'], 4000, 0), time.monotonic()))


@needs_zeroconf
class HostileTest(Case):
    async def test_false_lengths(self):
        node = Node()
        link = await self.link(node)
        for data in (b'\x00\x00', b'\x04\x01' + bytes(1025), b'\xff\xff', b'\x00\x01\x63', b'GET / HTTP/1.1\r\n\r\n'):
            with self.subTest(data[:4]):
                before = len(node.opened)
                reader, writer = await self.connect(link)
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

        others = {str(i): None for i in range(network.MAX_LINKS)}
        with mock.patch.object(link, '_active', others):
            reader, _ = await self.connect(link)
            async with asyncio.timeout(1):
                self.assertEqual(b'', await reader.read(), 'no more links than the limit')
        self.assertEqual(1, len(node.opened))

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
