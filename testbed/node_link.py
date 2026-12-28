# SPDX-License-Identifier: GPL-3.0-or-later
"""Run a real carrier session over one Bumble link."""
import asyncio
import time

from dropnet_node import frames
from dropnet_node.api import LinkKind
from dropnet_node.links.framing import CLOSE, Framing
from gatt_link import Link


class Traffic:
    def __init__(self):
        self.values = self.bytes = self.frames = 0
        self.room = None
        self.envelopes = []
        self.receipts = 0

    def value(self, part):
        self.values += 1
        self.bytes += len(part)

    def frame(self, raw):
        self.frames += 1
        frame = frames.decode(raw)
        if isinstance(frame, frames.Hello):
            self.room = frame.room
        elif isinstance(frame, frames.Data):
            self.envelopes.append(frame.envelope)
        elif isinstance(frame, frames.Receipts):
            self.receipts += len(frame.receipts)


class NodeLink(Link):
    def __init__(self, device, mtu, *, cut=False, slow=False):
        super().__init__(device, mtu=mtu)
        self.codec = Framing(mtu)
        self.tx_stats, self.rx_stats = Traffic(), Traffic()
        self.cut, self.slow = cut, slow
        self.interrupted = None
        self.close_marker = False

    async def transmit(self, frame):
        parts = self.codec.split(frame)
        data = frame[0] == 6
        if data and self.slow:
            await asyncio.sleep(2.5)
        for index, value in enumerate(parts, 1):
            async with self.operation:
                if self.closed:
                    return
                await self.write(value)
            self.tx_stats.value(value)
            if data and self.cut and len(self.tx_stats.envelopes) == 1 and index == len(parts) // 2:
                self.interrupted = frames.decode(frame).envelope.id
                await self.connection.disconnect()
                return
        self.tx_stats.frame(frame)

    async def run(self, node):
        session = node.open(self.is_central, 'A', LinkKind.BLUETOOTH)
        start = time.monotonic()
        try:
            session.start()
            await self.pump(session)
            await asyncio.wait_for(self.disconnected.wait(), 5)
            self.duration = time.monotonic() - start
            self.reason = session.closed
            self.complete = session.engine.complete
        finally:
            self.outcome = session.end()

    async def pump(self, session):
        # Receive and tick even during a slow write. Poll only after the whole previous frame left.
        async def send_frame(raw):
            async with asyncio.timeout(20):
                await self.transmit(raw)

        receive = asyncio.create_task(self.next_part())
        send = None
        tick = time.monotonic() + 1
        try:
            while True:
                if send is None and not self.closed:
                    if raw := session.poll():
                        send = asyncio.create_task(send_frame(raw))
                    elif session.closed:
                        await self.close()
                        return
                pending = [receive, send] if send else [receive]
                await asyncio.wait(pending, timeout=max(0, tick - time.monotonic()),
                                   return_when=asyncio.FIRST_COMPLETED)
                if send and send.done():
                    send.result()
                    send = None
                if receive.done():
                    part = receive.result()
                    if part is None:
                        return
                    if part == CLOSE and self.is_central:
                        self.close_marker = True
                        await self.close()
                        return
                    self.rx_stats.value(part)
                    if raw := self.codec.feed(part):
                        session.received(raw)
                        self.rx_stats.frame(raw)
                    receive = asyncio.create_task(self.next_part())
                if time.monotonic() >= tick:
                    session.tick()
                    tick = time.monotonic() + 1
                if session.closed not in (None, 'done'):
                    if send:
                        send.cancel()
                        await asyncio.gather(send, return_exceptions=True)
                    await self.close()
                    return
        finally:
            tasks = [receive, send] if send else [receive]
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
