# SPDX-License-Identifier: GPL-3.0-or-later
"""Scripted peers and full encounter over an in-memory Bleak client."""
import asyncio
import inspect
import random
import sys
import time
import unittest
from collections import deque
from types import SimpleNamespace
from unittest.mock import patch

from dropnet_node.api import LinkKind, Outcome
from dropnet_node.encounter import Encounter
from dropnet_node.links.bluetooth import BluetoothLink, _status
from dropnet_node.links.framing import RX, SERVICE, TX, Framing
from memory import HOUR, MemoryNode, fake_envelope

ADDRESS = 'AA:BB:CC:DD:EE:FF'


class Echo:
    closed = None
    ended = 0

    def start(self):
        self.queue = deque()

    def received(self, frame):
        self.queue.append(frame)

    def poll(self):
        return self.queue.popleft() if self.queue else None

    def tick(self):
        self.queue.append(b'last')
        self.closed = 'done'

    def end(self):
        self.ended += 1
        return Outcome.IDLE


class Node:
    def __init__(self, factory=Echo):
        self.factory = factory
        self.opened = []

    def open(self, initiator, neighbour, kind):
        session = self.factory()
        self.opened.append((initiator, neighbour, kind, session))
        return session


class RealSession:
    def __init__(self, memory):
        self.engine = Encounter(memory, True, HOUR)
        self.ended = 0

    @property
    def closed(self):
        return self.engine.closed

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
        return Outcome.MOVED if self.engine.complete else Outcome.FAILED


class Scanner:
    def __init__(self, seen, service_uuids, **options):
        self.seen = seen
        self.services = service_uuids

    async def start(self):
        pass

    async def stop(self):
        pass


class Client:
    def __init__(self, peer):
        self.peer = Encounter(peer, False, HOUR)
        self.codec = Framing(23)
        self.services = self
        self.rx = SimpleNamespace(max_write_without_response_size=20, properties=['write'])
        self.tx = SimpleNamespace(properties=['notify'])
        self.values = []
        self.is_connected = False
        self.mtu_size = 517

    def get_service(self, uuid):
        return self if uuid == SERVICE else None

    def get_characteristic(self, uuid):
        return {RX: self.rx, TX: self.tx}[uuid]

    async def connect(self):
        self.is_connected = True

    async def start_notify(self, char, callback):
        if char is self.tx:
            self.callback = callback
            self.peer.start(time.monotonic())

    async def write_gatt_char(self, char, value, response):
        if char is not self.rx or not response:
            raise ValueError
        self.values.append(value)
        if (frame := self.codec.feed(value)) is not None:
            self.peer.receive(frame, time.monotonic())
            while (frame := self.peer.poll(time.monotonic())) is not None:
                for v in self.codec.split(frame):
                    self.callback(self.tx, bytearray(v))

    async def disconnect(self):
        self.is_connected = False


class BluetoothTest(unittest.IsolatedAsyncioTestCase):
    async def test_encounter(self):
        a, b = MemoryNode(), MemoryNode()
        a.add(fake_envelope(random.Random(11), bytes(16)))
        b.add(fake_envelope(random.Random(22), bytes([42]) * 16))
        session, client = RealSession(a), Client(b)
        logs = []
        link = BluetoothLink(Node(lambda: session), logs.append)
        options = {}

        def create_client(*args, **kwargs):
            options.update(kwargs)
            return client

        fake = SimpleNamespace(BleakClient=create_client)
        async with asyncio.timeout(2):
            await link._central(fake, SimpleNamespace(address=ADDRESS))
        self.assertIs(options['pair'], False)
        self.assertTrue(client.peer.complete)
        self.assertTrue(session.engine.complete)
        self.assertEqual(len(a.envelopes), 2)
        self.assertEqual({e.raw for e in a.envelopes.values()}, {e.raw for e in b.envelopes.values()})
        self.assertEqual(max(map(len, client.values)), 20)
        self.assertFalse(client.is_connected)
        self.assertEqual(session.ended, 1)
        initiator, label, kind, _ = link.node.opened[0]
        self.assertTrue(initiator)
        self.assertEqual(kind, LinkKind.BLUETOOTH)
        self.assertEqual(link._label(ADDRESS), label)
        self.assertNotEqual(label, ADDRESS)
        self.assertNotIn(ADDRESS, str(logs))
        self.assertNotIn(label, str(logs))
        self.assertIn('mtu=23', logs[0])
        self.assertIsNone(link._claim(ADDRESS, True))

    async def test_scan_filter_and_stop(self):
        scans = []

        class FakeScanner(Scanner):
            async def start(self):
                scans.append(self)
                self.seen(SimpleNamespace(address='wrong'), SimpleNamespace(service_uuids=[]))
                self.seen(SimpleNamespace(address=ADDRESS), SimpleNamespace(service_uuids=[SERVICE]))

            async def stop(self):
                self.stopped = True

        link = BluetoothLink(Node(lambda: None))
        client = Client(MemoryNode())
        fake = SimpleNamespace(BleakScanner=FakeScanner, BleakClient=lambda *args, **kwargs: client)
        for platform in ('darwin', 'win32'):
            with patch.dict(sys.modules, bleak=fake), patch.object(sys, 'platform', platform):
                await link.start()
                await link.start()
                self.assertEqual(link.state, 'scan_only')
                async with asyncio.timeout(1):
                    while not link._labels:
                        await asyncio.sleep(.01)
                self.assertEqual(list(link._labels), [ADDRESS])
                self.assertEqual(scans[-1].services, [SERVICE])
                self.assertEqual(len(inspect.signature(scans[-1].seen).parameters), 2)
                self.assertTrue(scans[-1].stopped)
                self.assertFalse(client.is_connected)
                self.assertFalse(client.values)
                await link.stop()
                self.assertEqual(link.state, 'off')
        self.assertEqual(len(scans), 2)

    async def test_tick_drains_before_close(self):
        meeting = BluetoothLink(Node())._claim('a')
        self.assertTrue(meeting.open(23))
        values = []

        async def send(value):
            values.append(value)

        await asyncio.wait_for(meeting.run(send), 2)
        meeting.finish()
        meeting.finish()
        self.assertEqual(values, [b'\x80last', b'\x80'], 'a peripheral asks the central to disconnect')
        self.assertEqual(meeting.session.ended, 1)

        meeting = BluetoothLink(Node())._claim('b', True)
        self.assertTrue(meeting.open(23))
        values.clear()
        await asyncio.wait_for(meeting.run(send), 2)
        self.assertEqual(values, [b'\x80last'], 'a central just disconnects')

    async def test_one_frame_at_a_time(self):
        meeting = BluetoothLink(Node())._claim('a')
        meeting.open(23)
        for i in range(3):
            meeting.receive(bytes([0x80 + i]) + b'frame')
        left = []

        async def send(value):
            left.append(len(meeting.session.queue))
            await asyncio.sleep(0)
            if len(left) == 3:
                meeting.abort()

        await asyncio.wait_for(meeting.run(send), 1)
        self.assertEqual(left, [2, 1, 0], 'the session keeps what has not left yet')

    async def test_broken_input_stops_the_frame_being_sent(self):
        meeting = BluetoothLink(Node())._claim('a')
        meeting.open(23)
        meeting.receive(b'\x00' + bytes(19))
        meeting.receive(b'\x81' + bytes(19))
        values = []

        async def send(value):
            values.append(value)
            meeting.receive(b'\x80wrong counter')

        await asyncio.wait_for(meeting.run(send), 1)
        meeting.finish()
        self.assertEqual(values, [b'\x00' + bytes(19), b'\x80'])
        self.assertEqual(meeting.sent, 0)

    async def test_late_notification_does_not_discard_last_frames(self):
        meeting = BluetoothLink(Node())._claim('a')
        meeting.open(23)
        meeting.receive(b'\x80first')
        meeting.session.tick()
        values = []

        async def send(value):
            values.append(value)
            self.assertFalse(meeting.receive(b'\x81late'))

        await asyncio.wait_for(meeting.run(send), .5)
        meeting.finish()
        self.assertEqual(values, [b'\x80first', b'\x81last', b'\x80'])

    async def test_disconnect_interrupts_blocked_send(self):
        meeting = BluetoothLink(Node())._claim('a')
        meeting.open(23)
        meeting.receive(b'\x80x')

        async def blocked(value):
            meeting.abort()
            await asyncio.Future()

        await asyncio.wait_for(meeting.run(blocked), .5)
        meeting.finish()
        self.assertEqual(meeting.session.ended, 1)

    async def test_limit_and_collision(self):
        link = BluetoothLink(Node())
        self.assertIsNotNone(link._claim('a', True))
        self.assertIsNone(link._claim('A'))
        self.assertIsNone(link._claim('b', True))
        for i in range(15):
            self.assertIsNotNone(link._claim(str(i)))
        self.assertIsNone(link._claim('b'))

    async def test_reserve_outgoing_slot_while_incoming_links_close(self):
        link = BluetoothLink(Node())
        for i in range(15):
            self.assertIsNotNone(link._claim(str(i)))
        self.assertIsNone(link._claim('extra'))
        self.assertIsNotNone(link._claim('ours', True))

    async def test_pauses_only_for_our_calls(self):
        link = BluetoothLink(Node())
        for state, duration in [('on', 900), ('scan_only', 300)]:
            link.state = state
            incoming = link._claim(state)
            incoming.open(23)
            incoming.finish()
            link.offer_changed()
            revision = link._revision
            outgoing = link._claim(state, True)
            self.assertIsNotNone(outgoing)
            if state == 'on':
                link.offer_changed()  # during connection setup
            outgoing.open(23)
            if state == 'scan_only':
                link.offer_changed()  # during frame exchange
            outgoing.finish()
            now = time.monotonic()
            self.assertTrue(link._pauses.blocked(state.upper(), now + duration - 1, revision))
            self.assertFalse(link._pauses.blocked(state.upper(), now + duration + 4, revision))
            self.assertTrue(link._pauses.blocked(state.upper(), now + 9, link._revision))
            self.assertFalse(link._pauses.blocked(state.upper(), now + 14, link._revision))

    def test_errors(self):
        for reason, expected in [('DENIED_BY_USER', 'denied'), ('NO_BLUETOOTH', 'no_adapter'),
                                 ('POWERED_OFF', 'off'), ('NO_BLE_CENTRAL_ROLE', 'unsupported')]:
            self.assertEqual(_status(SimpleNamespace(reason=SimpleNamespace(name=reason))), expected)
