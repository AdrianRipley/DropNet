# SPDX-License-Identifier: GPL-3.0-or-later
"""Exercise the actual D-Bus messages and descriptor passing, with a fake daemon."""
import asyncio
import shutil
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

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
    from bluez_fake import FakeBlueZ
    from dropnet_node.links.bluez import BLUEZ, CHAR, NOTIFY, SERVICE_PATH, WRITE, BlueZ


async def wait_for(predicate):
    async with asyncio.timeout(5):
        while not predicate():
            await asyncio.sleep(.01)


async def read(sock):
    return await asyncio.wait_for(asyncio.get_running_loop().sock_recv(sock, 513), 1)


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
                self.seen(device, SimpleNamespace(service_uuids=[SERVICE]))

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
