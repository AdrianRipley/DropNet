# SPDX-License-Identifier: GPL-3.0-or-later
"""One asyncio loop, one outgoing BLE connection, up to 16 connections in all."""
import asyncio
import secrets
import sys
import time
from collections import OrderedDict
from contextlib import suppress

from ..api import LinkKind, Outcome
from .framing import CLOSE, RX, SERVICE, TX, Framing
from .pauses import ReconnectPause


def _status(error):
    reason = getattr(getattr(error, 'reason', None), 'name', '')
    name = getattr(error, 'dbus_error', '')
    if (isinstance(error, PermissionError) or reason.startswith('DENIED')
            or name.endswith(('.NotAuthorized', '.AccessDenied', '.NotPermitted'))):
        return 'denied'
    if isinstance(error, (ImportError, NotImplementedError)) or reason == 'NO_BLE_CENTRAL_ROLE':
        return 'unsupported'
    if reason == 'POWERED_OFF' or name.endswith('.NotReady'):
        return 'off'
    if reason == 'NO_BLUETOOTH' or isinstance(error, FileNotFoundError):
        return 'no_adapter'
    return 'unavailable'


class _Meeting:
    def __init__(self, link, address, initiator):
        self.link, self.address, self.initiator = link, address, initiator
        self.started = time.monotonic()
        self.revision = link._revision
        self.session = None
        self.mtu = self.sent = self.received = self.bytes = 0
        self._closing = False
        self._ready = asyncio.Event()
        self._lost = asyncio.Event()

    def open(self, mtu):
        self.codec, self.mtu = Framing(mtu), mtu
        if self._lost.is_set():
            return False
        self.session = self.link.node.open(self.initiator, self.link._label(self.address), LinkKind.BLUETOOTH)
        if self.session is None:
            return False
        self.session.start()
        return True

    def receive(self, value):
        if self._lost.is_set() or self._closing or self.session is None or self.session.closed is not None:
            return False
        try:
            frame = self.codec.feed(value)
            self.bytes += len(value)
            if frame is not None:
                self.received += 1
                self.session.received(frame)
                self._ready.set()
            return True
        except Exception:
            self.close()
            return False

    def close(self):
        """Stop here: a central disconnects, a peripheral asks the central to do it."""
        self._closing = True
        self._ready.set()

    def abort(self):
        """The connection is gone."""
        self._lost.set()

    async def lost(self, seconds):
        with suppress(TimeoutError):
            async with asyncio.timeout(seconds):
                await self._lost.wait()

    async def _write(self, send):
        while not self._lost.is_set():
            # One frame at a time: asking for the next one tells the session that this one has left.
            if not self._closing and (frame := self.session.poll()) is not None:
                for value in self.codec.split(frame):
                    if self._lost.is_set() or self._closing:
                        break
                    async with asyncio.timeout(20):
                        await send(value)
                    self.bytes += len(value)
                else:
                    self.sent += 1
                await asyncio.sleep(0)
            elif self._closing or self.session.closed is not None:
                if not self.initiator:
                    async with asyncio.timeout(20):
                        await send(CLOSE)
                return
            else:
                self._ready.clear()
                await self._ready.wait()

    async def _clock(self):
        while True:
            await asyncio.sleep(1)
            if self.session.closed is None and not self._lost.is_set():
                self.session.tick()
                self._ready.set()

    async def run(self, send):
        # Keep ticking and processing incoming frames during a slow write.
        tasks = [asyncio.create_task(c) for c in (self._write(send), self._clock(), self._lost.wait())]
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    def finish(self):
        if self.link._active.get(self.address) is not self:
            return
        self.abort()
        del self.link._active[self.address]
        outcome = Outcome.FAILED
        if self.session is not None:
            with suppress(Exception):
                outcome = self.session.end()
        now = time.monotonic()
        if self.initiator:
            self.link._pauses.record(self.address, now, self.revision, outcome, secrets.randbelow(3000) / 1000,
                                     hidden=self.link.state != 'on')
        role = 'central' if self.initiator else 'peripheral'
        self.link._emit(f'{role} mtu={self.mtu} sent={self.sent} received={self.received} '
                        f'bytes={self.bytes} {now - self.started:.1f} s {outcome.value}')


class BluetoothLink:
    """Await start/stop on the node loop. Forward Change.OFFER to offer_changed().

    on_event takes one address-free report line. power_on requests one Linux
    power-on when an adapter first appears. Later changes made by the user are always respected.
    """

    def __init__(self, node, on_event=None, *, power_on=False):
        self.node, self.on_event, self.power_on = node, on_event, power_on
        self.state = 'off'
        self._task = None
        self._active = {}
        self._labels = OrderedDict()
        self._pauses = ReconnectPause()
        self._revision = 0
        self._since = time.monotonic()

    def offer_changed(self):
        self._revision += 1

    def _label(self, address):
        label = self._labels.pop(address, None) or secrets.token_hex(16)
        self._labels[address] = label
        if len(self._labels) > 256:
            self._labels.popitem(last=False)
        return label

    def _emit(self, text):
        if self.on_event:
            with suppress(Exception):
                self.on_event(f'+{time.monotonic() - self._since:.1f} s ble {text}')

    def _state(self, state):
        if self.state != state or not self._started.is_set():
            self.state = state
            self._emit(state)
        self._started.set()

    def _claim(self, address, initiator=False):
        address = address.upper()
        if address in self._active:
            return None
        if initiator:
            if (any(m.initiator for m in self._active.values())
                    or self._pauses.blocked(address, time.monotonic(), self._revision)):
                return None
        elif sum(not m.initiator for m in self._active.values()) >= 15:
            # Even while incoming links are winding down, keep one slot for our own call.
            return None
        meeting = self._active[address] = _Meeting(self, address, initiator)
        return meeting

    async def start(self):
        if self._task is None:
            self._started = asyncio.Event()
            self._task = asyncio.create_task(self._supervise())
        await self._started.wait()

    async def stop(self):
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
            self._state('off')
            self._pauses = ReconnectPause()
            self._labels.clear()

    async def _supervise(self):
        power = self.power_on
        while True:
            try:
                import bleak
                if sys.platform == 'linux':
                    from .bluez import BlueZ
                    radio = BlueZ(self, power)
                    try:
                        await radio.start()
                        if radio.state in ('on', 'scan_only'):
                            await self._monitor(bleak, radio)
                        else:
                            self._state(radio.state)
                    finally:
                        if radio.adapter is not None:
                            power = False
                        await radio.stop()
                elif sys.platform in ('darwin', 'win32'):
                    await self._scan(bleak, None)
                else:
                    self._state('unsupported')
                    return
            except Exception as error:
                self._state(_status(error))
            await asyncio.sleep(2)

    async def _monitor(self, bleak, radio):
        scanner = asyncio.create_task(self._scan(bleak, radio))
        change = asyncio.create_task(radio.changed.wait())
        try:
            done, _ = await asyncio.wait([scanner, change], return_when=asyncio.FIRST_COMPLETED)
            if scanner in done:
                scanner.result()
            else:
                self._state('off')
        finally:
            scanner.cancel()
            change.cancel()
            await asyncio.gather(scanner, change, return_exceptions=True)

    async def _window(self, bleak, radio, duration):
        found = asyncio.get_running_loop().create_future()

        def seen(device, advertisement):
            if found.done() or SERVICE not in advertisement.service_uuids:
                return
            address = device.address.upper()
            if address not in self._active and not self._pauses.blocked(address, time.monotonic(), self._revision):
                found.set_result(device)

        options = {'bluez': {'adapter': radio.adapter}} if radio else {}
        scanner = bleak.BleakScanner(seen, service_uuids=[SERVICE], **options)
        try:
            async with asyncio.timeout(10):
                if radio:
                    await radio.before_scan()
                await scanner.start()
            self._state(radio.state if radio else 'scan_only')
            await asyncio.wait([found], timeout=duration)
            return found.result() if found.done() else None
        finally:
            found.cancel()
            with suppress(Exception):
                async with asyncio.timeout(5):
                    await scanner.stop()

    async def _scan(self, bleak, radio):
        boosted = 0
        while True:
            device = await self._window(bleak, radio, 4 if time.monotonic() < boosted else 1)
            if device is not None:
                boosted = time.monotonic() + 60
                if radio and radio.state == 'on':
                    # Give simultaneous advertisers different chances to become the central.
                    await asyncio.sleep(secrets.randbelow(1000) / 1000)
                await self._central(bleak, device, radio)
            if radio and radio.retry_due() and not self._active:
                return
            await asyncio.sleep(4 if time.monotonic() < boosted else 9)

    async def _central(self, bleak, device, radio=None):
        # A connected peer may still be discovering our service before subscribing.
        if radio and await radio.connected(device.address):
            return
        meeting = self._claim(device.address, True)
        if meeting is None:
            return
        client = None
        try:
            client = bleak.BleakClient(device, lambda _: meeting.abort(), services=[SERVICE], timeout=15, pair=False)
            async with asyncio.timeout(15):
                await client.connect()
                service = client.services.get_service(SERVICE)
                if service is None:
                    return
                rx, tx = service.get_characteristic(RX), service.get_characteristic(TX)
                if rx is None or tx is None or 'write' not in rx.properties or 'notify' not in tx.properties:
                    return
                await client.start_notify(tx, lambda _, value: meeting.receive(bytes(value)))
                # The OS negotiates MTU. Bleak's BlueZ mtu_size otherwise defaults to 23.
                mtu = rx.max_write_without_response_size + 3
                if sys.platform != 'linux':
                    mtu = min(mtu, client.mtu_size)

            async def write(value):
                await client.write_gatt_char(rx, value, response=True)

            if meeting.open(mtu):
                await meeting.run(write)
        except Exception as error:
            if _status(error) == 'denied':
                self._state('denied')
        finally:
            try:
                if client is not None and client.is_connected:
                    with suppress(Exception):
                        async with asyncio.timeout(5):
                            await client.disconnect()
            finally:
                meeting.finish()
                if radio and client is not None:
                    await radio.forget(device.address)
