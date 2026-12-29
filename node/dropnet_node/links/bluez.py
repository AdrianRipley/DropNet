# SPDX-License-Identifier: GPL-3.0-or-later
"""Linux GATT server. WriteValue preserves offsets and preparation metadata.
From BlueZ 5.69 AcquireNotify gives each subscriber its own packet socket and
negotiated MTU. Older versions repeat the notifications to every subscriber: there
only one incoming neighbour at a time gets an answer, the others close the link.
Device1.Disconnect() would also stop later connections from that device, so closing
is left to the central, as the protocol says.
"""
import asyncio
import re
import socket
import subprocess
import time
from contextlib import ExitStack, suppress
from types import SimpleNamespace

from dbus_fast import BusType, Message, MessageType, Variant
from dbus_fast.aio import MessageBus

from .framing import CLOSE, RX, SERVICE, TX

DBUS = 'org.freedesktop.DBus'
PROPS = DBUS + '.Properties'
OBJECTS = DBUS + '.ObjectManager'
BLUEZ = 'org.bluez'
ADAPTER = BLUEZ + '.Adapter1'
DEVICE = BLUEZ + '.Device1'
PROTECTED = ('Paired', 'Trusted', 'Bonded', 'Blocked')
GATT = BLUEZ + '.GattManager1'
ADS = BLUEZ + '.LEAdvertisingManager1'
AD = BLUEZ + '.LEAdvertisement1'
CHAR = BLUEZ + '.GattCharacteristic1'
APP = '/org/dropnet/gatt'
SERVICE_PATH = APP + '/service0'
WRITE = SERVICE_PATH + '/char0'
NOTIFY = SERVICE_PATH + '/char1'
ADVERTISEMENT = '/org/dropnet/advertisement'


# Unmeasured safety bound on the optional local query. Never request privileges.
PRIVACY_TIMEOUT = 2


def _address_privacy(adapter):
    """The D-Bus address type identifies the adapter even when privacy is on."""
    if not re.fullmatch(r'hci[0-9]+', adapter):
        return None
    try:
        info = subprocess.run(['/usr/bin/btmgmt', '-i', adapter[3:], 'info'], check=True,
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, timeout=PRIVACY_TIMEOUT)
    except (OSError, subprocess.SubprocessError):
        return None
    for line in info.stdout.splitlines():
        label, _, settings = line.partition(b':')
        if label.strip() == b'current settings' and b'le' in settings.split():
            return b'privacy' in settings.split()
    return None


class _Error(Exception):
    def __init__(self, name):
        self.dbus_error = name


def _address(path):
    return path.rsplit('/dev_', 1)[-1].replace('_', ':').upper()


def _characteristic(uuid, flags):
    return {'UUID': Variant('s', uuid), 'Service': Variant('o', SERVICE_PATH), 'Flags': Variant('as', flags)}


def _objects(acquired):
    tx = _characteristic(TX, ['notify'])
    tx['NotifyAcquired'] = Variant('b', acquired)
    return {
        SERVICE_PATH: {BLUEZ + '.GattService1': {'UUID': Variant('s', SERVICE), 'Primary': Variant('b', True)}},
        WRITE: {CHAR: _characteristic(RX, ['write', 'write-without-response', 'authorize'])},
        NOTIFY: {CHAR: tx},
    }


class Discovery:
    """Bleak scanner backend for this service. A separate sender owns just one scan.

    Dropping that sender also releases a StartDiscovery whose reply never arrived.
    Reuse the server's device signals and snapshot instead of a second object cache.
    """
    def __init__(self, seen, services, mode, *, radio, **options):
        self.radio, self.seen = radio, seen
        self.bus = None
        self.started = False
        self.rssi = {}

    async def _request(self, method, filters=None):
        reply = await self.bus.call(Message(destination=self.radio.owner, path=self.radio.path, interface=ADAPTER,
                                            member=method, signature='a{sv}' if filters else '',
                                            body=[filters] if filters else []))
        if reply.message_type == MessageType.ERROR:
            raise _Error(reply.error_name)

    async def start(self):
        self.bus = MessageBus(bus_address=self.radio.bus_address, bus_type=BusType.SYSTEM)
        await self.bus.connect()
        await self._request('SetDiscoveryFilter', {'Transport': Variant('s', 'le'), 'UUIDs': Variant('as', [SERVICE]),
                                                   'DuplicateData': Variant('b', False)})
        self.radio.scanner = self
        await self._request('StartDiscovery')
        self.started = True

    async def stop(self):
        self.radio.scanner = None
        self.radio.services.clear()
        if self.bus is None:
            return
        try:
            if self.started:
                try:
                    await self._request('StopDiscovery')
                except _Error as error:
                    # Older daemons can lose the session but keep Discovering set.
                    # As in Bleak, retry once with the original LE filter still installed.
                    if error.dbus_error != BLUEZ + '.Error.InProgress':
                        raise
                    await self._request('StartDiscovery')
                    await self._request('StopDiscovery')
        finally:
            self.bus.disconnect()

    def update(self, path, props, invalid=()):
        # Other applications' discoveries are visible too. A cached RSSI is not a sighting.
        if 'UUIDs' in invalid or 'UUIDs' in props:
            self.radio.services.discard(path)
            if 'UUIDs' in props and SERVICE in props['UUIDs'].value:
                self.radio.services.add(path)
        if 'RSSI' in invalid:
            self.rssi.pop(path, None)
        if 'RSSI' in props:
            self.rssi[path] = props['RSSI'].value
            # UUIDs can arrive in a separate update. Bound the wait for unrelated devices.
            if len(self.rssi) > 256:
                del self.rssi[next(iter(self.rssi))]
        if path in self.radio.services and path in self.rssi:
            from bleak.backends.device import BLEDevice
            device = BLEDevice(_address(path), None, {'path': path})
            self.seen(device, SimpleNamespace(service_uuids=[SERVICE], rssi=self.rssi.pop(path)))


class BlueZ:
    def __init__(self, link, power_on=False, *, bus_address=None):
        self.link, self.power_on = link, power_on
        self.bus_address = bus_address
        self.scanner = None
        self.services = set()
        self.bus = MessageBus(bus_address=bus_address, bus_type=BusType.SYSTEM, negotiate_unix_fd=True)
        self.owner = self.adapter = self.path = None
        self.no_calls = None
        self.changed = asyncio.Event()
        self.state = 'no_adapter'
        self._advert = {'Type': Variant('s', 'peripheral'), 'ServiceUUIDs': Variant('as', [SERVICE])}
        self._subscriptions = {}
        self._used = set()
        self._known = None
        self._refused = set()
        self._registered = []
        self._pending = set()
        self._unsubscribed = {}
        self.rescan = asyncio.Event()
        self._settled = asyncio.Event()
        self._defer_until = 0
        self._retry = None
        self._stopping = False

    async def _call(self, path, interface, member, signature='', body=None):
        destination = DBUS if interface == DBUS else self.owner
        async with asyncio.timeout(5):
            answer = await self.bus.call(Message(destination=destination, path=path, interface=interface,
                                                 member=member, signature=signature, body=body or []))
        if answer.message_type == MessageType.ERROR:
            raise _Error(answer.error_name)
        return answer.body

    async def start(self):
        async with asyncio.timeout(5):
            await self.bus.connect()
        self.bus.add_message_handler(self._handle)
        daemon = '/org/freedesktop/DBus'
        for rule in (f"sender='{DBUS}',interface='{DBUS}',member='NameOwnerChanged',arg0='{BLUEZ}'",
                     f"sender='{BLUEZ}',interface='{PROPS}',member='PropertiesChanged',arg0='{ADAPTER}'",
                     f"sender='{BLUEZ}',interface='{PROPS}',member='PropertiesChanged',arg0='{DEVICE}'",
                     f"sender='{BLUEZ}',interface='{OBJECTS}',member='InterfacesAdded'",
                     f"sender='{BLUEZ}',interface='{OBJECTS}',member='InterfacesRemoved'"):
            await self._call(daemon, DBUS, 'AddMatch', 's', ["type='signal'," + rule])
        try:
            self.owner, = await self._call(daemon, DBUS, 'GetNameOwner', 's', [BLUEZ])
        except _Error as error:
            if error.dbus_error.endswith('.NameHasNoOwner'):
                return
            raise
        objects, = await self._call('/', OBJECTS, 'GetManagedObjects')
        adapters = [p for p, obj in objects.items() if ADAPTER in obj]
        if not adapters:
            return

        def powered(p):
            return objects[p][ADAPTER]['Powered'].value

        def supports(roles, role):
            # Older daemons need not report roles.
            return roles is None or role in roles.value or 'central-peripheral' in roles.value

        def preference(p):
            roles = objects[p][ADAPTER].get('Roles')
            # Prefer simultaneous roles when otherwise equivalent adapters are available.
            return (powered(p), supports(roles, 'central'),
                    ADS in objects[p] and GATT in objects[p] and supports(roles, 'peripheral'),
                    roles is not None and 'central-peripheral' in roles.value)

        self.path = max(adapters, key=preference)
        roles = objects[self.path][ADAPTER].get('Roles')
        if not supports(roles, 'central'):
            self.no_calls = 'adapter has no central role'
        self._setup_pause = .25 if roles and 'central-peripheral' in roles.value else 1
        self.adapter = self.path.rsplit('/', 1)[1]
        if not powered(self.path):
            self.state = 'off'
            if self.power_on:
                await self._call(self.path, PROPS, 'Set', 'ssv', [ADAPTER, 'Powered', Variant('b', True)])
            return
        if self.link.on_privacy and self.bus_address is None:
            self.link.on_privacy(await asyncio.to_thread(_address_privacy, self.adapter))
        self.state = 'scan_only'
        if not supports(roles, 'peripheral'):
            self.link._emit('adapter has no peripheral role')
            return
        if ADS not in objects[self.path] or GATT not in objects[self.path]:
            self.link._emit('advertising or GATT unavailable')
            self._retry = time.monotonic() + 60
            return
        try:
            await self._call(self.path, GATT, 'RegisterApplication', 'oa{sv}', [APP, {}])
            self._registered.append((GATT, 'Application', APP))
            # Milliseconds, experimental on BlueZ 5.56–5.76. Older daemons ignore them.
            self._advert.update(MinInterval=Variant('u', 250), MaxInterval=Variant('u', 500))
            try:
                await self._call(self.path, ADS, 'RegisterAdvertisement', 'oa{sv}', [ADVERTISEMENT, {}])
            except _Error:
                del self._advert['MinInterval'], self._advert['MaxInterval']
                await self._call(self.path, ADS, 'RegisterAdvertisement', 'oa{sv}', [ADVERTISEMENT, {}])
            self._registered.append((ADS, 'Advertisement', ADVERTISEMENT))
            self.state = 'on'
        except _Error:
            await self._unregister()
            self._retry = time.monotonic() + 30

    def retry_due(self):
        return self._retry is not None and time.monotonic() >= self._retry

    def _connecting(self, path):
        if _address(path) in self.link._active:
            self._used.add(path)
            return
        self._keep(path)
        if self.state != 'on' or path in self._used:
            return
        # Connected does not say who initiated the link or which service they want.
        # All callers share one deadline, even when subscriptions never arrive.
        now = asyncio.get_running_loop().time()
        # Keep a bounded record past the setup deadline, until subscription or loss.
        if len(self._unsubscribed) < 16:
            self._unsubscribed.setdefault(path, now)
        if not self._pending or now >= self._defer_until:
            self._pending.clear()
            self._settled.clear()
            self._defer_until = now + self._setup_pause
        if len(self._pending) < 16:
            self._pending.add(path)

    def _settle(self, path):
        self._unsubscribed.pop(path, None)
        self._pending.discard(path)
        if not self._pending:
            self._settled.set()

    async def _yield_to_caller(self):
        if self._pending:
            try:
                async with asyncio.timeout_at(self._defer_until):
                    await self._settled.wait()
            except TimeoutError:
                # Another caller can start a new window before this waiter resumes.
                if asyncio.get_running_loop().time() >= self._defer_until:
                    self._pending.clear()

    async def before_scan(self):
        self._known = None  # a failed snapshot must never allow removal using stale information
        self.services.clear()
        with suppress(_Error, TimeoutError):
            objects, = await self._call('/', OBJECTS, 'GetManagedObjects')
            self._known = {path for path, obj in objects.items() if DEVICE in obj}
            self.services = {p for p in self._known if 'UUIDs' in objects[p][DEVICE]
                             and SERVICE in objects[p][DEVICE]['UUIDs'].value}
        await self._yield_to_caller()

    def _keep(self, path):
        if self._known is not None:
            self._known.add(path)

    async def _connected(self, path):
        props, = await self._call(path, PROPS, 'GetAll', 's', [DEVICE])
        props = {key: value.value for key, value in props.items()}
        address = _address(path)
        # A custom alias, a changed identity or incomplete information also veto removal.
        defaults = props.get('Name', ''), address.replace(':', '-')
        if (props.get('Address') != address or props.get('Alias') not in defaults
                or not {'Paired', 'Trusted'} <= props.keys() or any(props.get(k) for k in PROTECTED)):
            self._keep(path)
        return props.get('Connected') is not False

    async def connected(self, address):
        """Leave existing system connections alone, even for an advertised UUID."""
        path = self.path + '/dev_' + address.upper().replace(':', '_')
        if path in self._used or address.upper() in self.link._active:
            return True
        await self._yield_to_caller()
        try:
            return await self._connected(path) or path in self._used
        except (_Error, TimeoutError):
            return True

    async def forget(self, address):
        """BlueZ can persist even a failed Connect. RemoveDevice would disconnect a live peer."""
        path = self.path + '/dev_' + address.upper().replace(':', '_')
        if self._known is None or path in self._known or self.changed.is_set():
            return
        with suppress(_Error, OSError, TimeoutError):
            if (not await self._connected(path) and path not in self._known and path not in self._used
                    and address.upper() not in self.link._active and not self.changed.is_set()):
                await self._call(self.path, ADAPTER, 'RemoveDevice', 'o', [path])

    async def _unregister(self):
        while self._registered:
            interface, kind, path = self._registered.pop()
            with suppress(Exception):
                await self._call(self.path, interface, 'Unregister' + kind, 'o', [path])

    async def stop(self):
        self._stopping = True
        try:
            meetings = list(self._subscriptions.values())
            for meeting, _ in meetings:
                meeting.close()
            if meetings:
                await asyncio.wait([task for _, task in meetings], timeout=1)
            for meeting, _ in meetings:
                meeting.abort()
            for task in self._refused:
                task.cancel()
            await asyncio.gather(*(task for _, task in meetings), *self._refused, return_exceptions=True)
            await self._unregister()
        finally:
            self.bus.disconnect()

    def _disconnected(self, path):
        started = self._unsubscribed.get(path)
        self._settle(path)
        if started is not None and not self._stopping:
            elapsed = asyncio.get_running_loop().time() - started
            self.link._emit(f'peripheral subscription=missing {elapsed:.1f} s')
            self.rescan.set()
        self._used.discard(path)
        if path in self._subscriptions:
            self._subscriptions[path][0].abort()

    def _signal(self, msg):
        if msg.sender == DBUS and msg.member == 'NameOwnerChanged' and msg.body[0] == BLUEZ:
            self.changed.set()
        elif msg.sender == self.owner:
            if msg.member == 'InterfacesRemoved':
                path, interfaces = msg.body
                if path == self.path:
                    self.changed.set()
                if DEVICE in interfaces:
                    if self.scanner:
                        self.scanner.update(path, {}, ('RSSI', 'UUIDs'))
                    self._keep(path)
                    self._disconnected(path)
            elif msg.member == 'InterfacesAdded' and self.path and msg.body[0].startswith(self.path + '/dev_'):
                props = msg.body[1].get(DEVICE, {})
                if self.scanner:
                    self.scanner.update(msg.body[0], props)
                connected = props.get('Connected')
                if connected and connected.value:
                    self._connecting(msg.body[0])
            elif (msg.member == 'PropertiesChanged' and msg.body[0] == DEVICE and self.path
                  and msg.path.startswith(self.path + '/dev_')):
                changes = msg.body[1]
                if self.scanner:
                    self.scanner.update(msg.path, changes, msg.body[2])
                if any(changes[k].value for k in PROTECTED if k in changes):
                    self._keep(msg.path)
                connected = changes.get('Connected')
                if connected is not None:
                    if not connected.value:
                        self._disconnected(msg.path)
                    else:
                        self._connecting(msg.path)
            elif (msg.member == 'PropertiesChanged' and msg.path == self.path and msg.body[0] == ADAPTER
                  and ('Powered' in msg.body[1] or 'Powered' in msg.body[2])):
                self.changed.set()

    def _handle(self, msg):
        if msg.message_type == MessageType.SIGNAL:
            self._signal(msg)
            return
        if msg.message_type != MessageType.METHOD_CALL:
            return
        if msg.sender != self.owner:
            return Message.new_error(msg, DBUS + '.Error.AccessDenied', 'BlueZ only')
        try:
            if msg.path == APP and msg.interface == OBJECTS and msg.member == 'GetManagedObjects':
                return Message.new_method_return(msg, 'a{oa{sa{sv}}}', [_objects(bool(self._subscriptions))])
            if msg.interface == PROPS and msg.member in ('Get', 'GetAll'):
                if msg.path == ADVERTISEMENT and msg.body[0] == AD:
                    props = self._advert
                else:
                    props = _objects(bool(self._subscriptions))[msg.path][msg.body[0]]
                if msg.member == 'GetAll':
                    return Message.new_method_return(msg, 'a{sv}', [props])
                return Message.new_method_return(msg, 'v', [props[msg.body[1]]])
            if msg.path == ADVERTISEMENT and msg.interface == AD and msg.member == 'Release':
                self.changed.set()
                return Message.new_method_return(msg)
            available = not self._stopping and not self.changed.is_set()
            if msg.interface == CHAR and msg.path == NOTIFY and msg.member in ('AcquireNotify', 'StartNotify'):
                self.link._emit('peripheral subscription=requested')
                pending = False
                try:
                    if available and msg.member == 'AcquireNotify' and msg.signature == 'a{sv}':
                        reply = self._subscribe(msg, msg.body[0])
                        pending = reply is True  # result follows when the descriptor has been sent
                        return reply
                finally:
                    if not pending:
                        self.link._emit('peripheral subscription=refused')
            if msg.interface == CHAR and available:
                if msg.path == WRITE and msg.member == 'WriteValue' and msg.signature == 'aya{sv}':
                    if self._write(*msg.body):
                        return Message.new_method_return(msg)
                    return Message.new_error(msg, BLUEZ + '.Error.NotPermitted', 'Invalid write')
        except (KeyError, ValueError, TypeError, IndexError, OSError):
            return Message.new_error(msg, BLUEZ + '.Error.Failed', 'GATT request failed')
        return Message.new_error(msg, BLUEZ + '.Error.NotSupported', 'Unsupported operation')

    def _subscribe(self, msg, options):
        device = options['device'].value
        mtu = (options.get('mtu') or options['MTU']).value  # older BlueZ, including 5.50
        if (mtu < 23 or not re.fullmatch(self.path + '/dev_([0-9A-Fa-f]{2}_){5}[0-9A-Fa-f]{2}', device)
                or ('link' in options and options['link'].value != 'LE')):
            raise ValueError
        with ExitStack() as cleanup:
            self._settle(device)
            # Unsubscribing is not a disconnect. Only a new connection can open a new link.
            active = self.link._active.get(_address(device))
            meeting = None if active or device in self._used else self.link._claim(_address(device))
            self._used.add(device)
            if meeting is not None:
                cleanup.callback(meeting.finish)
                if not meeting.open(mtu):
                    meeting.finish()
                    meeting = None
            if meeting is None and len(self._refused) >= 16:
                # NotPermitted makes BlueZ fall back to a shared StartNotify.
                return Message.new_error(msg, BLUEZ + '.Error.Failed', 'Too many subscriptions')

            local, remote = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
            cleanup.callback(local.close)
            cleanup.callback(remote.close)
            local.setblocking(False)
            if meeting is not None:
                loop = asyncio.get_running_loop()
                loop.add_reader(local, meeting.abort)  # EOF on unsubscribe or disconnect
                cleanup.callback(loop.remove_reader, local)

            # Keep the sending descriptor alive until sendmsg completes.
            def sent(future):
                remote.close()
                failed = future.cancelled() or future.exception() is not None
                if failed or meeting is None:
                    self.link._emit('peripheral subscription=refused')
                    if meeting is not None:
                        meeting.abort()
                else:
                    self.link._emit('peripheral subscription=accepted')

            reply = Message.new_method_return(msg, 'hq', [0, mtu], [remote.fileno()])
            self.bus.send(reply).add_done_callback(sent)
            if meeting is None:
                task = asyncio.create_task(self._refuse(local, active is not None))
                self._refused.add(task)
                task.add_done_callback(self._refused.discard)
            else:
                self._subscriptions[device] = meeting, asyncio.create_task(self._notify(device, meeting, local))
            cleanup.pop_all()  # the tasks and the send callback now own the sockets
        return True

    async def _refuse(self, local, shared):
        with local, suppress(OSError, TimeoutError):
            # A CLOSE or a failed write on a crossed call can disconnect both roles.
            if not shared:
                local.send(CLOSE)
            async with asyncio.timeout(5):
                await asyncio.get_running_loop().sock_recv(local, 1)

    async def _notify(self, device, meeting, local):
        loop = asyncio.get_running_loop()
        try:
            await meeting.run(lambda value: loop.sock_sendall(local, value))
            # BlueZ may drop what it has not read yet when this end closes first.
            await meeting.lost(5)
        except Exception:
            meeting.abort()
        finally:
            loop.remove_reader(local)
            local.close()
            del self._subscriptions[device]
            meeting.finish()

    def _write(self, value, options):
        device = options['device'].value
        if device not in self._subscriptions:
            active = self.link._active.get(_address(device))
            return active is not None and active.initiator and device in self._used
        meeting, _ = self._subscriptions[device]
        opts = {k: v.value for k, v in options.items()}
        if (opts.get('offset', 0) or opts.get('prepare-authorize') or opts.get('link', 'LE') != 'LE'
                or opts.get('type', 'request') not in ('request', 'command')):
            meeting.stage = 'invalid_write'
            meeting.close()
            return False
        meeting.negotiated(opts.get('mtu', opts.get('MTU', 0)))
        return meeting.receive(value)
