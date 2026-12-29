# SPDX-License-Identifier: GPL-3.0-or-later
import asyncio
import os
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import probe
from gatt_link import Link
from probe import verify_log


class FramingTest(unittest.IsolatedAsyncioTestCase):
    def pair(self, mtu):
        from bumble.controller import Controller
        from bumble.device import Device
        from bumble.hci import Address
        from bumble.link import LocalLink

        def endpoint(index):
            address = Address(f'C0:00:00:00:00:{index:02X}')
            controller = Controller(str(index), link=air, public_address=address)
            return Link(Device.with_hci(str(index), address, controller, controller), mtu=mtu)

        air = LocalLink()
        return endpoint(1), endpoint(2)

    async def test_caller_recovers_from_silence_and_allows_reverse_discovery(self):
        from bumble.device import Peer

        a, b = self.pair(517)
        async with asyncio.timeout(10):
            await asyncio.gather(a.device.power_on(), b.device.power_on())
            try:
                advertised = asyncio.Event()
                advertise = b.advertise

                async def start():
                    await advertise()
                    advertised.set()

                with patch.object(b, 'advertise', start):
                    async with asyncio.TaskGroup() as group:
                        group.create_task(probe.silent(b))
                        await advertised.wait()
                        first = await a.device.connect(b.device.random_address)
                        with self.assertRaises(TimeoutError):
                            await asyncio.wait_for(Peer(first).discover_services(), .2)
                        await first.disconnect()
                discover = Peer.discover_services
                with patch.object(Peer, 'discover_services', autospec=True, side_effect=discover) as reverse:
                    await asyncio.gather(a.central(), probe.reverse(b))
                    reverse.assert_awaited_once()
                    self.assertIs(reverse.await_args.args[0].connection, b.connection)
                await asyncio.gather(probe.exchange(a, 'peripheral'), probe.exchange(b, 'central'))
            finally:
                await asyncio.gather(a.device.power_off(), b.device.power_off())

    async def test_duplex_over_virtual_controllers(self):
        for mtu, count in ((23, 54), (185, 6), (517, 2)):
            a, b = self.pair(mtu)
            async with asyncio.timeout(10):
                await asyncio.gather(a.device.power_on(), b.device.power_on())
                try:
                    await asyncio.gather(a.central(), b.peripheral())
                    client = a.connection.gatt_client
                    with patch.object(client, 'write_value', wraps=client.write_value) as write:
                        for n in range(3):  # wraps the seven-bit counters at MTU 23
                            x, y = bytes([n]) * 1014, bytes([n + 3]) * 1014
                            self.assertEqual(await asyncio.gather(a.send(x), b.send(y)), [count, count])
                            self.assertEqual(await asyncio.gather(a.receive(), b.receive()), [y, x])
                        confirmed = [call.args[2] for call in write.await_args_list]
                        self.assertEqual(confirmed, ([False] * (count - 1) + [True]) * 3)
                finally:
                    if a.connection:
                        await a.close()
                        await b.disconnected.wait()
                    await asyncio.gather(a.device.power_off(), b.device.power_off())

    async def test_central_write_responses_follow_frame_boundaries(self):
        from bumble import gatt
        rx = MagicMock(write_value=AsyncMock(), properties=gatt.Characteristic.Properties.WRITE_WITHOUT_RESPONSE)
        link = Link(None)
        link.write = link.central_writer(rx)
        await link.send(bytes(1014))
        calls = rx.write_value.await_args_list
        self.assertEqual(len(calls), 54)
        self.assertEqual([call.kwargs['with_response'] for call in calls], [False] * 53 + [True])
        rx.properties = gatt.Characteristic.Properties.WRITE
        link.write = link.central_writer(rx)
        await link.send(bytes(26))
        self.assertTrue(all(call.kwargs['with_response'] for call in calls[-2:]))

    async def test_disconnect_with_a_full_queue_finishes_after_the_last_value(self):
        link = Link(None)
        link.fragments = asyncio.Queue(1)
        link.notified(b'\x80x')
        link.end()
        self.assertEqual(await link.receive(), b'x')
        with self.assertRaises(ConnectionError):
            await asyncio.wait_for(link.receive(), .2)

    async def test_notification_overflow_fails_the_exchange(self):
        link = Link(None)
        link.fragments = asyncio.Queue(1)
        link.notified(b'\x80x')
        link.notified(b'\x81y')
        with self.assertRaisesRegex(ValueError, 'overflow'):
            await link.receive()
        self.assertTrue(link.closed)

    async def test_failed_scan_removes_listener(self):
        device = MagicMock()
        device.start_scanning = AsyncMock(side_effect=OSError)
        with self.assertRaises(OSError):
            await Link(device).central()
        device.remove_listener.assert_called_once_with(*device.on.call_args.args)

    async def test_round_trip(self):
        for mtu in (23, 185, 517):
            link = Link(None, mtu=mtu)
            link.set_mtu(mtu)
            link.write = link.fragments.put
            # Include the sizes of a frame with one receipt and a full batch.
            for n in (1, 1 + 53, 501, 1 + 19 * 53, 1013, 1024):
                data = bytes(i % 256 for i in range(n))
                count = await link.send(data)
                self.assertEqual(count, (n - 1) // (link.value_size - 1) + 1)
                self.assertEqual(await link.receive(), data)
            for _ in range(128):
                await link.send(b'a')
                self.assertEqual(await link.receive(), b'a')

    async def test_reject_invalid_sequences(self):
        for parts in ([b''], [b'\x80'], [b'\x81a'], [b'\x00a', b'\x80b'],
                      [b'\x00a', b'\x82b'], [b'\x80' + bytes(512)]):
            link = Link(None)
            for part in parts:
                link.fragments.put_nowait(part)
            link.fragments.put_nowait(None)
            with self.assertRaisesRegex(ValueError, 'sequence or size'):
                await link.receive()

    async def test_receive_with_stale_mtu(self):
        link = Link(None, mtu=23)
        link.fragments.put_nowait(bytes([128]) + bytes(511))
        self.assertEqual(await link.receive(), bytes(511))

    async def test_peripheral_close_is_terminal(self):
        link = Link(None)
        link.write = AsyncMock()
        link.fragments.put_nowait(bytes([0, 1]))
        link.fragments.put_nowait(bytes([0, 2]))
        with self.assertRaises(ValueError):
            await link.receive()
        await link.close()
        link.write.assert_awaited_once_with(bytes([128]))
        with self.assertRaises(ConnectionError):
            await link.send(b'a')

    async def test_writes_cannot_interleave_frames(self):
        link = Link(None)

        async def write(value):
            await asyncio.sleep(0)
            await link.fragments.put(value)

        link.write = write
        frames = [bytes([byte]) * 50 for byte in (1, 2)]
        await asyncio.gather(*(link.send(frame) for frame in frames))
        for frame in frames:
            self.assertEqual(await link.receive(), frame)

    async def test_central_waits_for_write_response(self):
        started = asyncio.Event()
        confirmed = asyncio.Event()

        async def write(value):
            started.set()
            await confirmed.wait()

        link = Link(None)
        link.is_central = True
        link.connection = AsyncMock()
        link.write = write
        send = asyncio.create_task(link.send(b'a'))
        await started.wait()
        close = asyncio.create_task(link.close())
        await asyncio.sleep(0)
        link.connection.disconnect.assert_not_awaited()
        confirmed.set()
        await asyncio.gather(send, close)
        link.connection.disconnect.assert_awaited_once()

    async def test_central_disconnects_on_close_notification(self):
        link = Link(None)
        link.is_central = True
        link.connection = AsyncMock()
        link.notified(bytes([128]))
        with self.assertRaises(ValueError):
            await link.receive()
        await link.close()
        link.connection.disconnect.assert_awaited_once()

    async def test_reject_oversized_assembly(self):
        link = Link(None)
        link.set_mtu(517)
        for index in range(3):
            link.fragments.put_nowait(bytes([index]) + b'x' * 400)
        with self.assertRaises(ValueError):
            await link.receive()
        for data in (b'', bytes(1025)):
            with self.assertRaises(ValueError):
                await link.send(data)


class IsolationTest(unittest.IsolatedAsyncioTestCase):
    async def test_require_the_disposable_emulator_before_any_changes(self):
        bench = dict(ANDROID_SERIAL='emulator-5576', ADB_SERVER_SOCKET='tcp:localhost:5047')
        for env in ({}, dict(bench, ANDROID_SERIAL='other'), dict(bench, ADB_SERVER_SOCKET='other'), bench):
            with (patch.dict(os.environ, env, clear=True), patch.object(probe, 'adb', return_value='other') as adb,
                  patch('asyncio.create_subprocess_exec', side_effect=AssertionError('unexpected command')),
                  patch.object(probe, 'open_transport', side_effect=AssertionError('unexpected transport'))):
                with self.assertRaisesRegex(RuntimeError, 'disposable'):
                    await probe.encounter('central', None, 23, 'echo')
                if env == bench:
                    adb.assert_called_once_with('emu', 'avd', 'name')
                else:
                    adb.assert_not_called()

    async def test_cancel_pending_trial_before_closing_transport(self):
        started = asyncio.Event()
        stopped = asyncio.Event()

        async def pending():
            started.set()
            try:
                await asyncio.Future()
            finally:
                stopped.set()

        async def output():
            await asyncio.Future()

        proc, device = AsyncMock(), AsyncMock()
        proc.kill = MagicMock()
        proc.returncode = None
        proc.stdout.read.side_effect = output
        transport = MagicMock()
        was_stopped = []
        transport.__aexit__.side_effect = lambda *args: was_stopped.append(stopped.is_set())
        with (patch.dict(os.environ, ANDROID_SERIAL='emulator-5576', ADB_SERVER_SOCKET='tcp:localhost:5047'),
              patch.object(probe, 'adb', return_value='DropNet\nOK'),
              patch('asyncio.create_subprocess_exec', return_value=proc),
              patch.object(probe, 'open_transport', AsyncMock(return_value=transport)),
              patch.object(probe.Device, 'with_hci', return_value=device), patch.object(Link, 'central', side_effect=pending)):
            task = asyncio.create_task(probe.encounter('peripheral', None, 23, 'echo'))
            await asyncio.wait_for(started.wait(), 1)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            proc.kill.assert_called_once()
            self.assertEqual(was_stopped, [True])


class EvidenceTest(unittest.TestCase):
    def test_require_both_directions_and_mtu(self):
        log = 'ble central mtu=517 sent=4 received=4 bytes=6100 ms=1400 MOVED'
        verify_log(log, 'central', 517)
        for field in ('sent=4', 'received=4', 'central', 'mtu=517', 'MOVED'):
            with self.assertRaises(ValueError):
                verify_log(log.replace(field, ''), 'central', 517)
