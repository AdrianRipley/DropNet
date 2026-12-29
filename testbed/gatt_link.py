# SPDX-License-Identifier: GPL-3.0-or-later
"""One negotiated, ordered GATT link per Bumble device. No application packet parsing."""
import asyncio
from dataclasses import dataclass

from bumble import att, gatt
from bumble.core import AdvertisingData, UUID
from bumble.device import Peer


@dataclass(frozen=True)
class Profile:
    service: str = 'f7486779-3a15-4e24-a4ff-52b0ba141fac'
    rx: str = 'f748677a-3a15-4e24-a4ff-52b0ba141fac'
    tx: str = 'f748677b-3a15-4e24-a4ff-52b0ba141fac'


class Link:
    def __init__(self, device, profile=Profile(), mtu=517):
        self.device = device
        self.profile = profile
        self.fragments = asyncio.Queue(maxsize=256)
        self.overflow = False
        self.mtu = mtu
        self.sequence = 0
        self.expected = 0
        self.write = None
        self.value_size = 20
        self.connection = None
        self.tx = None
        self.is_central = False
        self.closed = False
        self.disconnected = asyncio.Event()
        self.operation = asyncio.Lock()

    def bind(self, connection, central):
        self.connection = connection
        self.is_central = central

        def disconnected(reason):
            self.disconnected.set()
            self.end()

        connection.on('disconnection', disconnected)

    def end(self):
        if not self.closed:
            self.closed = True
            if not self.fragments.full():
                self.fragments.put_nowait(None)

    async def close(self):
        if self.closed:
            return
        self.end()
        async with self.operation:
            if self.disconnected.is_set():
                return
            if self.is_central:
                await self.connection.disconnect()
            elif self.write is not None:
                await self.write(bytes([0x80]))

    def notified(self, data):
        if not self.closed and not self.overflow:
            if self.fragments.full():
                self.overflow = True
            else:
                self.fragments.put_nowait(data)

    async def next_part(self):
        if self.overflow:
            await self.close()
            raise ValueError('notification queue overflow')
        # A full queue had no room for an end marker. Deliver its last value first.
        if self.closed and self.fragments.empty():
            return None
        return await self.fragments.get()

    @staticmethod
    def central_writer(rx):
        commands = rx.properties & gatt.Characteristic.Properties.WRITE_WITHOUT_RESPONSE
        return lambda data: rx.write_value(data, with_response=not commands or bool(data[0] & 0x80))

    async def central(self):
        p = self.profile
        found = asyncio.get_running_loop().create_future()

        def scan(ad):
            if not found.done() and any(UUID(p.service) in (ad.data.get(kind) or [])
                                        for kind in (6, 7)):
                found.set_result(ad.address)

        self.device.on('advertisement', scan)
        try:
            await self.device.start_scanning(active=False)
            try:
                address = await found
            finally:
                await self.device.stop_scanning()
        finally:
            found.cancel()
            self.device.remove_listener('advertisement', scan)
        print('Bumble found advertised service', p.service)
        self.bind(await self.device.connect(address), True)
        peer = Peer(self.connection)
        print('Bumble connected as central')
        negotiated = await peer.request_mtu(self.mtu) if self.mtu > 23 else 23
        self.set_mtu(negotiated)
        service, = await peer.discover_service(UUID(p.service))
        await peer.discover_characteristics(service=service)
        rx, = service.get_characteristics_by_uuid(UUID(p.rx))
        tx, = service.get_characteristics_by_uuid(UUID(p.tx))
        self.tx = tx
        await tx.subscribe(self.notified)
        self.write = self.central_writer(rx)

    async def advertise(self):
        ad = AdvertisingData([(AdvertisingData.FLAGS, b'\x06'),
                              (AdvertisingData.COMPLETE_LIST_OF_128_BIT_SERVICE_CLASS_UUIDS,
                               UUID(self.profile.service).to_bytes())])
        await self.device.start_advertising(advertising_data=bytes(ad))
        print('Bumble advertising', self.profile.service)

    async def peripheral(self):
        p = self.profile
        ready = asyncio.get_running_loop().create_future()
        self.device.gatt_server.max_mtu = self.mtu

        def subscribe(connection, notify, indicate):
            if not ready.done() and notify:
                self.bind(connection, False)
                ready.set_result(connection)
            elif connection is self.connection and not notify:
                self.end()

        def receive(connection, data):
            if self.closed:
                return
            if connection is not self.connection or self.fragments.full():
                raise att.ATT_Error(att.ErrorCode.VALUE_NOT_ALLOWED)
            self.fragments.put_nowait(data)

        char = gatt.Characteristic
        prop = char.Properties
        perm = att.Attribute.Permissions
        rx = char(p.rx, prop.WRITE | prop.WRITE_WITHOUT_RESPONSE, perm.WRITEABLE, gatt.CharacteristicValue(write=receive))
        tx = char(p.tx, prop.NOTIFY, perm.READABLE, b'')
        tx.on('subscription', subscribe)
        self.device.add_service(gatt.Service(p.service, [rx, tx]))
        self.device.on('connection', lambda _: print('Bumble connected as peripheral'))
        await self.advertise()
        connection = await ready
        self.set_mtu(connection.att_mtu)
        self.write = lambda data: self.device.notify_subscriber(connection, tx, data)
        print(f'Bumble subscribed, MTU={connection.att_mtu}')

    def set_mtu(self, mtu):
        if mtu != self.mtu:
            raise ValueError(f'expected MTU {self.mtu}, got {mtu}')
        self.value_size = min(512, mtu - 3)

    async def send(self, frame):
        if not 1 <= len(frame) <= 1024:
            raise ValueError('frame size')
        payload = self.value_size - 1
        async with self.operation:
            for start in range(0, len(frame), payload):
                if self.closed:
                    raise ConnectionError('link closed')
                end = start + payload
                header = self.sequence | (128 if end >= len(frame) else 0)
                await self.write(bytes([header]) + frame[start:end])
                self.sequence = (self.sequence + 1) % 128
        return (len(frame) + payload - 1) // payload

    async def receive(self):
        frame = bytearray()
        while True:
            part = await self.next_part()
            if part is None:
                raise ConnectionError('link closed')
            if (not 2 <= len(part) <= 512 or part[0] & 127 != self.expected
                    or len(frame) + len(part) - 1 > 1024):
                await self.close()
                raise ValueError('invalid fragment sequence or size')
            self.expected = (self.expected + 1) % 128
            frame.extend(part[1:])
            if part[0] & 128:
                return bytes(frame)
            if len(frame) == 1024:
                await self.close()
                raise ValueError('missing final flag')
