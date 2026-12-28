# SPDX-License-Identifier: GPL-3.0-or-later
import asyncio
import io
import random
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

NODE = Path(__file__).resolve().parents[1] / 'node'
sys.path[:0] = [str(NODE), str(NODE / 'tests')]

from dropnet_node import frames
from dropnet_node.api import Outcome
from dropnet_node.node import Node
from memory import fake_envelope
from node_link import NodeLink
from relay import contents


class NodeLinkTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.left, self.right = [Node(Path(directory.name) / side, carrier=True) for side in ('left', 'right')]
        for node in self.left, self.right:
            self.addCleanup(node.close)
        rng = random.Random(42)
        self.items = [fake_envelope(rng, rng.randbytes(16), int(time.time() // 3600) + 72, size)
                      for size in (501, 1013)]
        self.left.import_(io.BytesIO(frames.write_file(self.items)))

    async def exchange(self, cut):
        left, right = NodeLink(None, 23, cut=cut), NodeLink(None, 23)
        left.is_central = True

        async def disconnect():
            for link in (left, right):
                link.end()
                link.disconnected.set()

        left.connection = AsyncMock()
        left.connection.disconnect.side_effect = disconnect
        # Backpressure as on a write with response, including before disconnect.
        right.fragments = asyncio.Queue(maxsize=1)
        left.write, right.write = right.fragments.put, left.fragments.put
        async with asyncio.timeout(3):
            await asyncio.gather(left.run(self.left), right.run(self.right))
        self.assertEqual(left.tx_stats.bytes, right.rx_stats.bytes)
        self.assertEqual(left.rx_stats.bytes, right.tx_stats.bytes)
        self.assertEqual(left.complete, not cut)
        self.assertEqual(right.complete, not cut)
        return left

    async def test_disconnect_and_resume(self):
        cut = await self.exchange(True)
        self.assertEqual(1, len(contents(self.right)))
        self.assertNotEqual(cut.interrupted, contents(self.right)[0].id)
        resumed = await self.exchange(False)
        self.assertEqual([cut.interrupted], [e.id for e in resumed.tx_stats.envelopes])
        self.assertEqual(Outcome.MOVED, resumed.outcome)
        self.assertCountEqual([e.raw for e in self.items], [e.raw for e in contents(self.right)])

    async def test_poll_waits_for_last_value(self):
        link = NodeLink(None, 23)
        last = asyncio.Event()
        unblock = asyncio.Event()
        values = []

        async def write(value):
            values.append(value)
            if value[0] & 128:
                last.set()
                await unblock.wait()

        class Session:
            closed = None
            polls = 0

            def poll(self):
                self.polls += 1
                if self.polls == 1:
                    return frames.Data(item).encode()
                self.closed = 'done'

        item = self.items[1]
        session = Session()
        link.write = write
        link.close = AsyncMock()
        async with asyncio.timeout(2):
            pump = asyncio.create_task(link.pump(session))
            await last.wait()
            await asyncio.sleep(0)
            self.assertEqual(1, session.polls)
            unblock.set()
            await pump
        self.assertEqual(2, session.polls)
        self.assertEqual(54, len(values))
        self.assertEqual(1014 + 54, link.tx_stats.bytes)

    async def test_close_marker_waits_for_an_outstanding_write(self):
        link = NodeLink(None, 23)
        link.is_central = True
        link.connection = AsyncMock()
        release = asyncio.Event()
        checked = []

        async def write(value):
            link.notified(b'\x80')
            await release.wait()
            checked.append('write')

        async def disconnect():
            checked.append('disconnect')

        link.connection.disconnect.side_effect = disconnect
        link.write = write
        session = AsyncMock()
        session.poll = lambda: frames.Data(self.items[0]).encode()
        session.closed = None
        async with asyncio.timeout(1):
            task = asyncio.create_task(link.pump(session))
            while not link.close_marker:
                await asyncio.sleep(0)
            release.set()
            await task
        self.assertEqual(checked, ['write', 'disconnect'])
