# SPDX-License-Identifier: GPL-3.0-or-later
"""One durable DropNet node, called serially on the asyncio loop."""
import asyncio
import os
import secrets
import sqlite3
import time
from collections import deque
from contextlib import ExitStack
from pathlib import Path

from . import encounter, frames, store
from .api import (MAX_RECIPIENTS, AddResult, Change, Chat, ContactState, Imported, LinkKind, Outcome, Overview,
                  SendResult, clean_name, same_name)
from .envelope import (ENVELOPE_SIZES, MAX_TEXT_BYTES, NO_TOKEN, RECEIPT_BYTES, TEXT, Envelope, PublicIdentity,
                       Receipt, Rejected, is_live, new_secret, open_envelope, receive_key_of, seal)
from .frames import KNOWN, REFUSED, STORED
from .keys import FolderInUse, Keys, locked, sync_folder
from .policy import ALWAYS_ON, HOUR, PHONE, Budget, expiry, offers

__all__ = ['Node', 'FolderInUse', 'PHONE', 'ALWAYS_ON']

_BATCH = 16
CLOCK_PATIENCE = 24 * HOUR
_STORAGE_ERRORS = (sqlite3.OperationalError, sqlite3.IntegrityError, OSError)


class _Full(Exception):
    """Abort the whole local send, including any evictions."""


def _check_write_error(exc):
    if isinstance(exc, sqlite3.OperationalError):
        code = getattr(exc, 'sqlite_errorcode', None)
        if code is not None and code & 255 not in (sqlite3.SQLITE_FULL, sqlite3.SQLITE_IOERR, sqlite3.SQLITE_BUSY,
                                                  sqlite3.SQLITE_LOCKED, sqlite3.SQLITE_READONLY):
            raise exc


def _erase_files(folder):
    for name in ('keys.bin', 'keys.tmp', 'node.db-wal', 'node.db-shm', 'node.db-journal', 'node.db', 'creating'):
        (folder / name).unlink(missing_ok=True)
    sync_folder(folder)


def _wall():
    return time.time_ns() // 1_000_000


def _elapsed():
    return time.monotonic_ns() // 1_000_000


def _read(source, size):
    data = bytearray()
    while len(data) < size:
        part = source.read(size - len(data))
        if not isinstance(part, bytes) or len(part) > size - len(data):
            raise ValueError('invalid binary stream')
        if not part:
            break
        data.extend(part)
    return bytes(data)


def _file_item(source):
    head = _read(source, 2)
    if not head:
        raise EOFError
    size = int.from_bytes(head, 'big')
    if len(head) != 2 or not 1 <= size <= frames.MAX_FRAME_BYTES:
        raise ValueError('damaged item length')
    raw = _read(source, size)
    if len(raw) != size:
        raise ValueError('truncated item')
    if size == RECEIPT_BYTES:
        return Receipt(raw)
    if size in ENVELOPE_SIZES:
        return Envelope(raw)
    return None


class Node:
    """wall and elapsed return milliseconds. rng controls public choices only."""

    def __init__(self, folder, *, carrier=False, limits=PHONE, wall=_wall, elapsed=_elapsed, rng=None,
                 _locked=False, clock_floor=0):
        if not carrier:
            from . import _crypto  # noqa: F401 - fail before taking the folder
        self._wall, self._elapsed = wall, elapsed
        self._clock_floor, self._behind_since = clock_floor, None
        self._rng = rng or secrets.SystemRandom()
        self._limits, self._budget = limits, Budget(limits)
        self._links = set()
        self._refused = {}
        # A full disk can last for many admission windows. Stored copies can be
        # read back from SQLite, refused ones get a bounded chance to retry.
        self._pending = deque(maxlen=limits.tries + _BATCH)
        self._last_send = -1
        self._next_flush = 0
        self._scheduled = None
        self.on_change = None
        folder = Path(folder)
        with ExitStack() as stack:
            if not _locked:  # Program already holds the lock for its whole lifetime.
                stack.enter_context(locked(folder))
            path, keys = folder / 'node.db', folder / 'keys.bin'
            marker = folder / 'creating'
            if marker.exists():
                _erase_files(folder)
            create = not path.exists()
            if create and (keys.exists() or any((folder / ('node.db' + suffix)).exists()
                                               for suffix in ('-wal', '-shm', '-journal'))):
                raise ValueError('missing DropNet database')
            if carrier and keys.exists():
                raise ValueError('this DropNet folder has an identity')
            if create:
                with marker.open('xb') as f:
                    os.fsync(f.fileno())
                sync_folder(folder)
            self._keys = None if carrier else Keys(keys, create)
            self.me = self._keys.identity.public if self._keys else None
            self._store = store.Store(path, limits, self.me.fingerprint if self.me else None, create,
                                      self._legacy_sender)
            self._store.on_displaced = self._displaced if self.me else None
            self._db = self._store.db
            stack.callback(self._db.close)
            if create:
                marker.unlink()
                sync_folder(folder)
            self._receipts = bool(self._store.scalar('SELECT receipts FROM meta'))
            self._disable_pending = False
            self.maintain()
            self._stack = stack.pop_all()

    def _legacy_sender(self, env, key):
        if self.me:
            try:
                return open_envelope(env, self.me, self._keys.private(), lambda _: key).sender
            except Rejected:
                return None

    def close(self):
        for session in list(self._links):
            session.end()
        if self._scheduled:
            self._scheduled.cancel()
            self._scheduled = None
        if self._stack is not None:
            try:
                with self._store.transaction(flush=True):
                    self._now()
                    if self._disable_pending:
                        self._save_receipts(False)
            finally:
                self._store.on_displaced = None
                self._stack.close()
                self._stack = None

    @staticmethod
    def erase(folder):
        folder = Path(folder)
        with locked(folder):
            _erase_files(folder)

    def _too_early(self, wall):
        if not self._clock_floor:
            return False
        early = wall < self._clock_floor
        if early or wall >= self._store.highest - HOUR:
            self._behind_since = None
            return early
        # The saved time can be the wrong one, after a clock that once ran far ahead.
        # A plausible time that stays behind for a whole day is therefore accepted.
        now = self._elapsed()
        if self._behind_since is None:
            self._behind_since = now
        if now - self._behind_since < CLOCK_PATIENCE:
            return True
        self._store.highest = wall
        self._behind_since = None
        return False

    @property
    def clock_waiting(self):
        return bool(self._clock_floor and self._too_early(self._wall()))

    def _now(self):
        wall = self._wall()
        # Even reading status or closing the database must preserve the last good time.
        return self._store.highest if self._too_early(wall) else self._store.time(wall)

    def _changed(self, change=Change.OTHER):
        if self.on_change:
            self.on_change(change)

    @property
    def receipts(self):
        return self._receipts

    @receipts.setter
    def receipts(self, enabled):
        # If saving fails, stop publication now and retry before maintenance.
        if not enabled:
            self._receipts = False
            self._disable_pending = True
        try:
            with self._store.transaction():
                self._save_receipts(bool(enabled))
            self._receipts = bool(enabled)
            self._disable_pending = False
        finally:
            self._changed()

    def _save_receipts(self, enabled):
        self._db.execute('UPDATE meta SET receipts=?', (enabled,))
        if not enabled or self._disable_pending:
            self._db.execute('DELETE FROM due')

    def counters(self):
        return self._store.counters()

    def overview(self):
        now = self._now()
        live = (now // HOUR + 1, now // HOUR + 192)
        carried, own, size, held = self._db.execute(
            "SELECT count(via),count(*)-count(via),total(length(raw)),count(*) FILTER(WHERE opening='unknown') "
            "FROM envelope NOT INDEXED WHERE expires BETWEEN ? AND ?", live).fetchone()
        size += self._store.scalar('SELECT total(length(raw)) FROM receipt NOT INDEXED WHERE expires BETWEEN ? AND ?',
                                   live)
        recent, suspect = self._store.neighbours(now)
        unread = self._store.scalar('SELECT count(*) FROM message WHERE unread=1')
        return Overview(carried, own, self._limits.envelopes, int(size), recent,
                        self._store.last, unread, held, suspect)

    def chats(self):
        rows = self._db.execute('SELECT m.*, (SELECT count(*) FROM message WHERE contact=c.id AND unread=1) AS n '
                                'FROM contact c JOIN message m ON m.id=(SELECT id FROM message WHERE contact=c.id '
                                'ORDER BY received DESC,id DESC LIMIT 1) '
                                'ORDER BY received DESC,m.id DESC LIMIT 10000')
        return [Chat(self._contact(m['contact']), store.message(m), m['n']) for m in rows]

    def messages(self, contact, limit):
        rows = self._db.execute('SELECT * FROM message WHERE contact=? '
                                'ORDER BY received DESC,id DESC LIMIT ?',
                                (contact, max(0, min(limit, 100_000))))
        return [store.message(row) for row in rows][::-1]

    def mark_read(self, contact):
        with self._store.transaction():
            self._db.execute('UPDATE message SET unread=0 WHERE contact=? AND unread=1', (contact,))
        self._changed()

    def contacts(self):
        return [store.contact(row) for row in self._db.execute('SELECT * FROM contact ORDER BY name COLLATE NOCASE '
                                                              'LIMIT 10000')]

    def _contact(self, number):
        row = self._db.execute('SELECT * FROM contact WHERE id=?', (number,)).fetchone()
        return store.contact(row) if row else None

    def _named(self, name):
        return next((number for number, old in self._db.execute('SELECT id,name FROM contact')
                     if same_name(old, name)), None)

    def add_contact(self, name, code, in_person):
        name = clean_name(name)
        if name is None:
            return AddResult.INVALID_NAME, None
        try:
            key = PublicIdentity.parse(code)
        except ValueError:
            return AddResult.INVALID_CODE, None
        if key == self.me:
            return AddResult.SELF, None
        raw = key.ed + key.x
        number = self._named(name)
        if self._store.scalar('SELECT 1 FROM contact WHERE id IS NOT ? AND (key=? OR pending=?)', (number, raw, raw)):
            return AddResult.DUPLICATE_KEY, None
        old = self._contact(number)
        state = ContactState.VERIFIED if in_person else ContactState.PENDING
        with self._store.transaction():
            if old is None:
                result = AddResult.ADDED
                number = self._db.execute('INSERT INTO contact(name,key,sender,state) VALUES (?,?,?,?)',
                                          (name, raw, key.contact_id, state.value)).lastrowid
            elif old.state == ContactState.PENDING:
                result = AddResult.UNCHANGED if old.key == key else AddResult.REPLACED
                self._db.execute('UPDATE contact SET key=?,sender=?,state=? WHERE id=?',
                                 (raw, key.contact_id, state.value, number))
            elif old.pending_key and key == old.key and in_person:
                result, state = AddResult.UNCHANGED, ContactState.VERIFIED
                self._db.execute("UPDATE contact SET state='verified',pending=NULL WHERE id=?", (number,))
            elif key == old.shown_key:
                return AddResult.UNCHANGED, old
            else:
                result = AddResult.KEY_CHANGED
                self._db.execute("UPDATE contact SET state='key_changed',pending=? WHERE id=?", (raw, number))
                state = ContactState.KEY_CHANGED
            if state == ContactState.VERIFIED:
                self._retry()
        self._changed()
        return result, self._contact(number)

    def verify(self, contact, shown):
        old = self._contact(contact)
        if old is None or old.shown_key != shown:
            return False
        with self._store.transaction():
            if old.pending_key and old.key != shown:
                self._db.execute('UPDATE message SET prior_code=1 WHERE contact=? AND prior_code=0', (contact,))
                self._discard_confirmations(contact)
                self._db.execute('UPDATE contact SET last=NULL,weekly=NULL WHERE id=?', (contact,))
            self._db.execute("UPDATE contact SET key=?,sender=?,state='verified',pending=NULL WHERE id=?",
                             (shown.ed + shown.x, shown.contact_id, contact))
            self._retry()
        self._changed()
        return True

    def _retry(self):
        self._refused.clear()
        self._db.execute("UPDATE envelope SET opening='new' WHERE opening='unknown'")
        self._schedule()

    def rename(self, contact, name):
        name = clean_name(name)
        if name is None:
            return AddResult.INVALID_NAME
        if self._named(name) not in (None, contact):
            return AddResult.NAME_TAKEN
        with self._store.transaction():
            if not self._db.execute('UPDATE contact SET name=? WHERE id=? AND name<>?', (name, contact, name)).rowcount:
                return AddResult.UNCHANGED
        self._changed()
        return AddResult.REPLACED

    def _discard_confirmations(self, contact):
        # A text may already have been deleted. Its private delivery record outlives it.
        self._db.execute('DELETE FROM due WHERE id IN (SELECT id FROM delivered WHERE sender='
                         '(SELECT sender FROM contact WHERE id=?))', (contact,))

    def _stop_sends(self, contact):
        hour = self._now() // HOUR
        self._store.expire(hour)
        ids = list(self._db.execute('SELECT id FROM message WHERE contact=? AND secret IS NOT NULL', (contact,)))
        return sum(self._store.cancel(mid, hour) for mid, in ids)

    def cancel_pending(self, contact, shown):
        old = self._contact(contact)
        if not old or old.state != ContactState.KEY_CHANGED or old.pending_key != shown:
            return None
        with self._store.transaction():
            stopped = self._stop_sends(contact)
        self._changed(Change.OFFER if stopped else Change.OTHER)
        return stopped

    def remove_contact(self, contact):
        with self._store.transaction():
            stopped = self._stop_sends(contact)
            self._discard_confirmations(contact)
            self._db.execute('DELETE FROM contact WHERE id=?', (contact,))
        self._store.checkpoint()
        self._changed(Change.OFFER if stopped else Change.OTHER)

    def send(self, contact, text, days=3):
        return self.send_many([contact], text, days)

    def send_many(self, contacts, text, days=3):
        if not self.me:
            return SendResult.NO_IDENTITY
        if not 1 <= len(contacts) <= MAX_RECIPIENTS or len(set(contacts)) != len(contacts):
            return SendResult.INVALID_CONTACTS
        rows = [self._db.execute("SELECT * FROM contact WHERE id=? AND state='verified'", (cid,)).fetchone()
                for cid in contacts]
        if None in rows:
            return SendResult.NOT_VERIFIED
        text = text.strip()
        if not text:
            return SendResult.EMPTY
        if len(text.encode()) > MAX_TEXT_BYTES:
            return SendResult.TOO_LONG
        now = self._now()
        # Keep a burst of local writes ordered even on a millisecond clock.
        if now == self._last_send:
            now += 1
        hour = now // HOUR
        self._keys.rotate(now, self._wall())
        announcement = self._keys.extension(hour)
        if not announcement:
            raise OSError('no room for a current receive key')
        try:
            with self._store.transaction():
                self._store.highest = now
                self._store.expire(hour)
                active = self._store.scalar('SELECT count(*) FROM message WHERE secret IS NOT NULL')
                if active + len(rows) > self._limits.travelling:
                    return SendResult.FULL
                for row in rows:
                    key = row['weekly'] if row['last'] is not None and hour <= row['last'] else None
                    secret = new_secret()
                    env = seal(self._keys.identity, store.public(row['key']), text, now, expiry(now, days, self._rng),
                               secret, ext=announcement, receive_key=key)
                    if not self._store.carry(env, None, now, 'own'):
                        raise _Full
                    self._db.execute('INSERT INTO message(contact,text,created,received,expires,state,eid,secret,prior_code) '
                                     "VALUES (?,?,?,?,?,'waiting',?,?,0)",
                                     (row['id'], text, now, now, env.expires, env.id, secret))
        except _Full:
            return SendResult.FULL
        self._last_send = now
        self._changed(Change.OFFER)
        return SendResult.SAVED

    def cancel(self, message):
        with self._store.transaction():
            if not self._store.cancel(message, self._now() // HOUR):
                return False
        self._changed(Change.OFFER)
        return True

    def delete(self, message):
        with self._store.transaction():
            if not self._db.execute('DELETE FROM message WHERE id=? AND secret IS NULL', (message,)).rowcount:
                return False
        self._store.checkpoint()
        self._changed()
        return True

    # Private work. Nothing below is consulted by the encounter or eviction policy.

    def _schedule(self):
        if self._scheduled is None and self.me:
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:  # Synchronous callers drive maintain themselves.
                return
            self._scheduled = loop.call_soon(self._background)

    def _displaced(self, items):
        # A link already keeps its arrivals until the ACK has left. Never try those early.
        queued = {env.id for link in self._links for env, _ in link.queue}
        self._pending.extend((env, at) for env, at in items if env.id not in queued)
        if self._pending:
            self._schedule()

    def _background(self):
        self._scheduled = None
        self._open_batch()

    def _verified(self, sender):
        raw = self._store.scalar("SELECT key FROM contact WHERE sender=? AND state='verified'", (sender,))
        return store.public(raw) if raw is not None else None

    def _try(self, env, arrived, now):
        if not is_live(env.expires, now // HOUR):
            return 'new'
        if self._store.scalar('SELECT 1 FROM delivered WHERE sender IS NULL AND id=?', (env.id,)) or \
                self._store.scalar('SELECT 1 FROM message WHERE eid=?', (env.id,)):
            return 'seen'
        try:
            msg = open_envelope(env, self.me, self._keys.private(), self._verified)
        except Rejected as exc:
            return 'unknown' if exc.reason == 'UNKNOWN_SENDER' else 'other'
        if self._store.scalar('SELECT 1 FROM delivered WHERE sender=? AND commitment=?', (msg.sender, env.commit)):
            return 'seen'
        if (self._store.scalar('SELECT count(*) FROM delivered') >= self._limits.delivered or
                self._store.scalar('SELECT count(*) FROM delivered WHERE sender=?', (msg.sender,)) >=
                self._limits.per_contact):
            return 'waiting'
        contact = self._store.scalar('SELECT id FROM contact WHERE sender=?', (msg.sender,))
        self._db.execute('INSERT INTO delivered(id,until,sender,commitment) VALUES (?,?,?,?)',
                         (env.id, env.expires + 24, msg.sender, env.commit))
        self._db.execute('INSERT INTO message(contact,text,created,received,expires,state,eid,unsupported,unread) '
                         "VALUES (?,?,?,?,?,'received',?,?,1)",
                         (contact, msg.text, msg.created, arrived, env.expires, env.id, msg.type != TEXT))
        if pair := receive_key_of(msg):
            last, key = pair
            self._db.execute('UPDATE contact SET last=?,weekly=? WHERE id=? AND '
                             '(last IS NULL OR last<? OR (last=? AND weekly<?))', (last, key, contact, last, last, key))
        if self.receipts and msg.type == TEXT and msg.token != NO_TOKEN and not self._store.scalar(
                'SELECT 1 FROM receipt WHERE id=?', (env.id,)):
            # Use a separate source of randomness so even scripted offer order stays independent.
            release = now + 600_000 + secrets.randbelow(3_000_001)
            self._db.execute('INSERT INTO due VALUES (?,?,?,?)',
                             (env.id, env.receipt(msg.token).raw, env.expires, release))
        self._store.count('messages_opened')
        return 'delivered'

    def _open_batch(self):
        if not self.me:
            return False
        now = self._now()
        batch = []
        arrived = 0
        scanned = 0
        try:
            while self._pending and len(batch) < _BATCH:
                batch.append(self._pending.popleft())
            if len(batch) < _BATCH:
                # A concurrent session still owns its DATA until the ACK has left.
                queued = {env.id for env, _ in batch}
                queued.update(env.id for link in self._links for env, _ in link.queue)
                rows = self._db.execute("SELECT id,raw,expires,arrived FROM envelope WHERE opening='new' "
                                        "AND expires BETWEEN ? AND ? ORDER BY arrived,rowid LIMIT ?",
                                        (now // HOUR + 1, now // HOUR + 192, _BATCH + len(queued))).fetchall()
            else:
                rows = []
            with self._store.transaction():
                for key, raw, expires, at in rows:
                    if key not in queued:
                        if env := self._store.checked('envelope', key, raw, expires):
                            batch.append((env, at))
                        scanned += 1
                        if len(batch) == _BATCH or scanned == _BATCH:
                            break
                if batch:
                    # Even a batch of refused copies for somebody else commits a write.
                    self._db.execute('UPDATE meta SET batch=1-batch')
                for env, at in batch:
                    state = self._try(env, at, now)
                    self._db.execute("UPDATE envelope SET opening=? WHERE id=? AND opening='new'", (state, env.id))
                    arrived += state == 'delivered'
        except _STORAGE_ERRORS as exc:
            _check_write_error(exc)
            self._pending.extendleft(reversed(batch))
            return None
        for _ in range(arrived):
            self._changed(Change.ARRIVED)
        if self._pending or len(batch) == _BATCH or scanned == _BATCH:
            self._schedule()
            return True
        return False

    def maintain(self):
        wall = self._wall()
        if self._too_early(wall):
            return wall + 60_000
        try:
            return self._maintain(wall)
        except _STORAGE_ERRORS as exc:
            _check_write_error(exc)
            return wall + 60_000

    def _maintain(self, wall):
        if self._disable_pending:
            self.receipts = False
        now = self._store.time(wall)
        hour = now // HOUR
        if self.me:
            self._keys.rotate(now, wall)
        released = False
        elapsed = self._elapsed()
        flush = elapsed >= self._next_flush
        with self._store.transaction(flush=flush):
            expired = self._store.expire(hour)
            self._store.forget_deliveries(now, wall)
            rows = list(self._db.execute('SELECT id,raw,expires FROM due WHERE release<=? ORDER BY release LIMIT ?',
                                         (now, _BATCH)))
            for key, raw, expires in rows:
                receipt = self._store.checked('due', key, raw, expires)
                if not receipt or not is_live(receipt.expires, hour):
                    continue
                if self.me and self.receipts:
                    released |= self._store.learn(receipt, released=True) == STORED
                self._db.execute('DELETE FROM due WHERE id=?', (key,))
            self._db.execute('DELETE FROM met WHERE time<=?', (now - 24 * HOUR,))
        if flush:
            self._next_flush = elapsed + 60_000
        if released or expired:
            self._changed(Change.OFFER if released else Change.OTHER)
        more = self._open_batch()
        if more is None:
            return wall + 60_000
        due = self._store.scalar('SELECT min(release) FROM due')
        next_time = min((hour + 1) * HOUR, due or now + HOUR)
        return wall + (1 if more else max(1, next_time - now))

    # File exchange

    def export(self, out):
        if self.clock_waiting:
            raise OSError('waiting for clock')
        hour = self._now() // HOUR
        out.write(frames.FILE_MAGIC)
        n = 0
        keys = [key for key, in self._db.execute(
            'SELECT id FROM envelope WHERE expires BETWEEN ? AND ? LIMIT ?',
            (hour + 1, hour + 192, ALWAYS_ON.envelopes))]
        self._rng.shuffle(keys)
        for key in keys:
            if env := self._store.item(Envelope, key, hour):
                out.write(len(env.raw).to_bytes(2, 'big') + env.raw)
                n += 1
        for row in self._db.execute('SELECT id,raw,expires FROM receipt WHERE expires BETWEEN ? AND ? LIMIT ?',
                                    (hour + 1, hour + 192, ALWAYS_ON.receipts)):
            if receipt := self._store.checked('receipt', *row):
                out.write(RECEIPT_BYTES.to_bytes(2, 'big') + receipt.raw)
                n += 1
        return n

    def _admit(self, env, label, now, allowed):
        if self._store.known(env.id):
            status = KNOWN
        elif not is_live(env.expires, now // HOUR):
            status = REFUSED
        elif allowed and self._store.carry(env, label, now, 'new' if self.me else 'other'):
            status = STORED
        else:
            status = REFUSED
        self._store.count(('envelopes_refused', 'envelopes_stored', 'envelopes_known')[status])
        return status

    def _consider(self, env, status, now, queue):
        if not self.me or status == KNOWN or not is_live(env.expires, now // HOUR):
            return
        if status == REFUSED:
            if env.id in self._refused:
                return
            if len(self._refused) >= self._limits.tries:
                del self._refused[next(iter(self._refused))]
            self._refused[env.id] = None
        queue.append((env, now))

    def import_steps(self, source):
        label = 'file-' + secrets.token_hex(16)
        counts = [0, 0, 0]
        try:
            if _read(source, 8) != frames.FILE_MAGIC:
                raise ValueError('file header')
        except (ValueError, OSError):
            yield Imported(0, 0, 0, True)
            return
        seen = 0
        while seen < frames.MAX_FILE_ITEMS:
            if self.clock_waiting:
                raise OSError('waiting for clock')
            before = seen
            items = []
            done = damaged = False
            try:
                for _ in range(min(_BATCH, frames.MAX_FILE_ITEMS - seen)):
                    item = _file_item(source)
                    seen += 1
                    if item is not None:
                        items.append(item)
            except EOFError:
                done = True
            except (ValueError, OSError):
                done = damaged = True
            if items:
                self._import_batch(items, label, self._now(), counts)
            if done or seen == frames.MAX_FILE_ITEMS or len(self._pending) >= _BATCH:
                if self._open_batch() is None and len(self._pending) > self._limits.tries:
                    raise OSError('cannot process imported envelopes')
            elif items:
                self._schedule()
            if done and before and seen == before and not damaged:
                return
            yield Imported(counts[STORED], counts[KNOWN], counts[REFUSED], damaged)
            if done:
                return

    def import_(self, source):
        for result in self.import_steps(source):
            pass
        return result

    def _import_batch(self, items, label, now, counts):
        results = []
        room = self._limits.file_items - counts[STORED]
        try:
            with self._store.transaction():
                if not any(counts):
                    self._store.expire(now // HOUR)
                for item in items:
                    if isinstance(item, Envelope):
                        status = self._admit(item, label, now, room > 0)
                    elif self._store.scalar('SELECT 1 FROM receipt WHERE id=?', (item.id,)):
                        status = KNOWN
                    elif room and is_live(item.expires, now // HOUR):
                        status = self._store.learn(item)
                    else:
                        status = REFUSED
                    room -= status == STORED
                    results.append(status)
        except _STORAGE_ERRORS as exc:
            _check_write_error(exc)
            results = [REFUSED] * len(items)
        for item, status in zip(items, results):
            counts[status] += 1
            if isinstance(item, Envelope) and status == REFUSED:
                self._consider(item, status, now, self._pending)
        if STORED in results:
            self._changed(Change.OFFER)

    def open(self, initiator, neighbour, link):
        if self.clock_waiting or len(self._links) >= self._limits.links:
            return None
        if not initiator and sum(not s.engine.initiator for s in self._links) >= self._limits.incoming:
            return None
        session = Session(self, initiator, neighbour, link)
        self._links.add(session)
        return session


class Session:
    """NodeApi session and the store interface of one reference Encounter."""

    def __init__(self, node, initiator, neighbour, link):
        self.node, self.store, self.db = node, node._store, node._db
        self.label = neighbour
        self.moved = False
        self.outcome = None
        self.queue = []
        self.remaining = 0
        self.hour = node._now() // HOUR
        limits = encounter.Limits()
        if link == LinkKind.NETWORK:
            limits = encounter.Limits(listed=encounter.MAX_LISTED, total_seconds=300)
        try:
            self.engine = encounter.Encounter(self, initiator, self.hour, neighbour, node._rng.randbytes(8), limits,
                                              live_snapshot=self.inventory())
        except Exception:
            node._budget.release(self.label, self.remaining)
            raise

    @property
    def closed(self):
        return self.engine.closed

    def _time(self):
        return self.node._elapsed() / 1000

    def _active(self):
        if self.outcome is not None:
            return False
        if self.node.clock_waiting:
            self.engine.closed = 'error: clock'
            self.engine.outbox.clear()
            return False
        return True

    def start(self):
        if self._active():
            self.engine.start(self._time())

    def received(self, frame):
        if not self._active() or self.closed:
            return
        try:
            if frame and frame[0] == 8:
                self._receive_receipts(frame)
            else:
                self.engine.receive(frame, self._time())
        except _STORAGE_ERRORS as exc:
            _check_write_error(exc)
            self.engine.closed = 'error: storage'
            self.engine.outbox.clear()

    def tick(self):
        if self._active():
            self.engine.tick(self._time())

    def poll(self):
        if not self._active():
            return None
        try:
            return self._poll()
        except _STORAGE_ERRORS as exc:
            _check_write_error(exc)
            self.engine.closed = 'error: storage'
            self.engine.outbox.clear()
            return None

    def _poll(self):
        # An earlier ACK can be waiting on a slow link while another link closes a queued envelope.
        while frame := self.engine.poll(self._time()):
            if frame[0] == 6:
                key = Envelope(frame[1:]).id
                if self.envelope(key) is None:
                    self.engine.withdraw(key, self._time())
                    continue
            elif frame[0] == 8:
                live = tuple(r for r in frames.decode(frame).receipts if self.receipt(r.id) is not None)
                if not live:
                    continue
                self.moved = True
                return frames.Receipts(live).encode()
            return frame

    def end(self):
        if self.outcome is not None:
            return self.outcome
        complete = self.engine.complete
        self.engine.release_comparison()
        self.outcome = Outcome.MOVED if self.moved else Outcome.IDLE if complete else Outcome.FAILED
        self.node._links.remove(self)
        self.node._budget.release(self.label, self.remaining)
        suspect = bool(self.engine.peer and abs(self.engine.peer.hour - self.hour) >= 2)
        self.store.encounter(self.node._now(), self.label, complete, suspect)
        if self.queue:
            self.node._pending.extend(self.queue)
            self.queue.clear()
            self.node._open_batch()
        self.node._changed()
        return self.outcome

    def inventory(self):
        return self.store.inventory(self.hour)

    def room(self, via):
        self.remaining = self.node._budget.reserve(self.node._elapsed(), via)
        return self.remaining

    def envelope(self, key):
        return self.store.item(Envelope, key, self.node._now() // HOUR)

    def receipt(self, key):
        return self.store.item(Receipt, key, self.node._now() // HOUR)

    def choose(self, ids, count):
        if not ids or not count:
            return []
        carried = {key for key, in self.db.execute('SELECT id FROM envelope LIMIT ?', (ALWAYS_ON.envelopes,))}
        return offers((key for key in ids if key in carried), count, self.node._rng)

    def admit(self, envelope, via):
        budget = self.node._budget
        elapsed = self.node._elapsed()
        self.arrival = self.node._now()
        try:
            with self.store.transaction():
                status = self.node._admit(envelope, via, self.arrival, budget.can_store(elapsed, via))
        except _STORAGE_ERRORS as exc:
            _check_write_error(exc)
            status = REFUSED
            self.store.count('envelopes_refused')
        self.remaining -= 1
        if status == KNOWN:
            budget.release(via, 1)
        else:
            budget.consume(elapsed, via)
        if status == STORED:
            budget.record(elapsed, via)
            self.moved = True
            self.node._changed(Change.OFFER)
        self.status = status
        return status

    def consider(self, envelope):
        # The engine has queued the ACK. Do no private work until the link is gone.
        self.node._consider(envelope, self.status, self.arrival, self.queue)

    def _receive_receipts(self, frame):
        elapsed = self.node._elapsed()
        budget = self.node._budget
        self._receipt_room = budget.receipt_room(elapsed)
        self._learned = 0
        with self.store.transaction():
            self.engine.receive(frame, self._time())
        if self._learned:
            budget.receipts.extend([elapsed] * self._learned)
            self.moved = True
            self.node._changed(Change.OFFER)

    def learn(self, receipt, via):
        if self._learned >= self._receipt_room:
            return
        now = self.node._now()
        if not is_live(receipt.expires, now // HOUR):
            return
        self._learned += self.store.learn(receipt) == STORED

    def taken(self, key):
        self.moved = True
        try:
            with self.store.transaction():
                self.db.execute("UPDATE message SET state='travelling',taken=taken+1 "
                                "WHERE eid=? AND secret IS NOT NULL AND expires>?", (key, self.node._now() // HOUR))
                self.store.count('envelopes_taken')
        except _STORAGE_ERRORS as exc:
            _check_write_error(exc)
            return
        self.node._changed()
