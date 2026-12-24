# SPDX-License-Identifier: GPL-3.0-or-later
"""A BlueZ stand-in on a private dbus-daemon. No system bus or radio access."""
import asyncio
import socket
import tempfile

from dbus_fast import Message, MessageType, Variant
from dbus_fast.aio import MessageBus

from dropnet_node.links.bluez import AD, ADAPTER, ADS, BLUEZ, CHAR, DEVICE, GATT, NOTIFY, OBJECTS, PROPS, WRITE

PATH = '/org/bluez/hci0'


def options(index, mtu):
    return {'device': Variant('o', PATH + f'/dev_AA_BB_CC_DD_EE_{index:02X}'),
            'mtu': Variant('q', mtu), 'link': Variant('s', 'LE')}


class FakeBlueZ:
    def __init__(self):
        self.powered = True
        self.calls = []
        self.client = None
        self.reject = False
        self.reject_interval = False
        self.devices = {}

    async def start(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.process = await asyncio.create_subprocess_exec(
            'dbus-daemon', '--session', '--nofork', '--print-address=1', '--address=unix:tmpdir=' + self.tmp.name,
            stdout=asyncio.subprocess.PIPE)
        self.address = (await self.process.stdout.readline()).decode().strip()
        if not self.address.startswith('unix:'):
            raise RuntimeError('private bus unavailable')
        await self.join()

    async def join(self):
        self.bus = await MessageBus(bus_address=self.address, negotiate_unix_fd=True).connect()
        self.bus.add_message_handler(self._handle)
        await self.bus.request_name(BLUEZ)

    async def stop(self):
        self.bus.disconnect()
        self.process.terminate()
        await self.process.wait()
        self.tmp.cleanup()

    def _handle(self, msg):
        if msg.message_type != MessageType.METHOD_CALL:
            return
        self.calls.append(msg.member)
        if msg.member == 'GetManagedObjects':
            obj = {PATH: {ADAPTER: {'Powered': Variant('b', self.powered)}, GATT: {}, ADS: {}}}
            obj.update({path: {DEVICE: props} for path, props in self.devices.items()})
            return Message.new_method_return(msg, 'a{oa{sa{sv}}}', [obj])
        if msg.member == 'RegisterApplication' and msg.interface == GATT:
            self.client = msg.sender
            self.app = msg.body[0]
        elif msg.member == 'RegisterAdvertisement' and msg.interface == ADS:
            self.advertisement = msg.body[0]
            if self.reject_interval and self.calls.count('RegisterAdvertisement') == 1:
                return Message.new_error(msg, BLUEZ + '.Error.InvalidArguments', 'Unsupported interval')
            if self.reject:
                return Message.new_error(msg, BLUEZ + '.Error.NotSupported', 'No advertiser')
        elif msg.member == 'Set' and msg.body[:2] == [ADAPTER, 'Powered']:
            self.power(msg.body[2].value)
        elif msg.member == 'GetAll' and msg.body == [DEVICE] and msg.path in self.devices:
            return Message.new_method_return(msg, 'a{sv}', [self.devices[msg.path]])
        elif msg.interface == ADAPTER and msg.member in ('SetDiscoveryFilter', 'StartDiscovery', 'StopDiscovery'):
            return Message.new_method_return(msg)
        elif msg.member == 'RemoveDevice' and msg.interface == ADAPTER and msg.path == PATH:
            self.remove(msg.body[0])
        elif msg.member not in ('UnregisterApplication', 'UnregisterAdvertisement'):
            return Message.new_error(msg, BLUEZ + '.Error.NotSupported', 'Unexpected method')
        return Message.new_method_return(msg)

    def device(self, index, **changes):
        path = options(index, 23)['device'].value
        if path not in self.devices:
            self.devices[path] = {key: Variant('b', False) for key in ('Connected', 'Paired', 'Trusted', 'Bonded')}
            self.devices[path]['Address'] = Variant('s', f'AA:BB:CC:DD:EE:{index:02X}')
            self.devices[path]['Alias'] = Variant('s', f'AA-BB-CC-DD-EE-{index:02X}')
        props = {key: Variant('b', value) for key, value in changes.items()}
        self.devices[path].update(props)
        if changes:
            self.bus.send(Message.new_signal(path, PROPS, 'PropertiesChanged', 'sa{sv}as', [DEVICE, props, []]))
        return path

    def remove(self, path):
        del self.devices[path]
        self.bus.send(Message.new_signal('/', OBJECTS, 'InterfacesRemoved', 'oas', [path, [DEVICE]]))

    def power(self, on):
        self.powered = on
        self.bus.send(Message.new_signal(PATH, PROPS, 'PropertiesChanged', 'sa{sv}as',
                                         [ADAPTER, {'Powered': Variant('b', on)}, []]))

    async def call(self, path, interface, member, signature='', body=None):
        msg = Message(destination=self.client, path=path, interface=interface, member=member,
                      signature=signature, body=body or [])
        return await asyncio.wait_for(self.bus.call(msg), 2)

    async def objects(self):
        return (await self.call(self.app, OBJECTS, 'GetManagedObjects')).body[0]

    async def advert(self):
        return (await self.call(self.advertisement, PROPS, 'GetAll', 's', [AD])).body[0]

    async def subscribe(self, index, mtu=23):
        reply = await self.call(NOTIFY, CHAR, 'AcquireNotify', 'a{sv}', [options(index, mtu)])
        if reply.message_type == MessageType.ERROR:
            raise ValueError(reply.error_name)
        fd, negotiated = reply.body
        sock = socket.socket(fileno=reply.unix_fds[fd])
        sock.setblocking(False)
        if negotiated != mtu:
            sock.close()
            raise ValueError('wrong MTU')
        return sock

    async def write(self, index, value, mtu=23, **extra):
        opts = options(index, mtu)
        opts.update(extra)
        reply = await self.call(WRITE, CHAR, 'WriteValue', 'aya{sv}', [value, opts])
        return reply.message_type == MessageType.METHOD_RETURN
