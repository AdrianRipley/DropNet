# SPDX-License-Identifier: GPL-3.0-or-later
"""Which announced addresses a node outside loopback mode would call. Nothing is sent: the answer of mDNS is a stub."""
import asyncio
from unittest import mock

from dropnet_node.links import network

ANNOUNCED = ['10.99.0.1', '172.31.255.1', '192.168.1.1', '169.254.169.254', '8.8.8.8', '127.0.0.1', '0.0.0.0',
             '100.64.0.1', '::1', '::ffff:10.0.0.1', '::ffff:127.0.0.1', 'fe80::1%2', 'fd00::1', '2001:db8::1',
             'ff02::1', '192.168.1.255']


class Info:
    port = 9100
    properties = {b'v': b'4'}

    def __init__(self, service, name):
        pass

    async def async_request(self, zeroconf, milliseconds):
        return True

    def parsed_scoped_addresses(self):
        return list(self.addresses)


async def main():
    kept = []
    for address in ANNOUNCED:
        link = network.NetworkLink(None)
        Info.addresses = [address]
        with mock.patch('zeroconf.asyncio.AsyncServiceInfo', Info):
            await link._resolve(None, 'x.' + network.SERVICE)
        if link._found:
            kept.append(address)
    print('this computer has only', [a for a in network.local_addresses()].__len__(), 'local address(es); none in 10/8 or 172.16/12:',
          not any(a.startswith(('10.', '172.')) for a in network.local_addresses()))
    print('would be called on port 9100:', kept)
    print('dropped:', [a for a in ANNOUNCED if a not in kept])

asyncio.run(main())
