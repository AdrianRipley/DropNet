# SPDX-License-Identifier: GPL-3.0-or-later
"""GATT values, protocol 4 section 9. Use a fresh codec for every connection."""
from ..frames import MAX_FRAME_BYTES, MAX_VALUE_BYTES, Joiner, Splitter

SERVICE = 'f7486779-3a15-4e24-a4ff-52b0ba141fac'
RX = 'f748677a-3a15-4e24-a4ff-52b0ba141fac'
TX = 'f748677b-3a15-4e24-a4ff-52b0ba141fac'
CLOSE = b'\x80'  # a peripheral asks the central to disconnect


class Framing:
    def __init__(self, mtu):
        self.set_mtu(mtu)
        self._tx, self._rx = Splitter(), Joiner()

    def set_mtu(self, mtu):
        """A later OS report changes the next split without resetting either counter."""
        if mtu < 23:
            raise ValueError('invalid ATT MTU')
        self.limit = min(mtu - 3, MAX_VALUE_BYTES)

    def split(self, frame):
        if not 1 <= len(frame) <= MAX_FRAME_BYTES:
            raise ValueError('invalid frame size')
        return self._tx.split(frame, self.limit)

    def feed(self, value):
        """Return a frame or None. Discard the connection on any error."""
        return self._rx.add(value)  # `limit` does not count here: the MTU known by this side can be out of date
