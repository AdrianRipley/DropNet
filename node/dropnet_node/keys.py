# SPDX-License-Identifier: GPL-3.0-or-later
"""Exclusive folder ownership and durable local private keys."""
import hashlib
import os
import struct
from contextlib import contextmanager

from .envelope import MAX_AHEAD_HOURS, RECEIVE_KEY_HOURS, LocalIdentity, x_public
from .policy import HOUR


def sync_folder(folder):
    if os.name != 'nt':
        fd = os.open(folder, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


class FolderInUse(OSError):
    pass


@contextmanager
def locked(folder):
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (folder / 'node.lock').open('a+b') as handle:
        try:
            if os.name == 'nt':
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise FolderInUse('DropNet folder is already in use') from exc
        yield


_MAGIC = b'DN4K'
_WEEK = struct.Struct('>IQ32s')  # creation hour, first observation past retention, private key
_KEY_LIMIT = 64  # includes keys ahead of the clock after a correction
_MAX = len(_MAGIC) + 64 + _KEY_LIMIT * _WEEK.size + 32


class Keys:
    def __init__(self, path, create):
        self.path = path
        if create:
            self.identity = LocalIdentity.generate()
            self.weeks = []
            self._save([])
            return
        with path.open('rb') as source:
            data = source.read(_MAX + 1)
        if not 100 <= len(data) <= _MAX or not data.startswith(_MAGIC) or (len(data) - 100) % _WEEK.size \
                or hashlib.sha256(data[:-32]).digest() != data[-32:]:
            raise ValueError('damaged DropNet keys')
        self.identity = LocalIdentity(data[4:36], data[36:68])
        self.weeks = list(_WEEK.iter_unpack(data[68:-32]))

    def _save(self, weeks):
        data = _MAGIC + self.identity.ed_seed + self.identity.x_private + b''.join(_WEEK.pack(*w) for w in weeks)
        tmp = self.path.with_suffix('.tmp')
        tmp.unlink(missing_ok=True)
        try:
            with os.fdopen(os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), 'wb') as out:
                out.write(data + hashlib.sha256(data).digest())
                out.flush()
                os.fsync(out.fileno())
            os.replace(tmp, self.path)
            self.weeks = weeks
            sync_folder(self.path.parent)
        finally:
            tmp.unlink(missing_ok=True)

    def rotate(self, now, wall):
        # A single bad reading must not discard a key, even when protected time sticks.
        hour = now // HOUR
        weeks = []
        for g, seen, key in self.weeks:
            if min(now, wall) // HOUR > g + RECEIVE_KEY_HOURS + MAX_AHEAD_HOURS:
                if seen and wall - seen >= HOUR:
                    continue
                seen = min(seen, wall) if seen else wall
            else:
                seen = 0
            weeks.append((g, seen, key))
        # A wrong jump can leave future keys. Preserve them until confirmed expiry,
        # outside the four ordinary slots, with a bound on the file and opening cost.
        active = [g for g, _, _ in weeks if g <= hour]
        if len(weeks) < _KEY_LIMIT and len(active) < 4 and not any(hour < g + 168 for g in active):
            weeks.append((hour, 0, os.urandom(32)))
        if weeks != self.weeks:
            self._save(weeks)

    def extension(self, hour):
        current = max((w for w in self.weeks if w[0] <= hour <= w[0] + RECEIVE_KEY_HOURS), default=None)
        if current is None:  # After a clock jump, keep the old keys until deletion is confirmed.
            return {}
        g, _, key = current
        return {1: x_public(key) + (g + RECEIVE_KEY_HOURS).to_bytes(4, 'big')}

    def private(self):
        return [self.identity.x_private, *(w[2] for w in self.weeks)]
