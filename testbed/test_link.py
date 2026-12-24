# SPDX-License-Identifier: GPL-3.0-or-later
import asyncio
import unittest
from unittest.mock import AsyncMock

from gatt_link import Link
from probe import verify_log


class FramingTest(unittest.IsolatedAsyncioTestCase):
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


class EvidenceTest(unittest.TestCase):
    def test_require_both_directions_and_mtu(self):
        log = 'ble central mtu=517 sent=4 received=4 bytes=6100 ms=1400 MOVED'
        verify_log(log, 'central', 517)
        for field in ('sent=4', 'received=4', 'central', 'mtu=517', 'MOVED'):
            with self.assertRaises(ValueError):
                verify_log(log.replace(field, ''), 'central', 517)
