# SPDX-License-Identifier: GPL-3.0-or-later
"""From node/, run python scripts/bluetooth_check.py on two test devices, at least one Linux.
Keep Bluetooth on and look for an idle encounter on both within 90 seconds. No messages are stored.
"""
import argparse
import asyncio
import pathlib
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from dropnet_node.api import Outcome  # noqa: E402
from dropnet_node.encounter import Encounter  # noqa: E402
from dropnet_node.links.bluetooth import BluetoothLink  # noqa: E402


class EmptyNode:
    def __init__(self):
        self.passed = asyncio.Event()

    def inventory(self):
        return {}

    def room(self, via):
        return 0

    def choose(self, ids, count):
        return []

    def learn(self, receipt, via):
        pass

    def open(self, initiator, neighbour, link):
        return Check(self, initiator)


class Check:
    def __init__(self, node, initiator):
        self.node = node
        self.engine = Encounter(node, initiator, int(time.time() // 3600))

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
        if self.engine.complete and self.engine.closed in (None, 'done'):
            self.node.passed.set()
            return Outcome.IDLE
        return Outcome.FAILED


async def check(seconds):
    node = EmptyNode()
    link = BluetoothLink(node, on_event=lambda line: print(line, flush=True))
    try:
        async with asyncio.timeout(seconds):
            await link.start()
            await node.passed.wait()
            return 0
    except TimeoutError:
        print('No completed encounter.')
        return 1
    finally:
        await link.stop()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--seconds', default=90, type=int)
    args = parser.parse_args()
    if args.seconds <= 0:
        parser.error('seconds must be positive')
    raise SystemExit(asyncio.run(check(args.seconds)))
