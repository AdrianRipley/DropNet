# SPDX-License-Identifier: GPL-3.0-or-later
"""JSON line driver for protocol/interop/run.py. Loopback only."""
import asyncio
import base64
import dataclasses
import io
import json
import secrets
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dropnet_node.api import LinkKind
from dropnet_node.node import Node

HOST = '127.0.0.1'


async def read_frame(reader):
    size = int.from_bytes(await reader.readexactly(2), 'big')
    if not 1 <= size <= 1024:
        raise ValueError('frame size')
    return await reader.readexactly(size)


class Driver:
    def __init__(self, folder):
        self.wall = self.elapsed = 0
        self.node = Node(folder, wall=lambda: time.time_ns() // 1_000_000 + self.wall,
                         elapsed=lambda: time.monotonic_ns() // 1_000_000 + self.elapsed)
        self.server = None
        self.active = set()

    async def meet(self, reader, writer, initiator=False):
        link = self.node.open(initiator, secrets.token_hex(16), LinkKind.NETWORK)
        if not link:
            writer.close()
            return dict(closed='busy', outcome='failed')
        task = asyncio.current_task()
        self.active.add(task)
        reading = None
        try:
            link.start()
            while True:
                while frame := link.poll():
                    writer.write(len(frame).to_bytes(2, 'big') + frame)
                    await asyncio.wait_for(writer.drain(), 20)
                if link.closed:
                    break
                reading = reading or asyncio.create_task(read_frame(reader))
                done, _ = await asyncio.wait([reading], timeout=1)
                if done:
                    link.received(reading.result())
                    reading = None
                link.tick()
        except (EOFError, OSError, ValueError):
            pass
        finally:
            if reading:
                reading.cancel()
                await asyncio.gather(reading, return_exceptions=True)
            outcome = link.end()
            self.active.discard(task)
            writer.close()
        return dict(closed=link.closed, outcome=outcome.value)

    async def command(self, do, **args):
        node = self.node
        if do == 'code':
            return dict(code=node.me.code(), safety=node.me.safety_number())
        if do == 'add':
            result, contact = node.add_contact(**args)
            return dict(result=result.value, **({'contact': contact.id} if contact else {}))
        if do == 'verify':
            return dict(ok=any(c.id == args['contact'] and node.verify(c.id, c.shown_key) for c in node.contacts()))
        if do == 'remove':
            node.remove_contact(**args)
        elif do == 'send':
            return dict(result=node.send(**args).value)
        elif do == 'messages':
            return dict(messages=[dict(id=m.id, text=m.text, created=m.created, expires=m.expires,
                                       state=m.state.value, taken_by=m.taken_by)
                                  for m in node.messages(**args, limit=1000)])
        elif do in ('cancel', 'delete'):
            return dict(ok=getattr(node, do)(**args))
        elif do == 'receipts':
            node.receipts = args['on']
        elif do == 'overview':
            view = node.overview()
            return {k: getattr(view, k) for k in ('carried', 'travelling', 'unread', 'held_back', 'clock_suspect')}
        elif do == 'counters':
            return node.counters()
        elif do in ('advance', 'wall'):
            self.wall += args['ms']
            if do == 'advance':
                self.elapsed += args['ms']
        elif do == 'maintain':
            return dict(next=node.maintain())
        elif do == 'listen':
            if self.server is None:
                self.server = await asyncio.start_server(self.meet, HOST, 0)
            return dict(port=self.server.sockets[0].getsockname()[1], parallel=True)
        elif do == 'connect':
            return await self.meet(*await asyncio.open_connection(HOST, args['port']), initiator=True)
        elif do == 'settle':
            while self.active:
                await asyncio.wait(self.active.copy())
        elif do == 'export':
            buffer = io.BytesIO()
            count = node.export(buffer)
            return dict(data=base64.b64encode(buffer.getbuffer()).decode(), items=count)
        elif do == 'import':
            source = io.BytesIO(base64.b64decode(args['data'], validate=True))
            for totals in node.import_steps(source):
                await asyncio.sleep(0)
            return dataclasses.asdict(totals)
        else:
            raise ValueError('unknown command')
        return {}

    async def run(self):
        try:
            while line := await asyncio.to_thread(sys.stdin.buffer.readline, 16 * 1024 * 1024):
                try:
                    answer = await self.command(**json.loads(line))
                except Exception as exc:
                    answer = dict(error=str(exc))
                print(json.dumps(answer), flush=True)
        finally:
            if self.server:
                self.server.close()
            for task in self.active:
                task.cancel()
            await asyncio.gather(*self.active, return_exceptions=True)
            self.node.close()


if __name__ == '__main__':
    asyncio.run(Driver(sys.argv[1]).run())
