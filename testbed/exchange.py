# SPDX-License-Identifier: GPL-3.0-or-later
"""Protocol-independent scenarios for the Android BLE transport."""
import asyncio

from bumble import att


def frame(size):
    return bytes(i % 256 for i in range(size))


async def exchange(link, android_role):
    for size in (1, 501, 1013, 1024):
        data = frame(size)
        if android_role == 'peripheral':
            await link.send(data)
        if await link.receive() != data:
            raise ValueError(f'wrong {size}-byte frame')
        if android_role == 'central':
            await link.send(data)
    if link.is_central:
        await link.close()
    await asyncio.wait_for(link.disconnected.wait(), 5)


async def close_exchange(link, android_role):
    if android_role == 'peripheral':
        await link.send(frame(1))
        for size in (1, 501):
            if await link.receive() != frame(size):
                raise ValueError('lost a frame from the closing session')
        if await link.fragments.get() != bytes([0x80]):
            raise ValueError('expected a single 0x80')
        # Deliberately keep the connection to check the one-link rule.
        try:
            await link.tx.subscribe(link.notified)
        except att.ATT_Error as error:
            if error.error_code != att.ErrorCode.REQUEST_NOT_SUPPORTED:
                raise
        else:
            raise ValueError('Android accepted another subscription')
        if not link.fragments.empty():
            raise ValueError('notification after close')
    elif await link.receive() != frame(1):
        raise ValueError('missing initial frame')
    await link.close()
    await asyncio.wait_for(link.disconnected.wait(), 4)
    print('Single 0x80 from peripheral, central disconnected')
