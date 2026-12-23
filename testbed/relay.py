# SPDX-License-Identifier: GPL-3.0-or-later
"""Three real nodes. Only A <-> B uses virtual Bluetooth."""
import argparse
import asyncio
import io
import random
import subprocess
import time
from contextlib import ExitStack, asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from bumble.device import Device
from bumble.hci import Address
from bumble.transport import open_transport
from dropnet_node import frames
from dropnet_node.api import ContactState, LinkKind, MessageState, Outcome, SendResult
from dropnet_node.node import Node
from dropnet_node.policy import HOUR, WINDOW
from memory import fake_envelope
from node_link import NodeLink
from probe import RUNNER, adb

APP = 'org.dropnet.demo'


def require(condition, detail):
    if not condition:
        raise AssertionError(detail)


def contents(node):
    out = io.BytesIO()
    node.export(out)
    return list(frames.read_file(out.getvalue()))


def meet(b, c):
    """In-process B <-> C. No transport to A is open."""
    start = time.monotonic()
    left = b.open(True, 'C', LinkKind.BLUETOOTH)
    right = c.open(False, 'B', LinkKind.BLUETOOTH)
    size = 0
    try:
        left.start()
        right.start()
        for _ in range(100):
            progress = False
            for source, target in ((left, right), (right, left)):
                if raw := source.poll():
                    size += len(raw)
                    target.received(raw)
                    progress = True
            if not progress:
                break
        require(left.closed == 'done' and right.engine.complete, (left.closed, right.closed))
    finally:
        outcomes = left.end(), right.end()
    require(outcomes == (Outcome.MOVED,) * 2, outcomes)
    print(f'B-C in process: {time.monotonic() - start:.3f}s {size} frame bytes')


class Android:
    def __init__(self, process, role, mtu):
        self.process, self.role, self.mtu = process, role, mtu

    async def status(self):
        lines = []
        while line := await self.process.stdout.readline():
            text = line.decode().strip()
            if text.startswith('INSTRUMENTATION_STATUS: relay='):
                return text.split('=', 1)[1]
            lines.append(text)
        raise RuntimeError('\n'.join(lines))

    async def encounter(self, step, b, *, cut=False, slow=False, room=64):
        print(f'{step} Android {self.role} MTU {self.mtu}')
        async with asyncio.timeout(140), await open_transport('android-netsim') as hci:
            device = Device.with_hci('DropNet', Address('F0:F1:F2:F3:F4:F5'), hci.source, hci.sink)
            await device.power_on()
            link = NodeLink(device, self.mtu, cut=cut, slow=slow)

            async def exchange():
                if self.role == 'peripheral':
                    await link.central()
                else:
                    await link.peripheral()
                await link.run(b)

            # A failed instrumentation should stop a pending scan immediately.
            async with asyncio.TaskGroup() as group:
                group.create_task(exchange())
                result = group.create_task(self.status())
            line = result.result()
        tx, rx = link.tx_stats, link.rx_stats
        size = tx.bytes + rx.bytes
        print(f'{line} | {step} {link.duration:.3f}s values={tx.values + rx.values} bytes={size} '
              f'room(A,B)={rx.room},{tx.room} DATA(A,B)={len(rx.envelopes)},{len(tx.envelopes)} '
              f'B closed={link.reason} complete={link.complete} close-marker={int(link.close_marker)}')
        require(line.startswith(f'ble {self.role} mtu={self.mtu} '), line)
        require((rx.room, tx.room) == (room, room), 'wrong HELLO room')
        require(len(tx.envelopes) <= rx.room and len(rx.envelopes) <= tx.room, 'exceeded room')
        require(bool(link.interrupted) == cut, 'expected a cut during DATA only in the cut case')
        require(f'sent={rx.frames} received={tx.frames} bytes={size} ' in line, line)
        if slow:
            require(89.5 <= link.duration <= 94 and not link.complete, 'expected the BLE time limit')
            require(link.close_marker or link.reason == 'time over', 'unexpected disconnect')
        else:
            require(link.complete != cut, 'unexpected completion')
        outcome = Outcome.MOVED if room else Outcome.IDLE
        require(link.outcome == outcome and line.endswith(outcome.name), line)
        return link


@asynccontextmanager
async def android(scenario, role, mtu, data):
    subprocess.run(['adb', 'shell', '-T', f"run-as {APP} sh -c 'cat > cache/relay-input'"],
                   input=data, timeout=15, check=True)
    proc = await asyncio.create_subprocess_exec(
        'adb', 'shell', 'am', 'instrument', '-w', '-r', '-e', 'disposable', 'true',
        '-e', 'only', 'platform', '-e', 'part', 'relay-' + scenario, RUNNER, stdout=asyncio.subprocess.PIPE)
    try:
        yield Android(proc, role, mtu)
        result = await asyncio.wait_for(proc.stdout.read(), 30)
        require(b'dropnet_status=passed' in result and await proc.wait() == 0, result.decode())
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
            adb('shell', 'am', 'force-stop', APP)


def check_chat(c, contact, expected):
    actual = [(m.text, m.state) for m in c.messages(contact, 10)]
    require(len(actual) == len(expected) and set(actual) == set(expected), 'wrong or duplicate message on C')


def empty(*nodes):
    for node in nodes:
        view = node.overview()
        require(view.carried == view.travelling == 0, view)


async def mail(root, b, role, mtu, cut):
    offset = 0
    c = Node(root / 'C', wall=lambda: time.time_ns() // 1_000_000 + offset)
    try:
        c.receipts = True
        async with android('cut' if cut else 'mail', role, mtu, c.me.code().encode()) as a:
            _, peer = c.add_contact('Peer', await a.status(), True)
            require(peer.state == ContactState.VERIFIED and b.me is None, 'contact or carrier')
            adb('shell', 'run-as', APP, 'rm', 'cache/relay-input')
            require(await a.status() == 'sent', 'A send')
            sent = [('A short', MessageState.RECEIVED), ('A long ' + 'x' * 400, MessageState.RECEIVED)]
            link = await a.encounter('outbound', b)
            require(sorted(len(e.raw) for e in link.rx_stats.envelopes) == [501, 1013], 'A sizes')
            require(b.overview().carried == 2 and not c.chats(), 'outbound route')
            meet(b, c)
            check_chat(c, peer.id, sent)
            require(c.overview().carried == 2, 'early receipt')
            offset += HOUR
            c.maintain()
            require(c.counters()['receipts_released'] == 2, 'C did not release receipts')
            meet(b, c)
            empty(b, c)
            link = await a.encounter('return-to-A', b)
            require(link.tx_stats.receipts == 2, 'receipts for A')
            require(await a.status() == 'delivered', 'A delivery state')
            replies = ['C short', 'C long ' + 'y' * 400]
            for text in replies:
                require(c.send(peer.id, text) == SendResult.SAVED, 'C send')
            meet(b, c)
            require(b.overview().carried == 2, 'inbound route')
            if cut:
                before = await a.encounter('cut', b, cut=True)
                require(await a.status() == 'partial', 'A partial transfer')
            link = await a.encounter('resume' if cut else 'inbound', b)
            received = link.tx_stats.envelopes
            if cut:
                require([e.id for e in received] == [before.interrupted], 'wrong DATA on resume')
                received = before.tx_stats.envelopes + received
            require(sorted(len(e.raw) for e in received) == [501, 1013], 'C sizes')
            require(await a.status() == 'released', 'A did not release receipts')
            link = await a.encounter('return-to-C', b)
            require(link.rx_stats.receipts == 2, 'receipts from A')
            meet(b, c)
            empty(b, c)
            check_chat(c, peer.id, sent + [(text, MessageState.DELIVERED) for text in replies])
    finally:
        c.close()


async def load(b, advance):
    rng = random.Random(42)
    expires = int(time.time() // 3600) + 72
    items = [fake_envelope(rng, rng.randbytes(16), expires, 1013) for _ in range(800)]
    require(b.import_(io.BytesIO(frames.write_file(items[300:]))).stored == 500, 'import on B')
    async with android('load', 'peripheral', 517, frames.write_file(items[:500])) as a:
        require(await a.status() == 'loaded', 'import on A')
        for n in range(1, 8):
            link = await a.encounter(f'load-{n}', b, slow=n == 6, room=0 if n == 5 else 64)
            report = await a.status()
            count = b.overview().carried
            if n <= 5:
                expected = 500 + min(n, 4) * 64
                require(count == expected and report == f'carried={expected}', (count, report))
            if n == 5:
                advance()
            if n == 6:
                transferred = len(link.tx_stats.envelopes)
                require(0 < transferred < 44 and report == f'carried={756 + transferred}',
                        'expected partial transfer')
            print(f'load-{n} A {report}, B carried={count}')
    data = subprocess.check_output(['adb', 'exec-out', 'run-as', APP, 'cat', 'cache/relay-output'], timeout=10)
    expected = sorted(i.raw for i in items)
    require(sorted(i.raw for i in frames.read_file(data)) == expected, 'wrong inventory on A')
    require(sorted(i.raw for i in contents(b)) == expected, 'wrong inventory on B')
    print('Equal after 7 encounters: 800 envelopes on both nodes')


async def run(case):
    offset = 0

    def advance():
        nonlocal offset
        offset += WINDOW + 1

    with TemporaryDirectory() as folder, ExitStack() as stack:
        root = Path(folder)
        b = Node(root / 'B', carrier=True, elapsed=lambda: time.monotonic_ns() // 1_000_000 + offset)
        stack.callback(b.close)
        if case == 'load':
            await load(b, advance)
        else:
            role = 'central' if case == 'central' else 'peripheral'
            await mail(root, b, role, 23 if case == 'peripheral' else 517, case == 'peripheral')
    print('PASS relay', case)


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('case', nargs='?', choices=['central', 'peripheral', 'smoke', 'load'])
    case = parser.parse_args().case
    require(adb('emu', 'avd', 'name').splitlines()[0] == 'DropNet', 'expected disposable DropNet AVD')
    for scenario in ([case] if case else ['central', 'peripheral', 'load']):
        async with asyncio.timeout(320):
            await run(scenario)


if __name__ == '__main__':
    asyncio.run(main())
