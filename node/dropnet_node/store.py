# SPDX-License-Identifier: GPL-3.0-or-later
"""SQLite store. The caller owns transaction boundaries, including the commit before ACK."""
import os
import sqlite3
from collections import Counter, deque
from contextlib import contextmanager, nullcontext
from types import MappingProxyType

from .api import ChatMessage, Contact, ContactState, MessageState
from .envelope import ENVELOPE, RECEIPT, Envelope, PublicIdentity, Receipt, commit_of
from .frames import KNOWN, REFUSED, STORED
from .policy import ALWAYS_ON, HOUR, eviction

COUNTERS = ('encounters_done', 'encounters_broken', 'envelopes_stored', 'envelopes_known', 'envelopes_refused',
            'envelopes_taken', 'envelopes_evicted', 'envelopes_expired', 'messages_opened', 'receipts_learned',
            'receipts_released')

_SCHEMA = """
BEGIN;
PRAGMA user_version=2;
CREATE TABLE meta(identity BLOB, highest INTEGER NOT NULL CHECK(typeof(highest)='integer' AND highest>=0),
    receipts INTEGER NOT NULL CHECK(receipts IN (0,1)), last INTEGER,
    damaged INTEGER DEFAULT 0, batch INTEGER DEFAULT 0);
CREATE TABLE counter(name TEXT PRIMARY KEY, n INTEGER NOT NULL);
CREATE TABLE contact(
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE, key BLOB UNIQUE, sender BLOB UNIQUE,
    state TEXT, pending BLOB UNIQUE, last INTEGER, weekly BLOB);
CREATE TABLE message(
    id INTEGER PRIMARY KEY AUTOINCREMENT, contact INTEGER REFERENCES contact(id) ON DELETE CASCADE,
    text TEXT, created INTEGER, received INTEGER, expires INTEGER, state TEXT, taken INTEGER DEFAULT 0,
    unsupported INTEGER DEFAULT 0, unread INTEGER DEFAULT 0, eid BLOB UNIQUE, secret BLOB, prior_code INTEGER);
CREATE INDEX travelling ON message(expires) WHERE secret IS NOT NULL;
CREATE INDEX unread ON message(contact) WHERE unread=1;
CREATE TABLE envelope(
    id BLOB PRIMARY KEY CHECK(typeof(id)='blob' AND length(id)=16),
    raw BLOB CHECK(typeof(raw)='blob' AND length(raw) IN (501,1013)),
    expires INTEGER NOT NULL, via TEXT, arrived INTEGER NOT NULL, opening TEXT);
CREATE INDEX opening ON envelope(opening,arrived);
CREATE TABLE occupancy(label TEXT PRIMARY KEY, n INTEGER NOT NULL);
CREATE TRIGGER occupy AFTER INSERT ON envelope WHEN new.via IS NOT NULL BEGIN
    INSERT INTO occupancy VALUES (new.via,1) ON CONFLICT(label) DO UPDATE SET n=n+1;
END;
CREATE TRIGGER vacate AFTER DELETE ON envelope WHEN old.via IS NOT NULL BEGIN
    UPDATE occupancy SET n=n-1 WHERE label=old.via;
    DELETE FROM occupancy WHERE label=old.via AND n=0;
END;
CREATE TABLE remembered(id BLOB PRIMARY KEY, expires INTEGER, had INTEGER);
CREATE TABLE receipt(id BLOB PRIMARY KEY CHECK(typeof(id)='blob' AND length(id)=16),
    raw BLOB CHECK(typeof(raw)='blob' AND length(raw)=53), expires INTEGER NOT NULL, had INTEGER);
CREATE TABLE due(id BLOB PRIMARY KEY, raw BLOB CHECK(typeof(raw)='blob' AND length(raw)=53),
    expires INTEGER NOT NULL, release INTEGER);
CREATE INDEX release ON due(release);
CREATE TABLE met(time INTEGER, label TEXT, suspect INTEGER, complete INTEGER);
CREATE INDEX recent ON met(time);
"""

_DELIVERED = """
CREATE TABLE delivered(id BLOB UNIQUE, until INTEGER, sender BLOB, commitment BLOB, seen INTEGER,
    PRIMARY KEY(sender,commitment));
"""

_INDEXES = """
CREATE INDEX conversation ON message(contact,received,id);
CREATE INDEX expiry ON envelope(expires,id);
CREATE INDEX forget ON remembered(expires,id);
CREATE INDEX drop_receipt ON receipt(expires,id);
CREATE INDEX arrival ON envelope(arrived);
CREATE INDEX largest ON occupancy(n);
CREATE INDEX retention ON delivered(until);
CREATE INDEX observed ON delivered(seen) WHERE seen IS NOT NULL;
"""

_UPGRADE = """
BEGIN;
PRAGMA user_version=2;
ALTER TABLE meta ADD COLUMN damaged INTEGER DEFAULT 0;
ALTER TABLE meta ADD COLUMN batch INTEGER DEFAULT 0;
ALTER TABLE delivered RENAME TO previous_deliveries;
""" + _DELIVERED + """
INSERT INTO delivered(id,until) SELECT id,until FROM previous_deliveries;
DROP TABLE previous_deliveries;
DROP INDEX conversation;
DROP INDEX expiry;
DROP INDEX owners;
DROP INDEX forget;
DROP INDEX drop_receipt;
"""


def public(raw):
    if not isinstance(raw, bytes) or len(raw) != 64:
        raise ValueError('invalid stored contact')
    return PublicIdentity(raw[:32], raw[32:])


def contact(row):
    return Contact(row['id'], row['name'], public(row['key']), ContactState(row['state']),
                   public(row['pending']) if row['pending'] is not None else None)


def message(row):
    return ChatMessage(row['id'], row['contact'], row['text'], row['created'], row['received'],
                       row['expires'] * HOUR, MessageState(row['state']), row['taken'], bool(row['unsupported']),
                       bool(row['unread']), None if row['prior_code'] is None else bool(row['prior_code']))


class Store:
    def __init__(self, path, limits, identity, create, legacy_sender):
        self.limits = limits
        self.on_displaced = None
        self._inventory = None
        self._counts = Counter()
        self._met = deque(maxlen=100_000)
        if not create and path.stat().st_size < 100:
            raise ValueError('empty or truncated DropNet database')
        if create:
            os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        db = self.db = sqlite3.connect(path, timeout=0)
        try:
            db.row_factory = sqlite3.Row
            db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 64 * 1024)
            db.execute('PRAGMA trusted_schema=OFF')
            db.execute('PRAGMA foreign_keys=ON')
            db.execute('PRAGMA secure_delete=ON')
            if not create:
                version = self.scalar('PRAGMA user_version')
                if version not in (1, 2):
                    raise ValueError('unsupported DropNet database version')
                if self.scalar('PRAGMA quick_check(1)') != 'ok':
                    raise ValueError('damaged DropNet database')
                if self.scalar('SELECT count(*) FROM meta') != 1 or \
                        self.scalar('SELECT identity FROM meta') != identity:
                    raise ValueError('DropNet identity or carrier mode does not match the database')
                for table in ('contact', 'message', 'envelope', 'occupancy', 'receipt', 'remembered',
                              'delivered', 'due', 'met'):
                    db.execute(f'SELECT * FROM {table} LIMIT 0')
                if len(self.counters()) != len(COUNTERS):
                    raise ValueError('damaged DropNet counters')
            if self.scalar('PRAGMA journal_mode=WAL') != 'wal':
                raise ValueError('DropNet database requires WAL')
            db.execute('PRAGMA synchronous=FULL')
            if create:
                with db:
                    db.executescript(_SCHEMA + _DELIVERED + _INDEXES)
                    db.execute('INSERT INTO meta(identity,highest,receipts,last) VALUES (?,0,1,NULL)', (identity,))
                    db.executemany('INSERT INTO counter VALUES (?,0)', [(name,) for name in COUNTERS])
            elif version == 1:
                with db:
                    db.executescript(_UPGRADE + _INDEXES)
                    self._upgrade_delivered(legacy_sender)
            if not create:
                # Additive v2 extension. Old rows (also those written by an older app) have unknown provenance.
                if not any(row['name'] == 'prior_code' for row in db.execute('PRAGMA table_info(message)')):
                    db.execute('ALTER TABLE message ADD COLUMN prior_code INTEGER')
                # Older databases may still have unpublished receipts after disabling or removing a contact.
                with db:
                    db.execute('DELETE FROM due WHERE (SELECT receipts FROM meta)=0 OR NOT EXISTS (SELECT 1 FROM delivered d '
                               'JOIN contact c ON c.sender=d.sender WHERE d.id=due.id)')
            db.execute('CREATE INDEX IF NOT EXISTS receipt_choice ON receipt(had,expires)')
            if not create:
                db.execute('DROP INDEX IF EXISTS preference')
            self.highest, self.last = db.execute('SELECT highest,last FROM meta').fetchone()
        except Exception:
            db.close()
            raise

    def _upgrade_delivered(self, legacy_sender):
        # If either the conversation or the carried copy has gone, retain the
        # old id until expiry. There was no private copy of the commitment.
        rows = self.db.execute(
            'SELECT d.id,c.sender,c.key,e.raw,r.raw,q.raw FROM delivered d JOIN message m ON m.eid=d.id '
            'JOIN contact c ON c.id=m.contact LEFT JOIN envelope e ON e.id=d.id '
            'LEFT JOIN receipt r ON r.id=d.id LEFT JOIN due q ON q.id=d.id')
        for key, sender, contact_key, raw, receipt, due in rows:
            for kind, data in ((Envelope, raw), (Receipt, receipt), (Receipt, due)):
                if data is None:
                    continue
                try:
                    item = kind(data)
                except ValueError:
                    continue
                if item.id != key:
                    continue
                # The contact number can survive a key change. Only the signed envelope
                # can confirm the sender. A receipt alone may help with replay, never publication.
                if kind is Envelope:
                    if legacy_sender(item, public(contact_key)) != sender:
                        break
                elif due is not None:
                    self.db.execute('DELETE FROM due WHERE id=?', (key,))
                commit = item.commit if kind is Envelope else commit_of(data[37:])
                self.db.execute('UPDATE OR IGNORE delivered SET sender=?,commitment=? WHERE id=?',
                                (sender, commit, key))
                break

    def checkpoint(self):
        self.db.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone()

    def scalar(self, sql, args=()):
        row = self.db.execute(sql, args).fetchone()
        return row[0] if row is not None else None

    def count(self, name, n=1):
        self._counts[name] += n

    def counters(self):
        return {k: v + self._counts[k] for k, v in self.db.execute('SELECT name,n FROM counter LIMIT 12')
                if k in COUNTERS and type(v) is int}

    def time(self, wall):
        if wall >= self.highest or wall < self.highest - 24 * HOUR:
            self.highest = wall
        return self.highest

    def encounter(self, now, label, complete, suspect):
        self.count('encounters_done' if complete else 'encounters_broken')
        if complete:
            self.last = now
            self._met.append((now, label, suspect))

    def neighbours(self, now):
        today = now - 24 * HOUR
        recent = self.scalar('SELECT count(*) FROM met WHERE complete=1 AND time>?', (now - HOUR,))
        latest = dict(self.db.execute('SELECT label,suspect FROM met WHERE complete=1 AND time>? ORDER BY rowid',
                                      (today,)))
        for at, label, suspect in self._met:
            if at > today:
                latest[label] = suspect
                recent += at > now - HOUR
        different = sum(latest.values())
        return recent, different >= 2 and different * 2 > len(latest)

    @contextmanager
    def transaction(self, *, flush=False):
        # A known DATA or an empty encounter should not cause a durable write.
        before = self.db.total_changes
        counts = self._counts.copy()
        self._displaced = displaced = []
        try:
            with self.db:
                yield
                if not flush and before == self.db.total_changes:
                    return
                self.db.execute('UPDATE meta SET highest=?,last=? WHERE highest<>? OR last IS NOT ?',
                                (self.highest, self.last, self.highest, self.last))
                if self._counts:
                    self.db.executemany('UPDATE counter SET n=n+? WHERE name=?',
                                        [(v, k) for k, v in self._counts.items()])
                if self._met:
                    self.db.executemany('INSERT INTO met VALUES (?,?,?,1)', self._met)
                    self.db.execute('DELETE FROM met WHERE rowid<=(SELECT max(rowid)-100000 FROM met)')
        except BaseException:
            self._counts = counts
            self._inventory = None
            raise
        finally:
            self._displaced = None
        self._counts.clear()
        self._met.clear()
        if displaced:
            self.on_displaced(displaced)

    def expire(self, hour):
        n = self.db.execute('DELETE FROM envelope WHERE expires<=?', (hour,)).rowcount
        if n:
            self._inventory = None
            self.count('envelopes_expired', n)
        self.db.execute("UPDATE message SET state='expired', secret=NULL WHERE secret IS NOT NULL AND expires<=?",
                        (hour,))
        for table in ('receipt', 'remembered', 'due'):
            if self.db.execute(f'DELETE FROM {table} WHERE expires<=?', (hour,)).rowcount:
                self._inventory = None
        return n

    def forget_deliveries(self, now, wall):
        hour = min(now, wall) // HOUR
        self.db.execute('UPDATE delivered SET seen=NULL WHERE seen IS NOT NULL AND (until>? OR seen>?)',
                        (hour, wall))
        self.db.execute('UPDATE delivered SET seen=? WHERE until<=? AND seen IS NULL', (wall, hour))
        if self.db.execute('DELETE FROM delivered WHERE seen<=?', (wall - HOUR,)).rowcount:
            self.db.execute("UPDATE envelope SET opening='new' WHERE opening='waiting'")

    def inventory(self, hour):
        if self._inventory is not None and hour == self._inventory_hour:
            return self._inventory
        result = {}
        for table, tag, limit in (('envelope', ENVELOPE, ALWAYS_ON.envelopes),
                                  ('remembered', ENVELOPE, ALWAYS_ON.remembered),
                                  ('receipt', RECEIPT, ALWAYS_ON.receipts)):
            rows = self.db.execute(f'SELECT id,expires FROM {table} WHERE expires BETWEEN ? AND ? LIMIT ?',
                                   (hour + 1, hour + 192, limit + 1))
            rows.row_factory = None
            for index, (key, expires) in enumerate(rows):
                if index >= limit:
                    raise ValueError('oversized DropNet inventory')
                if not isinstance(key, bytes) or len(key) != 16 or type(expires) is not int or key in result:
                    raise ValueError('damaged DropNet inventory')
                result[key] = tag, expires
        self._inventory = MappingProxyType(result)
        self._inventory_hour = hour
        return self._inventory

    def checked(self, table, key, raw, expires):
        try:
            if isinstance(raw, bytes):
                item = Envelope(raw) if table == 'envelope' else Receipt(raw)
                if item.id == key and item.expires == expires:
                    return item
        except ValueError:
            pass
        with nullcontext() if self.db.in_transaction else self.db:
            self._inventory = None
            self.db.execute(f'DELETE FROM {table} WHERE id=?', (key,))
            self.db.execute('UPDATE meta SET damaged=damaged+1')
            if table == 'envelope':
                self.db.execute("UPDATE message SET state='cancelled',secret=NULL "
                                "WHERE eid=? AND secret IS NOT NULL", (key,))
        return None

    def item(self, kind, key, hour, *, allow_future=False):
        table = 'envelope' if kind is Envelope else 'receipt'
        row = self.db.execute(f'SELECT raw,expires FROM {table} WHERE id=? AND expires BETWEEN ? AND ?',
                              (key, hour + 1, 0xffffffff if allow_future else hour + 192)).fetchone()
        if row:
            return self.checked(table, key, *row)

    def known(self, key):
        return any(self.scalar(f'SELECT 1 FROM {table} WHERE id=?', (key,))
                   for table in ('envelope', 'remembered', 'receipt'))

    def _remember(self, key, expires, had):
        if self.scalar('SELECT count(*) FROM remembered') < self.limits.remembered:
            self.db.execute('INSERT INTO remembered VALUES (?,?,?)', (key, expires, had))

    def _remove_envelope(self, key):
        # A file import can lose a stored copy to a receipt or eviction before
        # background opening runs. Keep it only until the transaction commits.
        if self.on_displaced:
            row = self.db.execute("SELECT raw,expires,arrived FROM envelope WHERE id=? AND opening='new'",
                                  (key,)).fetchone()
            if row and (env := self.checked('envelope', key, row['raw'], row['expires'])):
                self._displaced.append((env, row['arrived']))
        self.db.execute('DELETE FROM envelope WHERE id=?', (key,))

    def carry(self, env, via, now, opening):
        if self.scalar('SELECT count(*) FROM envelope') >= self.limits.envelopes:
            largest = self.scalar('SELECT max(n) FROM occupancy')
            if largest is None:
                return False
            # A local write has no group of evictable copies.
            mine = 0 if via is None else self.scalar('SELECT n FROM occupancy WHERE label=?', (via,)) or 0
            minimum, cutoff = eviction(largest, mine, now)
            # Drive the join from the arrival index and stop at the first match.
            query = ('SELECT id,expires FROM envelope INDEXED BY arrival '
                     'CROSS JOIN occupancy ON label=via WHERE ')
            if cutoff is None:
                condition, args = 'n=?', (minimum,)
            else:
                condition, args = 'n>=? AND arrived<=?', (minimum, cutoff)
            old = self.db.execute(query + condition + ' ORDER BY arrived,envelope.rowid LIMIT 1', args).fetchone()
            if old is None:
                return False
            key, expires = old
            self._inventory = None
            self._remove_envelope(key)
            self._remember(key, expires, True)
            self.count('envelopes_evicted')
        self._inventory = None
        self.db.execute('INSERT INTO envelope VALUES (?,?,?,?,?,?)', (env.id, env.raw, env.expires, via, now, opening))
        return True

    def learn(self, receipt, released=False):
        key = receipt.id
        if self.scalar('SELECT 1 FROM receipt WHERE id=?', (key,)):
            return KNOWN
        carried = self.scalar('SELECT 1 FROM envelope WHERE id=?', (key,))
        # A local confirmation has priority even if relay admission was refused.
        had = bool(released or carried or self.scalar('SELECT had FROM remembered WHERE id=?', (key,)))
        if self.scalar('SELECT count(*) FROM receipt') >= self.limits.receipts:
            if not had:
                return REFUSED
            old = self.db.execute('SELECT id,expires,had FROM receipt ORDER BY had,expires,rowid LIMIT 1').fetchone()
            if old is None:
                return REFUSED
            self.db.execute('DELETE FROM receipt WHERE id=?', (old['id'],))
        else:
            old = None
        self._inventory = None
        if carried:
            self._remove_envelope(key)
        self.db.execute('DELETE FROM remembered WHERE id=?', (key,))
        if old is not None:
            self._remember(*old)
        self.db.execute('DELETE FROM due WHERE id=?', (key,))
        self.db.execute('INSERT INTO receipt VALUES (?,?,?,?)', (key, receipt.raw, receipt.expires, had))
        self.db.execute("UPDATE message SET state='delivered',secret=NULL WHERE eid=? AND secret IS NOT NULL", (key,))
        self.count('receipts_released' if released else 'receipts_learned')
        return STORED

    def cancel(self, mid, hour):
        row = self.db.execute('SELECT eid,secret FROM message WHERE id=? AND secret IS NOT NULL', (mid,)).fetchone()
        if row is None:
            return False
        envelope = self.item(Envelope, row['eid'], hour, allow_future=True)
        if envelope is None:
            return False
        self.db.execute("UPDATE message SET state='cancelled',secret=NULL WHERE id=?", (mid,))
        secret = row['secret']
        receipt = envelope.receipt(secret) if isinstance(secret, bytes) and len(secret) == 16 else None
        if receipt is None or receipt.id != envelope.id:
            # Stop the local copy. A damaged secret cannot withdraw remote copies.
            self.db.execute('DELETE FROM envelope WHERE id=? AND via IS NULL', (envelope.id,))
            self.db.execute('UPDATE meta SET damaged=damaged+1')
            self._inventory = None
        elif self.learn(receipt, released=True) != STORED:
            raise ValueError('cannot store cancellation')
        return True
