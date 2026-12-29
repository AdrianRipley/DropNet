# SPDX-License-Identifier: GPL-3.0-or-later
"""One asyncio loop, one outgoing BLE connection, up to 16 connections in all."""
import asyncio
import logging
import secrets
import sys
import time
from collections import OrderedDict
from contextlib import asynccontextmanager, suppress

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


SCAN_RETRY = 5, 10, 20, 40, 60  # seconds before asking again for a scan that the system refused
_STAGES = ('unknown', 'hello', 'sketch', 'diff', 'list', 'missing', 'data', 'ack', 'receipts', 'done')


def _stage(frame):
    return _STAGES[frame[0]] if frame and frame[0] < len(_STAGES) else 'unknown'


SETUP_SECONDS = 15
CLEANUP_SECONDS = 5


class _ScanRefused(Exception):
    """The system would not start a scan. Leave any registered service and advert alone."""


@asynccontextmanager
async def _setup_timeout():
    # A late loop can run both timers together. Two cancellations before
    # Connect resumes interrupt only one await. Queue the second cancellation
    # for the next turn so it can interrupt Bleak's pending Disconnect.
    async with asyncio.timeout(None) as cleanup, asyncio.timeout(SETUP_SECONDS) as setup:
        end = setup.when() + CLEANUP_SECONDS
        timer = asyncio.get_running_loop().call_at(end, cleanup.reschedule, end)
        try:
            yield
        finally:
            timer.cancel()


# Filters on a parent logger do not see propagated records. Cover the sources in
# the pinned backends, even if a backend installs its own handler on import.
_LIBRARY_LOGS = (
    'bleak', 'bleak.backends', 'bleak.backends.service', 'bleak.backends._utils',
    'bleak.backends.bluezdbus.client', 'bleak.backends.bluezdbus.manager', 'bleak.backends.bluezdbus.scanner',
    'bleak.backends.bluezdbus.version', 'bleak.backends.bluezdbus.advertisement_monitor',
    'bleak.backends.winrt.client', 'bleak.backends.winrt.scanner',
    'bleak.backends.corebluetooth.client', 'bleak.backends.corebluetooth.scanner',
    'bleak.backends.corebluetooth.CentralManagerDelegate', 'bleak.backends.corebluetooth.PeripheralDelegate',
    'dbus_fast', 'dbus_fast.message_bus', 'dbus_fast.aio.message_bus', 'dbus_fast.aio.message_reader',
    'dbus_fast.send_reply', 'dbus_fast.proxy_object',
)


class _Meeting:
    def __init__(self, link, address, initiator):
        self.link, self.address, self.initiator = link, address, initiator
        self.started = time.monotonic()
        self.revision = link._revision
        self.session = None
        self.stage = 'connect' if initiator else 'subscribe'
        self.mtu = self.sent = self.received = self.bytes = 0
        self._closing = asyncio.Event()
        self._peer_closed = False
        self._ready = asyncio.Event()
        self._lost = asyncio.Event()

    def open(self, mtu):
        self.codec, self.mtu = Framing(mtu), mtu
        if self._closing.is_set():
            return False
        self.session = self.link.node.open(self.initiator, self.link._label(self.address), LinkKind.BLUETOOTH)
        if self.session is None:
            return False
        self.stage = 'await_hello'
        self.session.start()
        return True

    def negotiated(self, mtu):
        if self.mtu < mtu <= 517:
            self.codec.set_mtu(mtu)
            self.mtu = mtu

    def receive(self, value):
        if self.session is None:
            # The peripheral can already refuse the link while start_notify is returning.
            self.close()
            return False
        if self.initiator and value == CLOSE:
            # Finish the outstanding write with response, but start no other write.
            self._peer_closed = True
            self._ready.set()
            return False
        if self._closing.is_set() or self._peer_closed or self.session.closed is not None:
            return False
        try:
            self.stage = 'fragment'
            frame = self.codec.feed(value)
            self.bytes += len(value)
            if frame is not None:
                self.stage = 'receive_' + _stage(frame)
                self.received += 1
                self.session.received(frame)
                if self.session.closed not in (None, 'done'):
                    self.close()
                    return False
                self._ready.set()
            return True
        except Exception:
            self.close()
            return False

    def close(self):
        """Stop here: a central disconnects, a peripheral asks the central to do it."""
        self._closing.set()

    def abort(self):
        """The connection is gone."""
        self._lost.set()
        self.close()

    async def lost(self, seconds):
        with suppress(TimeoutError):
            async with asyncio.timeout(seconds):
                await self._lost.wait()

    async def _write(self, send):
        while not self._closing.is_set() and not self._peer_closed:
            # One frame at a time: asking for the next one tells the session that this one has left.
            if (frame := self.session.poll()) is not None:
                self.stage = 'send_' + _stage(frame)
                async with asyncio.timeout(20):
                    for value in self.codec.split(frame):
                        if self._closing.is_set() or self._peer_closed:
                            return
                        await send(value)
                        self.bytes += len(value)
                    self.sent += 1
                await asyncio.sleep(0)
            elif self.session.closed is not None:
                return
            else:
                self._ready.clear()
                await self._ready.wait()

    async def _clock(self):
        while True:
            await asyncio.sleep(1)
            if self.session.closed is None and not self._lost.is_set():
                self.session.tick()
                if self.session.closed not in (None, 'done'):
                    self.close()
                self._ready.set()

    async def run(self, send):
        # Keep ticking and processing incoming frames during a slow write.
        tasks = [asyncio.create_task(c) for c in (self._write(send), self._clock(), self._closing.wait())]
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        except TimeoutError:
            self.close()  # a peripheral can still ask for a disconnect
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        if not self.initiator and not self._lost.is_set():
            async with asyncio.timeout(1):
                await send(CLOSE)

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
                        f'bytes={self.bytes} stage={self.stage} {now - self.started:.1f} s {outcome.value}')


class BluetoothLink:
    """Await start/stop on the node loop. Forward Change.OFFER to offer_changed().

    on_event takes one address-free report line. On Linux, on_privacy gets
    the current privacy setting or None if unknown. power_on requests one Linux
    power-on when an adapter first appears. Later changes made by the user are always respected.
    """

    def __init__(self, node, on_event=None, *, power_on=False, scan_every_4s=False, on_privacy=None):
        self.on_privacy = on_privacy
        self.scan_every_4s = scan_every_4s
        self.node, self.on_event, self.power_on = node, on_event, power_on
        self.state = 'off'
        self._task = None
        self._active = {}
        self._labels = OrderedDict()
        self._recent = OrderedDict()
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
            self._recent.clear()

    async def _supervise(self):
        # A separate filter per running link also handles overlapping start/stop.
        def private(record):
            return False

        for name in _LIBRARY_LOGS:
            logging.getLogger(name).addFilter(private)
        try:
            await self._run()
        finally:
            for name in _LIBRARY_LOGS:
                logging.getLogger(name).removeFilter(private)

    async def _run(self):
        power = self.power_on
        while True:
            try:
                if sys.platform == 'linux':
                    from .bluez import BlueZ
                    radio = BlueZ(self, power)
                    try:
                        await radio.start()
                        if radio.state in ('on', 'scan_only'):
                            await self._monitor(radio)
                        else:
                            self._state(radio.state)
                    finally:
                        if radio.adapter is not None:
                            power = False
                        await radio.stop()
                elif sys.platform in ('darwin', 'win32'):
                    await self._scan(None, None)
                else:
                    self._state('unsupported')
                    return
            except Exception as error:
                self._state(_status(error))
            await asyncio.sleep(2)

    async def _monitor(self, radio):
        scanner = asyncio.create_task(self._scan(None, radio))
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
        loop = asyncio.get_running_loop()
        found = loop.create_future()
        candidate = timer = None
        oldest = float('inf')

        def seen(device, advertisement):
            nonlocal candidate, oldest, timer
            # BlueZ also reports a device that called us from an address it never advertises, when its
            # link changes: it lists our service, read over that link, but has no signal strength (-127).
            if found.done() or SERVICE not in advertisement.service_uuids or advertisement.rssi <= -127:
                return
            address = device.address.upper()
            now = time.monotonic()
            if address in self._active or self._pauses.blocked(address, now, self._revision):
                return
            last = self._recent.get(address, -float('inf'))
            if last >= oldest:
                return
            candidate, oldest = device, last
            if now - last >= 60:
                if timer:
                    timer.cancel()
                found.set_result(None)
            elif timer is None:
                # A frequent advertiser must not always win. Allow up to one more advertising
                # interval inside this window for a neighbour we have tried less recently.
                timer = loop.call_later(.5, found.set_result, None)

        options = {}
        if radio:
            from .bluez import Discovery
            options.update(backend=Discovery, radio=radio)
        scanner = bleak.BleakScanner(seen, service_uuids=[SERVICE], **options)
        try:
            if radio:
                await radio.before_scan()
            try:
                async with asyncio.timeout(10):
                    await scanner.start()
            except Exception as error:
                if radio and (isinstance(error, (TimeoutError, PermissionError)) or getattr(error, 'dbus_error', '')):
                    raise _ScanRefused from error
                raise
            self._state(radio.state if radio else 'scan_only')
            await asyncio.wait([found], timeout=duration)
            if candidate is not None:
                address = candidate.address.upper()
                self._recent[address] = time.monotonic()
                self._recent.move_to_end(address)
                if len(self._recent) > 128:
                    self._recent.popitem(last=False)
            return candidate
        finally:
            if timer:
                timer.cancel()
            found.cancel()
            try:
                async with asyncio.timeout(5):
                    await scanner.stop()
            except Exception:
                if radio:
                    self._emit('scan stop refused, released discovery session')

    async def _scan(self, bleak, radio):
        boosted = refused = 0
        while True:
            if radio and radio.no_calls:
                if radio.state == 'on':
                    self._state('incoming_only')
                    self._emit(f'incoming only, {radio.no_calls}')
                    await radio.changed.wait()
                else:
                    self._state('no_roles')
                    self._emit(radio.no_calls)
                    await asyncio.sleep(30)
                return
            if bleak is None:
                import bleak
            try:
                duration = .62 if self.scan_every_4s else 4 if time.monotonic() < boosted else 1
                device = await self._window(bleak, radio, duration)
            except _ScanRefused as refusal:
                self._state(_status(refusal.__cause__))
                if refused == 3:
                    status = 'still answering' if radio.state == 'on' else 'no advertising'
                    self._emit(f'scan refused 4 times, {status}, retrying with a new discovery session')
                if radio.retry_due() and not self._active:
                    return
                await asyncio.sleep(SCAN_RETRY[min(refused, len(SCAN_RETRY) - 1)])
                refused += 1
                continue
            refused = 0
            if device is not None:
                boosted = time.monotonic() + 60
                if radio and radio.state == 'on':
                    # Give simultaneous advertisers different chances to become the central.
                    await asyncio.sleep(secrets.randbelow(1000) / 1000)
                await self._central(bleak, device, radio)
                if radio and radio.no_calls:
                    continue
            if radio and radio.retry_due() and not self._active:
                return
            idle = 3.38 if self.scan_every_4s else 4 if time.monotonic() < boosted else 9
            if radio:
                # A caller that left before subscribing may now be ready to answer.
                with suppress(TimeoutError):
                    async with asyncio.timeout(idle):
                        await radio.rescan.wait()
                        radio.rescan.clear()
            else:
                await asyncio.sleep(idle)

    async def _central(self, bleak, device, radio=None):
        # A connected peer may still be discovering our service before subscribing.
        if radio and await radio.connected(device.address):
            return
        meeting = self._claim(device.address, True)
        if meeting is None:
            return
        client = None
        linked = False
        settled = False

        def gone(_):
            # Bleak on Linux also reports each attempt it gives up before trying again inside connect():
            # only a link we were handed can be lost.
            if linked:
                meeting.abort()

        try:
            client = bleak.BleakClient(device, gone, services=[SERVICE], timeout=SETUP_SECONDS, pair=False)
            async with _setup_timeout():
                try:
                    await client.connect()
                except TimeoutError:
                    raise
                except Exception as error:
                    settled = (type(error) is OSError or getattr(error, 'dbus_error', '') == 'org.bluez.Error.Failed')
                    raise
                settled = True
                if not client.is_connected:
                    return
                linked = True
                service = client.services.get_service(SERVICE)
                if service is None:
                    return
                rx, tx = service.get_characteristic(RX), service.get_characteristic(TX)
                if rx is None or tx is None or 'write' not in rx.properties or 'notify' not in tx.properties:
                    return
                meeting.stage = 'subscribe'
                await client.start_notify(tx, lambda _, value: meeting.receive(bytes(value)))

            def mtu():
                # The OS negotiates MTU. Bleak's BlueZ mtu_size otherwise defaults to 23.
                size = rx.max_write_without_response_size + 3
                return size if sys.platform == 'linux' else min(size, client.mtu_size)

            # Bleak's CoreBluetooth backend queues commands without checking readiness.
            commands = sys.platform != 'darwin' and 'write-without-response' in rx.properties

            async def write(value):
                final = bool(value[0] & 0x80)
                await client.write_gatt_char(rx, value, response=final or not commands)
                if final and meeting.mtu < 515:
                    meeting.negotiated(mtu())

            if meeting.open(mtu()):
                await meeting.run(write)
        except Exception as error:
            if _status(error) == 'denied':
                self._state('denied')
            elif radio and isinstance(error, getattr(bleak, 'BleakError', ())):
                # Reuse the version check Bleak already made on connect.
                from bleak.backends.bluezdbus.version import BlueZFeatures
                if not BlueZFeatures.supported_version:
                    radio.no_calls = 'outgoing connections need BlueZ 5.55 or later'
        finally:
            try:
                if client is not None and client.is_connected:
                    was_settled, settled = settled, False
                    with suppress(Exception):
                        async with asyncio.timeout(CLEANUP_SECONDS):
                            await client.disconnect()
                        settled = was_settled
            finally:
                meeting.finish()
                # Connected=false alone says nothing about a pending Connect. Bleak attempts
                # to cancel it, but we have no confirmation on timeout or cancellation.
                if radio and settled:
                    await radio.forget(device.address)
