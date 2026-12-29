# SPDX-License-Identifier: GPL-3.0-or-later
"""Exercise the actual D-Bus messages and descriptor passing, with a fake daemon."""
import asyncio
import importlib.util
import os
import shutil
import socket
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from dropnet_node.api import Outcome
from dropnet_node.links.bluetooth import BluetoothLink
from dropnet_node.links.framing import RX, SERVICE, TX
from scripts.bluetooth_check import EmptyNode
from test_links_bluetooth import ADDRESS, Client, Node, Scanner

if sys.platform == 'linux':
    try:
        from dbus_fast import Message, Variant
    except ImportError as missing:
        raise unittest.SkipTest('needs dbus-fast') from missing
    from dbus_fast.aio import MessageBus
    from bluez_fake import FakeBlueZ, options
    from dropnet_node.links.bluez import ADAPTER, BLUEZ, CHAR, DEVICE, NOTIFY, OBJECTS, PROPS, SERVICE_PATH, WRITE, BlueZ


async def wait_for(predicate):
    async with asyncio.timeout(5):
        while not predicate():
            await asyncio.sleep(.01)


async def read(sock):
    return await asyncio.wait_for(asyncio.get_running_loop().sock_recv(sock, 513), 1)


needs_bleak = unittest.skipUnless(importlib.util.find_spec('bleak'), 'needs Bleak')


@unittest.skipUnless(sys.platform == 'linux' and shutil.which('dbus-daemon'), 'needs Linux and dbus-daemon')
class BlueZTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.fake = FakeBlueZ()
        await self.fake.start()
        self.addAsyncCleanup(self.fake.stop)
        self.events = []
        self.link = BluetoothLink(Node(), self.events.append)
        self.radio = BlueZ(self.link, bus_address=self.fake.address)
        self.addAsyncCleanup(self.radio.stop)

    async def subscribe(self, *args):
        sock = await self.fake.subscribe(*args)
        self.addCleanup(sock.close)
        return sock

    async def test_registration(self):
        await self.radio.start()
        self.assertEqual(self.radio.state, 'on')
        self.assertEqual(self.fake.calls, ['GetManagedObjects', 'RegisterApplication', 'RegisterAdvertisement'])
        adv = await self.fake.advert()
        self.assertEqual({k: v.value for k, v in adv.items()},
                         {'Type': 'peripheral', 'ServiceUUIDs': [SERVICE], 'MinInterval': 250, 'MaxInterval': 500})
        self.assertEqual([adv[k].signature for k in ('MinInterval', 'MaxInterval')], ['u', 'u'])
        objects = await self.fake.objects()
        self.assertEqual(objects[SERVICE_PATH][BLUEZ + '.GattService1']['UUID'].value, SERVICE)
        self.assertEqual(objects[NOTIFY][CHAR]['UUID'].value, TX)
        self.assertEqual(objects[WRITE][CHAR]['UUID'].value, RX)
        self.assertEqual(objects[NOTIFY][CHAR]['Flags'].value, ['notify'])
        self.assertFalse(objects[NOTIFY][CHAR]['NotifyAcquired'].value)
        self.assertEqual(set(objects[WRITE][CHAR]['Flags'].value), {'write', 'write-without-response', 'authorize'})
        self.assertTrue(await self.radio.connected('AA:BB:CC:DD:EE:FF'))
        await self.radio.stop()
        self.assertEqual(self.fake.calls[-2:], ['UnregisterAdvertisement', 'UnregisterApplication'])
        self.assertNotIn('Disconnect', self.fake.calls)
        self.assertNotIn('Set', self.fake.calls)

    async def test_only_daemon_can_write(self):
        await self.radio.start()
        outsider = await MessageBus(bus_address=self.fake.address).connect()
        try:
            msg = Message(destination=self.fake.client, path=WRITE, interface=CHAR, member='WriteValue',
                          signature='aya{sv}', body=[b'\x80a', {}])
            reply = await asyncio.wait_for(outsider.call(msg), 1)
            self.assertEqual(reply.error_name, 'org.freedesktop.DBus.Error.AccessDenied')
            self.assertFalse(self.link.node.opened)
        finally:
            outsider.disconnect()

    async def test_prefer_powered_adapter_that_can_use_both_roles_together(self):
        call = self.radio._call

        async def adapters(path, interface, member, *args):
            result = await call(path, interface, member, *args)
            if member == 'GetManagedObjects':
                objects, = result
                first = next(iter(objects.values()))
                first[ADAPTER]['Roles'] = Variant('as', ['central', 'peripheral'])
                objects['/org/bluez/hci1'] = {**first, ADAPTER: {
                    'Powered': Variant('b', True), 'Roles': Variant('as', ['central', 'peripheral', 'central-peripheral'])}}
            return result

        with patch.object(self.radio, '_call', adapters):
            await self.radio.start()
        self.assertEqual(self.radio.adapter, 'hci1')
        self.assertNotIn('Set', self.fake.calls)

    async def test_unavailable_snapshot_disables_removal_only(self):
        await self.radio.start()
        await self.radio.before_scan()
        self.fake.device(255)
        with patch.object(self.radio, '_call', side_effect=TimeoutError):
            await self.radio.before_scan()
            self.assertTrue(await self.radio.connected(ADDRESS))
        await self.radio.forget(ADDRESS)
        self.assertNotIn('RemoveDevice', self.fake.calls)

    async def test_privacy_uses_current_settings_only(self):
        reported = []
        self.link.on_privacy = reported.append
        self.radio.bus_address = None  # the bus itself is already bound to the private daemon
        with patch('subprocess.run') as run:
            run.return_value.stdout = b'supported settings: privacy\n  current settings: powered le ll-privacy\n'
            await self.radio.start()
            self.assertEqual(reported, [False])
            self.assertEqual(run.call_args.args[0][1:], ['-i', '0', 'info'])
            from dropnet_node.links.bluez import _address_privacy
            run.return_value.stdout = b'current settings: powered le privacy\n'
            self.assertIs(_address_privacy('hci1'), True)
            run.return_value.stdout = b'supported settings: privacy\n'
            self.assertIsNone(_address_privacy('hci1'))
            run.side_effect = PermissionError
            self.assertIsNone(_address_privacy('hci1'))

    async def test_no_subscription_wakes_scanner_and_outgoing_failure_allows_answer(self):
        await self.radio.start()
        self.link._started = asyncio.Event()
        path = self.fake.device(255, Connected=True)
        await self.fake.advert()
        self.radio._defer_until = 0
        await self.radio._yield_to_caller()
        idle, attempted = asyncio.Event(), asyncio.Event()

        async def window(*args):
            if not idle.is_set():
                idle.set()
                return None
            return SimpleNamespace(address=ADDRESS)

        def fail(*args, **kwargs):
            attempted.set()
            raise OSError

        with patch.object(self.link, '_window', window), patch('secrets.randbelow', return_value=0):
            task = asyncio.create_task(self.link._scan(SimpleNamespace(BleakClient=fail), self.radio))
            try:
                await asyncio.wait_for(idle.wait(), 1)
                self.fake.device(255, Connected=False)
                await asyncio.wait_for(attempted.wait(), 1)
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        self.assertIsNone(self.link._claim(ADDRESS, True))  # outgoing retry still paused
        self.fake.device(255, Connected=True)
        await self.subscribe(255)
        self.assertFalse(self.link.node.opened[0][0])
        self.fake.device(255, Connected=False)
        self.fake.remove(path)
        await self.fake.advert()
        self.assertEqual(sum('subscription=missing' in line for line in self.events), 1)
        self.assertNotIn(ADDRESS, str(self.events))
        self.assertNotIn(path, str(self.events))

    async def test_setup_defers_scan_and_other_call_until_subscription_or_loss(self):
        await self.radio.start()
        self.radio._setup_pause = 60  # only settlement should unblock this test
        self.link._started = asyncio.Event()
        self.fake.device(255)
        starts = []

        class Watch(Scanner):
            async def start(self):
                starts.append('scan')

        fake = SimpleNamespace(BleakScanner=Watch, BleakClient=lambda *a, **k: starts.append('call'))
        for i in (1, 2):
            self.fake.device(i, Connected=True)
            await self.fake.advert()  # flush preceding signals
            work = (self.link._window(fake, self.radio, .001) if i == 1 else
                    self.link._central(fake, SimpleNamespace(address=ADDRESS), self.radio))
            task = asyncio.create_task(work)
            try:
                settled = self.radio._settled
                with patch.object(settled, 'wait', wraps=settled.wait) as waiting:
                    await wait_for(lambda: waiting.await_count or task.done())
                    waiting.assert_awaited_once()
                self.assertEqual(starts, [] if i == 1 else ['scan'])
                if i == 1:
                    await self.subscribe(i)
                else:
                    self.fake.device(i, Connected=False)
                await asyncio.wait_for(task, .5)
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        self.assertEqual(starts, ['scan', 'call'])

    async def _connect_at(self, now, peers):
        # Timestamp only the synchronous handler. Keep real time for bus I/O.
        loop = asyncio.get_running_loop()
        connecting = self.radio._connecting

        def receive(path):
            with patch.object(loop, 'time', lambda: now):
                connecting(path)

        with patch.object(self.radio, '_connecting', receive):
            for i in peers:
                self.fake.device(i, Connected=True)
            await self.fake.advert()

    async def test_settled_waiter_does_not_forget_a_new_caller(self):
        await self.radio.start()
        first, second = (options(i, 23)['device'].value for i in (1, 2))
        self.radio._connecting(first)
        waiting = asyncio.create_task(self.radio._yield_to_caller())
        await asyncio.sleep(0)
        self.radio._settle(first)
        self.radio._connecting(second)
        await asyncio.wait_for(waiting, .5)
        self.assertEqual(self.radio._pending, {second})

    async def test_callers_share_one_bounded_setup_deadline(self):
        await self.radio.start()
        loop = asyncio.get_running_loop()
        now = loop.time()
        await self._connect_at(now, [1])
        deadline = self.radio._defer_until
        self.assertEqual(deadline, now + 1)  # missing Roles
        await self._connect_at(now + .75, range(2, 40))
        self.assertEqual(self.radio._defer_until, deadline)
        self.assertEqual(len(self.radio._pending), 16)
        self.assertEqual(len(self.radio._unsubscribed), 16)
        await asyncio.wait_for(self.radio.before_scan(), 1.5)
        self.assertGreaterEqual(loop.time(), deadline - .01)

    async def test_simultaneous_roles_have_a_shorter_setup_pause(self):
        call = self.radio._call

        async def dual(*args):
            result = await call(*args)
            if args[2] == 'GetManagedObjects':
                next(iter(result[0].values()))[ADAPTER]['Roles'] = Variant('as', ['central', 'central-peripheral'])
            return result

        with patch.object(self.radio, '_call', dual):
            await self.radio.start()
        self.link._claim(ADDRESS, True)
        self.fake.device(255, Connected=True)
        await self.fake.advert()
        self.assertFalse(self.radio._pending)
        now = asyncio.get_running_loop().time()
        await self._connect_at(now, [2])
        self.assertEqual(self.radio._defer_until, now + .25)
        self.fake.remove(self.fake.device(2))
        await self.fake.advert()
        self.assertFalse(self.radio._pending)

    async def test_private_channels(self):
        await self.radio.start()
        a, b = await self.subscribe(1), await self.subscribe(2, 517)
        self.assertIsNone(self.link._claim('aa:bb:cc:dd:ee:01', True))
        self.assertTrue(await self.fake.write(1, b'\x00part'))
        self.assertTrue(await self.fake.write(2, b'\x80' + bytes(511), 517, type=Variant('s', 'command')))
        self.assertTrue(await self.fake.write(1, b'\x81two', 185))
        self.assertEqual(await read(a), b'\x80parttwo')
        self.assertEqual(await read(b), b'\x80' + bytes(511))
        a.close()
        await wait_for(lambda: len(self.link._active) == 1)
        self.assertEqual(self.link.node.opened[0][-1].ended, 1)
        self.assertTrue(await self.fake.write(2, b'\x81yes', 517))
        self.assertEqual(await read(b), b'\x81yes')
        await self.radio.stop()
        self.assertEqual(await read(b), b'\x80')
        self.assertEqual(await read(b), b'')
        self.assertEqual(self.link.node.opened[1][-1].ended, 1)
        self.assertNotIn('AA:BB', str(self.events))

    async def test_subscription_and_last_stage_without_peer_information(self):
        await self.radio.start()
        with self.assertRaises(ValueError):
            await self.subscribe(1, 22)
        reply = await self.fake.call(NOTIFY, CHAR, 'StartNotify')
        self.assertTrue(reply.error_name)
        sock = await self.subscribe(1)
        self.assertTrue(await self.fake.write(1, b'\x80\x01private'))
        self.assertEqual(await read(sock), b'\x80\x01private')
        sock.close()
        await wait_for(lambda: not self.link._active)
        events = '\n'.join(self.events)
        self.assertEqual(events.count('subscription=requested'), 3)
        self.assertEqual(events.count('subscription=refused'), 2)
        self.assertEqual(events.count('subscription=accepted'), 1)
        self.assertIn('stage=send_hello', events)
        for word in ('private', 'AA:BB', 'dev_', self.fake.device(1)):
            self.assertNotIn(word, events)

    async def test_missing_peripheral_role_is_explained_before_registration(self):
        call = self.radio._call

        async def central(*args):
            result = await call(*args)
            if args[2] == 'GetManagedObjects':
                next(iter(result[0].values()))[ADAPTER]['Roles'] = Variant('as', ['central'])
            return result

        with patch.object(self.radio, '_call', central):
            await self.radio.start()
        self.assertEqual(self.radio.state, 'scan_only')
        self.assertNotIn('RegisterApplication', self.fake.calls)
        self.assertIn('no peripheral role', str(self.events))

    async def test_legacy_acquire_notify_mtu(self):
        await self.radio.start()
        opts = options(1, 185)
        opts['MTU'] = opts.pop('mtu')  # BlueZ 5.50
        reply = await self.fake.call(NOTIFY, CHAR, 'AcquireNotify', 'a{sv}', [opts])
        self.assertIsNone(reply.error_name)
        with socket.socket(fileno=reply.unix_fds[0]) as sock:
            sock.setblocking(False)
            self.assertEqual(reply.body, [0, 185])
            self.assertTrue(await self.fake.write(1, b'\x80' + bytes(180)))
            self.assertEqual(await read(sock), b'\x80' + bytes(180))

    async def test_legacy_write_mtu_also_updates_notifications(self):
        await self.radio.start()
        sock = await self.subscribe(1, 23)
        opts = options(1, 185)
        opts['MTU'] = opts.pop('mtu')
        reply = await self.fake.call(WRITE, CHAR, 'WriteValue', 'aya{sv}', [b'\x80' + bytes(180), opts])
        self.assertIsNone(reply.error_name)
        self.assertEqual(await read(sock), b'\x80' + bytes(180))

    async def test_late_mtu_reduces_notifications_without_resetting_counters(self):
        await self.radio.start()
        sock = await self.subscribe(1, 23)
        self.assertTrue(await self.fake.write(1, b'\x80a'))
        self.assertEqual(await read(sock), b'\x80a')
        # A newer daemon MTU applies to future notifications, independently of RX fragments.
        self.assertTrue(await self.fake.write(1, b'\x01' + bytes(19), 517, type=Variant('s', 'command')))
        self.assertTrue(await self.fake.write(1, b'\x82' + bytes(483), 517))
        self.assertEqual(await read(sock), b'\x81' + bytes(502))
        self.assertTrue(await self.fake.write(1, b'\x83' + bytes(511), 517))
        self.assertEqual(await read(sock), b'\x82' + bytes(511))

    async def test_failed_subscription_releases_the_slot(self):
        await self.radio.start()
        with self.assertRaises(ValueError):
            await self.subscribe(1, 22)
        self.assertFalse(self.link._active)
        self.assertNotIn(self.fake.device(1), self.radio._used)

        class Broken:
            ended = 0

            def start(self):
                raise OSError('storage unavailable')

            def end(self):
                self.ended += 1
                return Outcome.FAILED

        failed = Broken()
        self.link.node = Node(lambda: failed)
        with self.assertRaises(ValueError):
            await self.subscribe(2)
        self.assertEqual(failed.ended, 1)
        self.assertFalse(self.link._active or self.radio._subscriptions)

    async def test_refused_subscriptions_have_a_bound(self):
        await self.radio.start()
        self.link.node = Node(lambda: None)
        for i in range(16):
            await self.subscribe(i)
        with self.assertRaisesRegex(ValueError, 'Error.Failed'):
            await self.subscribe(16)
        self.assertEqual(len(self.radio._refused), 16)

    async def test_second_subscription_on_the_same_connection(self):
        await self.radio.start()
        first = await self.subscribe(1)
        first.close()  # the central unsubscribes; the fake daemon reports no disconnection
        await wait_for(lambda: not self.link._active)
        await self.subscribe(1)
        self.assertEqual(len(self.link.node.opened), 1, 'the same connection opened a second link')

    async def test_disconnect_or_removal_allows_a_new_link(self):
        await self.radio.start()
        path = self.fake.device(1, Connected=True)
        await self.subscribe(1)
        self.fake.device(1, Connected=False)
        await wait_for(lambda: not self.link._active)
        self.fake.device(1, Connected=True)
        sock = await self.subscribe(1)
        self.assertEqual(len(self.link.node.opened), 2)
        sock.close()
        await wait_for(lambda: not self.link._active)
        self.fake.device(1, Trusted=True)
        self.fake.device(2, Connected=False)
        self.assertEqual(await read(await self.subscribe(1)), b'\x80')
        self.fake.remove(path)
        self.fake.device(1, Connected=True)
        await self.subscribe(1)
        self.assertEqual(len(self.link.node.opened), 3)

    async def outgoing(self, index, *, known=False, after=None):
        fake = self.fake
        if known:
            fake.device(index)
        node = EmptyNode()
        self.link.node = node
        self.link._started = asyncio.Event()

        class Discover(Scanner):
            async def start(self):
                path = fake.device(index)
                device = SimpleNamespace(address=fake.devices[path]['Address'].value)
                self.seen(device, SimpleNamespace(service_uuids=[SERVICE], rssi=-60))

        class Outgoing(Client):
            async def connect(self):
                await super().connect()
                fake.device(index, Connected=True)

            async def disconnect(self):
                await super().disconnect()
                if after:
                    after(index)
                else:
                    fake.device(index, Connected=False)

        client = Outgoing(EmptyNode())
        bleak = SimpleNamespace(BleakScanner=Discover, BleakClient=lambda *a, **k: client)
        device = await self.link._window(bleak, self.radio, 1)
        async with asyncio.timeout(2):
            await self.link._central(bleak, device, self.radio)
        self.assertTrue(node.passed.is_set())
        self.assertFalse(client.is_connected)

    async def test_remove_only_new_disconnected_device_after_our_call(self):
        await self.radio.start()
        await self.outgoing(1, known=True)
        self.assertNotIn('RemoveDevice', self.fake.calls)
        await self.outgoing(2)
        self.assertEqual(self.fake.calls.count('RemoveDevice'), 1)
        self.assertEqual(list(self.fake.devices), [self.fake.device(1)])
        self.assertEqual(self.fake.calls[-2:], ['GetAll', 'RemoveDevice'])
        self.assertFalse(self.radio.rescan.is_set())

    async def test_failed_attempt_only_removes_a_new_unused_device(self):
        await self.radio.start()
        await self.radio.before_scan()
        self.fake.device(255)

        class Failing(Client):
            async def connect(self):
                raise OSError('unreachable')

        bleak = SimpleNamespace(BleakClient=lambda *a, **k: Failing(EmptyNode()))
        await self.link._central(bleak, SimpleNamespace(address=ADDRESS), self.radio)
        self.assertEqual(self.fake.calls[-2:], ['GetAll', 'RemoveDevice'])
        self.assertFalse(self.fake.devices)

    async def test_never_remove_while_connect_might_be_pending(self):
        await self.radio.start()
        for i, error in enumerate((TimeoutError(), asyncio.CancelledError(), RuntimeError(), TimeoutError())):
            if isinstance(error, RuntimeError):
                error.dbus_error = 'org.bluez.Error.InProgress'
            await self.radio.before_scan()
            path = self.fake.device(i)
            device = SimpleNamespace(address=self.fake.devices[path]['Address'].value)

            class Pending(Client):
                async def connect(self):
                    if i == 3:
                        self.is_connected = True  # connection reported just as setup timed out
                    raise error

            bleak = SimpleNamespace(BleakClient=lambda *a, **k: Pending(EmptyNode()))
            if isinstance(error, asyncio.CancelledError):
                with self.assertRaises(asyncio.CancelledError):
                    await self.link._central(bleak, device, self.radio)
            else:
                await self.link._central(bleak, device, self.radio)
            self.assertNotIn('RemoveDevice', self.fake.calls)
            self.assertFalse(self.link._active)

    async def test_keep_connected_or_protected_devices(self):
        await self.radio.start()
        for index, key in enumerate(('Connected', 'Trusted', 'Paired', 'Bonded', 'Blocked')):
            with self.subTest(key=key):
                def change(i):
                    # Only the final GetAll sees the new state, with no change signal yet.
                    path = self.fake.device(i, Connected=False)
                    self.fake.devices[path][key] = Variant('b', True)
                await self.outgoing(index, after=change)
                self.assertNotIn('RemoveDevice', self.fake.calls)

    async def test_keep_if_replaced_or_information_missing(self):
        await self.radio.start()

        def replace(i):
            self.fake.remove(self.fake.device(i))
            self.fake.device(i)

        def incomplete(i):
            path = self.fake.device(i, Connected=False)
            del self.fake.devices[path]['Paired']

        def renamed(i):
            path = self.fake.device(i, Connected=False)
            self.fake.devices[path]['Alias'] = Variant('s', 'My phone')

        def paired_during_call(i):
            self.fake.device(i, Paired=True)
            self.fake.device(i, Connected=False, Paired=False)

        def changed_address(i):
            path = self.fake.device(i, Connected=False)
            self.fake.devices[path]['Address'] = Variant('s', ADDRESS)

        for index, change in enumerate((replace, incomplete, renamed, paired_during_call, changed_address)):
            await self.outgoing(index, after=change)
            self.assertNotIn('RemoveDevice', self.fake.calls)

    async def test_no_call_to_connected_or_subscribed_peer(self):
        await self.radio.start()
        self.fake.device(255, Connected=True)
        calls = []
        bleak = SimpleNamespace(BleakClient=lambda *a, **k: calls.append(k))
        device = SimpleNamespace(address=ADDRESS)
        await self.link._central(bleak, device, self.radio)
        self.assertFalse(calls, 'the incoming peer has not subscribed yet')
        await self.subscribe(255)
        await self.link._central(bleak, device, self.radio)
        self.assertFalse(calls)
        self.assertEqual(len(self.link.node.opened), 1)

    async def test_crossed_subscription_does_not_close_the_first_link(self):
        await self.radio.start()
        self.fake.device(255)
        meeting = self.link._claim(ADDRESS, True)
        self.fake.device(255, Connected=True)
        crossed = await self.subscribe(255)
        self.assertTrue(await self.fake.write(255, b'\x80hello'))
        with self.assertRaises(BlockingIOError):
            crossed.recv(1)
        self.assertTrue(meeting.open(23))
        self.assertTrue(meeting.receive(b'\x80first'))
        self.assertEqual(meeting.session.poll(), b'first')
        self.assertEqual(len(self.link.node.opened), 1)
        meeting.finish()

    async def test_simultaneous_subscriptions_keep_the_first_channel(self):
        await self.radio.start()
        first = await self.subscribe(1)
        other = await self.subscribe(1)
        self.assertTrue(await self.fake.write(1, b'\x80one'))
        self.assertEqual(await read(first), b'\x80one')
        with self.assertRaises(BlockingIOError):
            other.recv(1)
        self.assertEqual(len(self.link.node.opened), 1)

    async def test_bad_values_and_prepared_writes(self):
        await self.radio.start()
        self.assertFalse(await self.fake.write(0, b'\x80a'))
        self.assertFalse(self.link.node.opened)
        for i, (value, extra) in enumerate([(b'\x80x', {'prepare-authorize': Variant('b', True)}),
                                             (b'\x80x', {'offset': Variant('q', 2)}),
                                             (b'\x80x', {'type': Variant('s', 'reliable')}),
                                             (b'\x81x', {}), (b'\x80' + bytes(512), {}), (b'\x80', {})]):
            sock = await self.subscribe(i)
            self.assertFalse(await self.fake.write(i, value, **extra))
            self.assertEqual(await read(sock), b'\x80', 'the central is asked to disconnect')
            self.assertFalse(await self.fake.write(i, b'\x80later'))
            self.assertIn(f'AA:BB:CC:DD:EE:{i:02X}', self.link._active, 'one link for each connection')
            sock.close()
        await wait_for(lambda: not self.link._active)

    async def test_unwanted_neighbours_are_told_to_leave(self):
        await self.radio.start()
        self.link.node.open = lambda *_: None
        refused = await self.subscribe(1)
        self.assertEqual(await read(refused), b'\x80')
        self.assertFalse(await self.fake.write(1, b'\x80a'))
        self.assertFalse(self.link._active)
        for i in range(16):
            self.link._claim(str(i))
        crowded = await self.subscribe(2)
        self.assertEqual(await read(crowded), b'\x80')
        with self.assertRaises(BlockingIOError):
            crowded.recv(1)  # still open: BlueZ must have the time to pass the value on
        crowded.close()
        await wait_for(lambda: len(self.radio._refused) == 1)
        await self.radio.stop()
        self.assertEqual(await read(refused), b'')

    async def test_check_between_two_nodes(self):
        self.link.node = EmptyNode()
        central = BluetoothLink(EmptyNode())
        await self.radio.start()
        fake = self.fake

        class Bridge(Client):
            async def start_notify(self, char, callback):
                self.sock = await fake.subscribe(1)

                async def receive():
                    while value := await read(self.sock):
                        callback(char, value)

                self.reader = asyncio.create_task(receive())

            async def write_gatt_char(self, char, value, response):
                if not await fake.write(1, value):
                    raise ValueError('rejected')

            async def disconnect(self):
                self.reader.cancel()
                await asyncio.gather(self.reader, return_exceptions=True)
                self.sock.close()
                await super().disconnect()

        bridge = Bridge(EmptyNode())
        async with asyncio.timeout(3):
            await central._central(SimpleNamespace(BleakClient=lambda *a, **k: bridge), SimpleNamespace(address=ADDRESS))
            await self.link.node.passed.wait()
            self.assertTrue(central.node.passed.is_set())
            self.assertIn('sent=2 received=2', self.events[-1])

    async def test_fallback_without_intervals(self):
        self.fake.reject_interval = True
        await self.radio.start()
        self.assertEqual(self.radio.state, 'on')
        self.assertEqual(self.fake.calls.count('RegisterApplication'), 1)
        self.assertEqual(self.fake.calls.count('RegisterAdvertisement'), 2)
        adv = await self.fake.advert()
        self.assertEqual({k: v.value for k, v in adv.items()}, {'Type': 'peripheral', 'ServiceUUIDs': [SERVICE]})
        await self.radio.stop()
        self.assertEqual(self.fake.calls.count('UnregisterAdvertisement'), 1)

    async def test_registration_failure(self):
        self.fake.reject = True
        await self.radio.start()
        self.assertEqual(self.radio.state, 'scan_only')
        self.assertEqual(self.fake.calls[-1], 'UnregisterApplication')

    async def test_power_requires_opt_in(self):
        self.fake.powered = False
        await self.radio.start()
        self.assertEqual(self.radio.state, 'off')
        self.assertFalse(self.fake.powered)
        radio = BlueZ(self.link, True, bus_address=self.fake.address)
        self.addAsyncCleanup(radio.stop)
        await radio.start()
        self.assertTrue(self.fake.powered)
        self.assertEqual(self.fake.calls.count('Set'), 1)

    async def test_power_waits_for_first_adapter_only(self):
        self.fake.bus.disconnect()
        self.fake.powered = False
        self.link.power_on = True

        def private(link, power):
            return BlueZ(link, power, bus_address=self.fake.address)

        with (patch.dict(sys.modules, bleak=SimpleNamespace(BleakScanner=Scanner)),
              patch('dropnet_node.links.bluez.BlueZ', private)):
            try:
                await asyncio.wait_for(self.link.start(), 2)
                self.assertEqual(self.link.state, 'no_adapter')
                await self.fake.join()
                await wait_for(lambda: self.link.state == 'on')
                self.assertEqual(self.fake.calls.count('Set'), 1)
                self.fake.power(False)
                await wait_for(lambda: self.link.state == 'off')
                count = self.fake.calls.count('GetManagedObjects')
                await wait_for(lambda: self.fake.calls.count('GetManagedObjects') > count)
                self.assertFalse(self.fake.powered)
                self.assertEqual(self.fake.calls.count('Set'), 1)
            finally:
                await self.link.stop()

    async def test_power_cycle_and_daemon_restart(self):
        def private(link, power):
            return BlueZ(link, power, bus_address=self.fake.address)

        with (patch.dict(sys.modules, bleak=SimpleNamespace(BleakScanner=Scanner)),
              patch('dropnet_node.links.bluez.BlueZ', private)):
            try:
                await asyncio.wait_for(self.link.start(), 2)
                self.assertEqual(self.link.state, 'on')
                sock = await self.subscribe(1)
                self.fake.power(False)
                await wait_for(lambda: self.link.state == 'off')
                self.assertEqual([await read(sock), await read(sock)], [b'\x80', b''])
                self.fake.power(True)
                await wait_for(lambda: self.link.state == 'on')
                other = await self.subscribe(2)
                self.fake.bus.disconnect()
                await wait_for(lambda: self.link.state == 'off')
                self.assertEqual([await read(other), await read(other)], [b'\x80', b''])
                await self.fake.join()
                await wait_for(lambda: self.link.state == 'on')
                self.assertEqual(self.fake.calls.count('RegisterAdvertisement'), 3)
                self.assertNotIn('Set', self.fake.calls)
                self.assertNotIn('Disconnect', self.fake.calls)
            finally:
                await self.link.stop()

    async def test_refused_scan_keeps_answering(self):
        refusing, asked = [True], []

        class Refused(Scanner):
            async def start(self):
                asked.append(refusing[0])
                if refusing[0]:
                    # Seen with BlueZ 5.88 on an adapter that had to be switched off and on again.
                    error = RuntimeError('Operation already in progress')
                    error.dbus_error = 'org.bluez.Error.InProgress'
                    raise error

        def private(link, power):
            return BlueZ(link, power, bus_address=self.fake.address)

        with (patch.dict(sys.modules, bleak=SimpleNamespace(BleakScanner=Refused)),
              patch('dropnet_node.links.bluez.BlueZ', private),
              patch('dropnet_node.links.bluetooth.SCAN_RETRY', (.02, .05))):
            try:
                await asyncio.wait_for(self.link.start(), 2)
                self.assertEqual(self.link.state, 'unavailable')
                await wait_for(lambda: len(asked) >= 3)
                await self.subscribe(1)
                self.assertEqual(len(self.link.node.opened), 1, 'a call from outside is still answered')
                self.assertNotIn('UnregisterAdvertisement', self.fake.calls)
                self.assertNotIn('UnregisterApplication', self.fake.calls)
                refusing[0] = False
                await wait_for(lambda: self.link.state == 'on')
                self.assertEqual(self.fake.calls.count('RegisterAdvertisement'), 1)
                states = [e.split(' ble ')[1] for e in self.events if ' ble peripheral' not in e]
                self.assertEqual(states, ['unavailable', 'on'])
            finally:
                await self.link.stop()

    async def test_scan_timeout_keeps_the_service_registered(self):
        class Stuck(Scanner):
            async def start(self):
                raise TimeoutError

        await self.radio.start()
        self.link._started = asyncio.Event()
        scan = asyncio.create_task(self.link._scan(SimpleNamespace(BleakScanner=Stuck), self.radio))
        try:
            await wait_for(lambda: scan.done() or self.link.state == 'unavailable')
            self.assertFalse(scan.done())
            await self.subscribe(1)
            self.assertTrue(self.link.node.opened)
        finally:
            scan.cancel()
            await asyncio.gather(scan, return_exceptions=True)

    @needs_bleak
    async def test_persistent_refusal_releases_only_the_scanner(self):
        import bleak
        starts, stops = [], []

        def discovery(msg):
            if msg.member == 'StartDiscovery':
                starts.append(msg.sender)
                if len(starts) <= 4 or msg.sender == starts[0]:
                    return Message.new_error(msg, BLUEZ + '.Error.InProgress', 'private path')
            elif msg.member == 'StopDiscovery':
                stops.append(msg.sender)
            return self.fake._handle(msg)

        self.fake.bus.remove_message_handler(self.fake._handle)
        self.fake.bus.add_message_handler(discovery)
        await self.radio.start()
        self.link._started = asyncio.Event()
        with (patch.dict(os.environ, DBUS_SYSTEM_BUS_ADDRESS=self.fake.address),
              patch('dropnet_node.links.bluetooth.SCAN_RETRY', (.02,))):
            scan = asyncio.create_task(self.link._scan(bleak, self.radio))
            try:
                await wait_for(lambda: len(starts) >= 5 or scan.done())
                self.assertNotEqual(starts[0], starts[4])
                self.assertNotIn(self.fake.client, starts)
                await wait_for(lambda: self.link.state == 'on')
                self.assertEqual(sum('scan refused' in line for line in self.events), 1)
                self.assertNotIn('private path', str(self.events))
                await self.subscribe(1)
            finally:
                scan.cancel()
                await asyncio.gather(scan, return_exceptions=True)
        self.assertEqual(stops, [starts[-1]])
        self.assertFalse(set(self.fake.calls) & {'Set', 'Disconnect', 'RemoveDevice', 'UnregisterApplication',
                                                'UnregisterAdvertisement'})

    async def test_scan_permission_denied_preserves_incoming_service(self):
        class Denied(Scanner):
            async def start(self):
                raise PermissionError

        await self.radio.start()
        self.link._started = asyncio.Event()
        scan = asyncio.create_task(self.link._scan(SimpleNamespace(BleakScanner=Denied), self.radio))
        try:
            await wait_for(lambda: scan.done() or self.link.state == 'denied')
            self.assertFalse(scan.done())
            self.assertEqual(self.link.state, 'denied')
            await self.subscribe(1)
            self.assertTrue(self.link.node.opened)
        finally:
            scan.cancel()
            await asyncio.gather(scan, return_exceptions=True)

    async def test_peripheral_only_start_skips_client_library(self):
        def private(link, power):
            return BlueZ(link, power, bus_address=self.fake.address)

        call = BlueZ._call

        async def peripheral(radio, *args):
            result = await call(radio, *args)
            if args[2] == 'GetManagedObjects':
                next(iter(result[0].values()))[ADAPTER]['Roles'] = Variant('as', ['peripheral'])
            return result

        with (patch.dict(sys.modules, bleak=None), patch.object(BlueZ, '_call', peripheral),
              patch('dropnet_node.links.bluez.BlueZ', private)):
            try:
                await asyncio.wait_for(self.link.start(), 2)
                self.assertEqual(self.link.state, 'incoming_only')
                await self.subscribe(1)
                self.assertTrue(self.link.node.opened)
            finally:
                await self.link.stop()

    @needs_bleak
    async def test_legacy_rejected_stop_retries_once_on_the_same_sender(self):
        import bleak
        requests = []

        def discovery(msg):
            if msg.member in ('SetDiscoveryFilter', 'StartDiscovery', 'StopDiscovery'):
                requests.append((msg.sender, msg.member))
                if msg.member == 'StopDiscovery':
                    return Message.new_error(msg, BLUEZ + '.Error.InProgress', 'busy')
            return self.fake._handle(msg)

        self.fake.bus.remove_message_handler(self.fake._handle)
        self.fake.bus.add_message_handler(discovery)
        await self.radio.start()
        self.link._started = asyncio.Event()
        with patch.dict(os.environ, DBUS_SYSTEM_BUS_ADDRESS=self.fake.address):
            await self.link._window(bleak, self.radio, .01)
        self.assertEqual(len(set(sender for sender, _ in requests)), 1)
        self.assertEqual([m for _, m in requests],
                         ['SetDiscoveryFilter', 'StartDiscovery', 'StopDiscovery', 'StartDiscovery', 'StopDiscovery'])
        self.assertTrue(any('scan stop refused' in line for line in self.events))
        self.assertIsNone(self.radio.scanner)

    @needs_bleak
    async def test_cancelled_scan_loses_its_sender_even_without_a_start_reply(self):
        import bleak
        requested = asyncio.Event()

        def discovery(msg):
            if msg.member == 'StartDiscovery':
                requested.set()
                return True
            return self.fake._handle(msg)

        self.fake.bus.remove_message_handler(self.fake._handle)
        self.fake.bus.add_message_handler(discovery)
        await self.radio.start()
        with patch.dict(os.environ, DBUS_SYSTEM_BUS_ADDRESS=self.fake.address):
            task = asyncio.create_task(self.link._window(bleak, self.radio, .1))
            try:
                await asyncio.wait_for(requested.wait(), 1)
                sender = self.radio.scanner.bus
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        await asyncio.wait_for(sender.wait_for_disconnect(), 1)
        self.assertIsNone(self.radio.scanner)
        await self.subscribe(1)
        self.assertTrue(self.link.node.opened)
        self.assertNotIn('StopDiscovery', self.fake.calls)

    async def test_peripheral_only_adapter_does_not_spend_time_on_scans(self):
        call = self.radio._call

        async def peripheral(*args):
            result = await call(*args)
            if args[2] == 'GetManagedObjects':
                next(iter(result[0].values()))[ADAPTER]['Roles'] = Variant('as', ['peripheral'])
            return result

        with patch.object(self.radio, '_call', peripheral):
            await self.radio.start()
        self.link._started = asyncio.Event()
        task = asyncio.create_task(self.link._scan(SimpleNamespace(BleakScanner=Scanner), self.radio))
        try:
            await asyncio.wait_for(self.link._started.wait(), 1)
            await self.subscribe(1)
            self.assertEqual(self.fake.calls.count('GetManagedObjects'), 1)
            self.assertTrue(any('incoming only' in line for line in self.events))
            self.assertTrue(self.link.node.opened)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    @needs_bleak
    async def test_old_central_backend_keeps_the_peripheral(self):
        from bleak.exc import BleakError
        from bleak.backends.bluezdbus.version import BlueZFeatures

        class Old(Client):
            async def connect(self):
                raise BleakError('Bleak requires BlueZ >= 5.55.')

        await self.radio.start()
        self.fake.device(255)
        fake = SimpleNamespace(BleakClient=lambda *a, **k: Old(EmptyNode()), BleakScanner=Scanner, BleakError=BleakError)
        with patch.object(BlueZFeatures, 'supported_version', False):
            await self.link._central(fake, SimpleNamespace(address=ADDRESS), self.radio)
        self.link._started = asyncio.Event()
        task = asyncio.create_task(self.link._scan(fake, self.radio))
        try:
            await asyncio.wait_for(self.link._started.wait(), 1)
            self.assertTrue(any('5.55' in line and 'incoming only' in line for line in self.events))
            self.assertNotIn('RemoveDevice', self.fake.calls)
            await self.subscribe(1)
            self.assertTrue(self.link.node.opened)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def _scan_with_reports(self, report):
        import bleak
        from dropnet_node.links.bluez import Discovery
        start = Discovery.start

        async def started(scanner):
            await start(scanner)
            report()
            await self.fake.advert()  # flush signals before the scan window can expire

        self.link._started = asyncio.Event()
        with patch.dict(os.environ, DBUS_SYSTEM_BUS_ADDRESS=self.fake.address), \
                patch.object(Discovery, 'start', started):
            return await self.link._window(bleak, self.radio, .6)

    @needs_bleak
    async def test_scan_matches_fresh_signals_without_another_object_cache(self):
        await self.radio.start()
        old = self.fake.device(1)
        service = Variant('as', [SERVICE])
        adapter = Variant('o', self.radio.path)
        self.fake.devices[old].update(UUIDs=service, RSSI=Variant('n', -40), Adapter=adapter)

        def new_devices():
            self.fake.device(1, Trusted=True)  # cached RSSI is not a sighting
            for i, uuids, rssi in [(2, [], -60), (3, [SERVICE], -127), (4, [SERVICE], -60)]:
                path = self.fake.device(i)
                props = dict(self.fake.devices[path], Adapter=adapter, RSSI=Variant('n', rssi),
                             UUIDs=Variant('as', uuids))
                self.fake.bus.send(Message.new_signal('/', OBJECTS, 'InterfacesAdded', 'oa{sa{sv}}',
                                                      [path, {DEVICE: props}]))

        def fresh_rssi():
            self.fake.bus.send(Message.new_signal(old, PROPS, 'PropertiesChanged', 'sa{sv}as',
                                                  [DEVICE, {'RSSI': Variant('n', -50)}, []]))

        device = await self._scan_with_reports(new_devices)
        self.assertEqual(device.details['path'], self.fake.device(4))
        self.assertEqual(self.fake.calls.count('GetManagedObjects'), 2)
        self.assertEqual(self.fake.calls.count('StopDiscovery'), 1)
        self.assertEqual((await self._scan_with_reports(fresh_rssi)).details['path'], old)
        self.assertEqual(self.fake.calls.count('StartDiscovery'), 2)

    @needs_bleak
    async def test_split_advertising_reports_use_bounded_temporary_storage(self):
        await self.radio.start()

        def split():
            scanner = self.radio.scanner
            for i in range(512):
                scanner.update(str(i), {'RSSI': Variant('n', -60)})
            self.assertLessEqual(len(scanner.rssi), 256)
            path = self.fake.device(7)
            scanner.update(path, {'RSSI': Variant('n', -50)})
            scanner.update(path, {'UUIDs': Variant('as', [SERVICE])})

        self.assertEqual((await self._scan_with_reports(split)).details['path'], self.fake.device(7))
        self.assertFalse(self.radio.services)
