# SPDX-License-Identifier: GPL-3.0-or-later
"""Scripted peers and full encounter over an in-memory Bleak client."""
import asyncio
import inspect
import io
import logging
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
    async def test_library_paths_cannot_reach_root_or_backend_handlers(self):
        private = '/org/bluez/hci0/dev_AA_BB_CC_DD_EE_FF'
        output = io.StringIO()
        handler = logging.StreamHandler(output)
        backend = logging.getLogger('bleak.backends.bluezdbus.client')
        manager = logging.getLogger('bleak.backends.bluezdbus.manager')
        bus = logging.getLogger('dbus_fast.aio.message_bus')
        other = logging.getLogger('outside')

        class Noisy(Scanner):
            async def start(self):
                backend.warning('Failed to cancel connection (%s)', private)

            async def stop(self):
                try:
                    raise ValueError(private)
                except ValueError:
                    bus.warning('D-Bus failure', exc_info=True)

        a, b = BluetoothLink(Node()), BluetoothLink(Node())
        with (patch.dict(sys.modules, bleak=SimpleNamespace(BleakScanner=Noisy)),
              patch.object(sys, 'platform', 'win32'), patch.object(logging.root, 'handlers', [handler]),
              patch.object(backend, 'handlers', [handler])):
            try:
                await a.start()
                await b.start()
                await a.stop()
                manager.warning('StopDiscovery failed at %s', private)
                other.warning('visible')
            finally:
                await b.stop()
                await a.stop()
            self.assertEqual(output.getvalue(), 'visible\n')
            backend.warning('restored')
            self.assertIn('restored', output.getvalue())

    async def test_only_final_writes_need_responses_with_command_support(self):
        for system, mtu in (('linux', 23), ('linux', 185), ('linux', 517), ('win32', 185), ('darwin', 185)):
            with self.subTest(system=system, mtu=mtu):
                memory = MemoryNode()
                memory.add(fake_envelope(random.Random(11), bytes(16), size=1013))
                session = RealSession(memory)
                client = Client(MemoryNode())
                client.rx.max_write_without_response_size = mtu - 3
                client.rx.properties.append('write-without-response')
                responses = []

                async def write(char, value, response):
                    responses.append(response)
                    await Client.write_gatt_char(client, char, value, True)

                client.write_gatt_char = write
                link = BluetoothLink(Node(lambda: session))
                fake = SimpleNamespace(BleakClient=lambda *a, **k: client)
                with patch.object(sys, 'platform', system):
                    await asyncio.wait_for(link._central(fake, SimpleNamespace(address=ADDRESS)), 1)
                self.assertTrue(client.peer.complete and session.engine.complete)
                if system == 'darwin':
                    self.assertTrue(all(responses))
                else:
                    self.assertEqual(responses, [bool(v[0] & 128) for v in client.values])
                    self.assertTrue(responses[-1])
                    self.assertGreater(len(responses), sum(responses))
                self.assertEqual(max(map(len, client.values)), min(mtu - 3, 512))

    async def test_late_central_mtu_takes_effect_on_the_next_frame(self):
        memory = MemoryNode()
        memory.add(fake_envelope(random.Random(11), bytes(16)))
        session = RealSession(memory)
        client = Client(MemoryNode())

        async def write(char, value, response):
            client.rx.max_write_without_response_size = 514
            await Client.write_gatt_char(client, char, value, response)

        client.write_gatt_char = write
        fake = SimpleNamespace(BleakClient=lambda *a, **k: client)
        link = BluetoothLink(Node(lambda: session))
        await asyncio.wait_for(link._central(fake, SimpleNamespace(address=ADDRESS)), 1)
        self.assertTrue(client.peer.complete and session.engine.complete)
        self.assertEqual([len(v) for v in client.values[:2]], [20, 8])
        self.assertIn(503, map(len, client.values))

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

    async def central(self, kind, memory=None):
        """One outgoing call through a fake client that is handed the callback for a lost link."""
        session = RealSession(MemoryNode())
        logs = []
        link = BluetoothLink(Node(lambda: session), logs.append)
        client = kind(memory or MemoryNode())

        def create_client(device, gone, **options):
            client.gone = lambda: gone(client)
            return client

        async with asyncio.timeout(2):
            await link._central(SimpleNamespace(BleakClient=create_client), SimpleNamespace(address=ADDRESS))
        return link, session, client, logs

    async def test_attempts_given_up_inside_connect_do_not_lose_the_call(self):
        class Retrying(Client):
            async def connect(self):
                # Bleak on Linux: "le-connection-abort-by-local", reported as a disconnection, then a new attempt.
                for _ in range(2):
                    self.gone()
                    await asyncio.sleep(0)
                await super().connect()

        peer = MemoryNode()
        peer.add(fake_envelope(random.Random(22), bytes([42]) * 16))
        link, session, client, logs = await self.central(Retrying, peer)
        self.assertTrue(session.engine.complete)
        self.assertTrue(client.peer.complete)
        self.assertEqual(len(session.engine.node.envelopes), 1, 'the envelope of the peer was taken')
        self.assertIn('moved', logs[0])
        self.assertFalse(client.is_connected)

    async def test_link_lost_before_connect_returns_opens_nothing(self):
        class Dropped(Client):
            async def connect(self):
                await super().connect()
                self.gone()
                self.is_connected = False

        link, session, client, logs = await self.central(Dropped)
        self.assertFalse(link.node.opened)
        self.assertFalse(client.values)
        self.assertIn('failed', logs[0])

    async def test_link_lost_during_the_exchange_ends_the_call(self):
        class Falling(Client):
            async def write_gatt_char(self, char, value, response):
                self.gone()
                await asyncio.Future()

        link, session, client, logs = await self.central(Falling)
        self.assertEqual(len(link.node.opened), 1)
        self.assertEqual(session.ended, 1)
        self.assertFalse(session.engine.complete)
        self.assertIn('failed', logs[0])
        self.assertFalse(client.is_connected)

    async def test_close_during_subscription_prevents_hello(self):
        class Refusing(Client):
            async def start_notify(self, char, callback):
                await super().start_notify(char, callback)
                callback(char, bytearray([0x80]))

        link, _, client, _ = await self.central(Refusing)
        self.assertFalse(link.node.opened or client.values or client.is_connected)

    async def test_recent_peer_yields_to_another_advertiser(self):
        class SameOrder(Scanner):
            async def start(self):
                for address in ('A', 'B', 'C'):
                    self.seen(SimpleNamespace(address=address), SimpleNamespace(service_uuids=[SERVICE], rssi=-50))

        link = BluetoothLink(Node())
        link._started = asyncio.Event()
        fake = SimpleNamespace(BleakScanner=SameOrder)
        # Longer than one step of the Windows clock, about 16 ms. Real windows last at least a second.
        chosen = [(await link._window(fake, None, .05)).address for _ in range(6)]
        self.assertEqual(chosen, list('ABCABC'))

    async def test_scan_period_is_opt_in_and_keeps_default_boost(self):
        for moving, expected in ((False, [1, 9, 1, 4, 4]), (True, [.62, 3.38, .62, 3.38, .62])):
            link = BluetoothLink(Node(), scan_every_4s=moving)
            times = []

            async def window(bleak, radio, duration):
                times.append(duration)
                if len(times) == 5:
                    raise asyncio.CancelledError
                return object() if len(times) == 3 else None

            async def wait(seconds):
                times.append(seconds)

            async def central(*args):
                pass

            with patch.object(link, '_window', window), patch.object(link, '_central', central), \
                    patch.object(asyncio, 'sleep', wait), self.assertRaises(asyncio.CancelledError):
                await link._scan(object(), None)
            self.assertEqual(times, expected)

    async def test_no_role_is_reported_without_trying_to_scan(self):
        link = BluetoothLink(Node())
        link._started = asyncio.Event()
        radio = SimpleNamespace(no_calls='no central role', state='scan_only')
        with patch.object(asyncio, 'sleep', side_effect=asyncio.CancelledError), self.assertRaises(asyncio.CancelledError):
            await link._scan(object(), radio)
        self.assertEqual(link.state, 'no_roles')

    async def test_scan_filter_and_stop(self):
        scans = []

        class FakeScanner(Scanner):
            async def start(self):
                scans.append(self)
                self.seen(SimpleNamespace(address='wrong'), SimpleNamespace(service_uuids=[], rssi=-60))
                # Known only because it called us: our service is listed, but nothing was heard on the air.
                self.seen(SimpleNamespace(address='caller'), SimpleNamespace(service_uuids=[SERVICE], rssi=-127))
                self.seen(SimpleNamespace(address=ADDRESS), SimpleNamespace(service_uuids=[SERVICE], rssi=-60))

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

    async def test_central_waits_for_current_response_on_close_marker(self):
        meeting = BluetoothLink(Node())._claim('a', True)
        meeting.open(23)
        meeting.receive(b'\x80first')
        meeting.receive(b'\x81next')
        confirmed = []

        async def send(value):
            meeting.receive(b'\x80')
            await asyncio.sleep(.02)
            confirmed.append(value)

        await asyncio.wait_for(meeting.run(send), .5)
        self.assertEqual(confirmed, [b'\x80first'])

    async def test_connect_cleanup_has_a_deadline(self):
        with patch('dropnet_node.links.bluetooth.SETUP_SECONDS', .02), \
                patch('dropnet_node.links.bluetooth.CLEANUP_SECONDS', .02):
            await self._check_connect_cleanup()

    async def test_connect_cleanup_after_late_wakeup(self):
        # Check both absolute deadlines, including a loop asleep through one or both.
        for wakeups in ((0, 14.9, 15.1, 19.9, 20.1), (0, 19, 20.1), (0, 21)):
            with self.subTest(wakeups=wakeups):
                await self._check_connect_cleanup(wakeups)

    async def _check_connect_cleanup(self, wakeups=None):
        cleaning = asyncio.Event()

        class Stuck(Client):
            async def connect(self):
                try:
                    await asyncio.Future()
                finally:
                    cleaning.set()
                    await asyncio.Future()  # cancelling Connect itself needs a D-Bus reply

        client = Stuck(MemoryNode())
        link = BluetoothLink(Node())
        fake = SimpleNamespace(BleakClient=lambda *args, **kwargs: client)
        task = asyncio.create_task(link._central(fake, SimpleNamespace(address=ADDRESS)))
        try:
            if wakeups is None:
                await asyncio.wait([task], timeout=.3)
            else:
                loop = asyncio.get_running_loop()
                start = now = loop.time()
                with patch.object(loop, 'time', lambda: now), \
                        patch.object(loop, 'slow_callback_duration', float('inf')):
                    for elapsed in wakeups:
                        now = start + elapsed
                        for _ in range(6):  # drain callbacks without advancing time
                            await asyncio.sleep(0)
                        self.assertEqual(cleaning.is_set(), elapsed >= 15)
                        self.assertEqual(task.done(), elapsed >= 20)
            self.assertTrue(cleaning.is_set())
            self.assertTrue(task.done())
            task.result()
            self.assertEqual(task.cancelling(), 0)
            self.assertFalse(link._active)
        finally:
            if not task.done():
                task.cancel()
                await asyncio.sleep(0)
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    async def test_rejected_frame_interrupts_blocked_send(self):
        session = RealSession(MemoryNode())
        meeting = BluetoothLink(Node(lambda: session))._claim('a', True)
        meeting.open(23)

        async def send(value):
            meeting.receive(b'\x80x')  # valid framing, invalid protocol frame
            await asyncio.Future()

        await asyncio.wait_for(meeting.run(send), .5)
        self.assertTrue(session.closed.startswith('error:'))
        self.assertEqual(meeting.sent, 0)

    async def test_timeout_interrupts_a_blocked_frame(self):
        class Silent(Echo):
            def tick(self):
                self.closed = 'silence'

        meeting = BluetoothLink(Node(Silent))._claim('a')
        meeting.open(23)
        meeting.receive(b'\x80x')
        values = []

        async def send(value):
            values.append(value)
            if value != b'\x80':
                await asyncio.Future()

        await asyncio.wait_for(meeting.run(send), 2)
        self.assertEqual(values, [b'\x80x', b'\x80'])
        self.assertEqual(meeting.sent, 0)

    async def test_peripheral_still_requests_disconnect_after_write_timeout(self):
        meeting = BluetoothLink(Node())._claim('a')
        meeting.open(23)
        meeting.receive(b'\x80x')
        sent = []

        async def send(value):
            if value != b'\x80':
                raise TimeoutError
            sent.append(value)

        await asyncio.wait_for(meeting.run(send), .5)
        self.assertEqual(sent, [b'\x80'])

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
