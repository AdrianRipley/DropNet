# SPDX-License-Identifier: GPL-3.0-or-later
import os
import sqlite3
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dropnet_node import envelope as e
from dropnet_node.api import LinkKind
from dropnet_node.node import FolderInUse, Node
from dropnet_node.store import Store
from test_node import START, load
from dropnet_node.policy import HOUR


class StoreTest(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.folder = Path(root.name) / 'data'
        self.keys = self.folder / 'keys.bin'
        self.db = self.folder / 'node.db'

    def node(self, **args):
        n = Node(self.folder, **args)
        self.addCleanup(n.close)
        return n

    def test_permissions_lock_and_erase(self):
        a = self.node()
        if os.name != 'nt':
            self.assertEqual(0o700, self.folder.stat().st_mode & 0o777)
            self.assertEqual(0o600, self.keys.stat().st_mode & 0o777)
        self.assertEqual('wal', a._store.scalar('PRAGMA journal_mode'))
        self.assertEqual(2, a._store.scalar('PRAGMA synchronous'))
        with self.assertRaises(FolderInUse):
            Node.erase(self.folder)
        with self.assertRaises(FolderInUse):
            self.node()
        check = """import sys
from dropnet_node.node import Node, FolderInUse
try:
    Node(sys.argv[1])
except FolderInUse:
    sys.exit(0)
sys.exit(1)"""
        subprocess.run([sys.executable, '-c', check, self.folder], check=True, cwd=Path(__file__).resolve().parents[1])
        a.close()
        b = self.node()
        self.assertEqual(a.me, b.me)
        b.close()
        Node.erase(self.folder)
        self.assertFalse(self.keys.exists() or self.db.exists())
        self.assertNotEqual(a.me, self.node().me)

    def test_damaged_and_missing_keys(self):
        self.node().close()
        data = bytearray(self.keys.read_bytes())
        data[-1] ^= 1
        self.keys.write_bytes(data)
        with self.assertRaises(ValueError):
            self.node()
        self.assertEqual(data, self.keys.read_bytes())
        self.keys.unlink()
        with self.assertRaises(FileNotFoundError):
            self.node()
        self.assertFalse(self.keys.exists())

    def test_new_receipt_index_replaces_the_old_one(self):
        n = self.node()
        n._db.executescript('DROP INDEX IF EXISTS receipt_choice; CREATE INDEX IF NOT EXISTS preference ON receipt(had);')
        n.close()
        n = self.node()
        indexes = {row['name'] for row in n._db.execute('PRAGMA index_list(receipt)')}
        self.assertIn('receipt_choice', indexes)
        self.assertNotIn('preference', indexes)

    def test_damaged_or_newer_database(self):
        self.node().close()
        db = sqlite3.connect(self.db)
        db.execute('PRAGMA user_version=9')
        db.close()
        with self.assertRaisesRegex(ValueError, 'version'):
            self.node()
        for content in (b'', b'not a database' * 50):
            self.db.write_bytes(content)
            with self.assertRaises((ValueError, sqlite3.DatabaseError)):
                self.node()
            self.assertEqual(content, self.db.read_bytes())
        self.db.unlink()
        with self.assertRaises(ValueError):
            self.node()

    def test_keys_atomic_and_never_in_database(self):
        now = 494_000 * HOUR
        node = self.node(wall=lambda: now)
        old = self.keys.read_bytes()
        now += 168 * HOUR
        with patch('dropnet_node.keys.os.replace', side_effect=OSError):
            self.assertEqual(now + 60_000, node.maintain())
        self.assertEqual(old, self.keys.read_bytes())
        self.assertEqual(1, len(node._keys.weeks))
        node.maintain()
        node.close()
        for secret in [node._keys.identity.ed_seed, *node._keys.private()]:
            self.assertNotIn(secret, self.db.read_bytes())

    def test_clock_sticks_for_a_day_and_key_deletion_needs_two_observations(self):
        start = now = 494_000 * HOUR
        n = self.node(wall=lambda: now)
        key = n._keys.weeks[0][2]
        now -= 24 * HOUR
        self.assertEqual(start, n._now())
        now -= 1
        n.maintain()
        self.assertEqual(now, n._now())
        now = start + 530 * HOUR
        n.maintain()
        n.close()
        now = start
        n = self.node(wall=lambda: now)
        self.assertIn(key, n._keys.private())
        now += 528 * HOUR
        n.maintain()
        now += HOUR - 1
        n.maintain()
        self.assertIn(key, n._keys.private())
        n.close()
        now += 1
        n = self.node(wall=lambda: now)
        self.assertNotIn(key, n._keys.private())
        self.assertNotIn(key, self.keys.read_bytes())

    def test_key_file_and_directory_synced_on_rotation(self):
        now = START * HOUR
        node = self.node(wall=lambda: now)
        calls, sync = [], os.fsync

        def record(fd):
            calls.append('dir' if stat.S_ISDIR(os.fstat(fd).st_mode) else 'file')
            sync(fd)

        now += 168 * HOUR
        with patch('dropnet_node.keys.os.fsync', side_effect=record):
            node.maintain()
        self.assertEqual(['file'] if os.name == 'nt' else ['file', 'dir'], calls)

    def test_wall_must_also_be_past_key_expiry(self):
        wall = START * HOUR
        n = self.node(wall=lambda: wall)
        key = n._keys.weeks[0][2]
        wall += 530 * HOUR
        n.maintain()
        wall -= 4 * HOUR
        n.maintain()
        self.assertEqual((START + 530) * HOUR, n._now())
        wall += 5 * HOUR
        n.maintain()
        self.assertIn(key, n._keys.private())

    def test_disk_full_during_start_or_private_work(self):
        wall = START * HOUR
        self.node(wall=lambda: wall).close()
        failure = sqlite3.OperationalError('database or disk is full')
        with patch.object(Store, 'expire', side_effect=failure):
            n = self.node(wall=lambda: wall)
            self.assertEqual(wall + 60_000, n.maintain())
            self.assertEqual(0, n.overview().unread)
        sender = e.LocalIdentity.generate()
        n.add_contact('friend', sender.public.code(), True)
        msg = e.seal(sender, n.me, 'text', wall, START + 10, e.new_secret())
        with patch.object(n, '_try', side_effect=failure):
            load(n, [msg])
            self.assertEqual(wall + 60_000, n.maintain())
        n.maintain()
        self.assertEqual(1, n.overview().unread)

    def test_programming_and_database_errors_surface(self):
        n = self.node()
        with patch.object(Store, 'inventory', side_effect=TypeError('bug')):
            with self.assertRaisesRegex(TypeError, 'bug'):
                n.open(False, 'p', LinkKind.NETWORK)
        with patch.object(Store, 'expire', side_effect=sqlite3.DatabaseError('malformed')):
            with self.assertRaisesRegex(sqlite3.DatabaseError, 'malformed'):
                n.maintain()
        n._db.execute('DROP TABLE envelope')
        with self.assertRaisesRegex(sqlite3.OperationalError, 'envelope'):
            n.maintain()

    def test_secure_delete_and_checkpoint(self):
        n = self.node()
        self.assertEqual(1, n._store.scalar('PRAGMA secure_delete'))
        contact = n.add_contact('friend', e.LocalIdentity.generate().public.code(), True)[1]
        for remove in (False, True):
            text = 'sensitive body ' * 20
            n.send(contact.id, text)
            mid = n.messages(contact.id, 1)[0].id
            if remove:
                n.remove_contact(contact.id)
            else:
                n.cancel(mid)
                n.delete(mid)
            self.assertEqual(0, (self.folder / 'node.db-wal').stat().st_size)
            self.assertNotIn(text.strip().encode(), self.db.read_bytes())

    def test_schema_upgrade_preserves_conversation_and_delivery(self):
        self.upgrade_delivery()

    def test_schema_upgrade_uses_valid_due_if_carried_copy_is_damaged(self):
        self.upgrade_delivery(damage=True)

    def test_schema_upgrade_never_assigns_a_confirmation_to_a_replacement_key(self):
        self.upgrade_delivery(replaced=True)

    def upgrade_delivery(self, damage=False, replaced=False):
        now = START * HOUR
        n = self.node(wall=lambda: now)
        sender = e.LocalIdentity.generate()
        contact = n.add_contact('friend', sender.public.code(), True)[1]
        token = e.new_secret()

        def sealed():
            return e.seal(sender, n.me, 'same', now, START + 5, token)

        load(n, [sealed()])
        n.close()
        db = sqlite3.connect(self.db)
        db.executescript("""
            PRAGMA user_version=1;
            DROP INDEX observed;
            DROP INDEX largest;
            DROP INDEX arrival;
            CREATE INDEX owners ON envelope(via,arrived);
            ALTER TABLE delivered RENAME TO old;
            CREATE TABLE delivered(id BLOB PRIMARY KEY, until INTEGER);
            INSERT INTO delivered SELECT id,until FROM old;
            DROP TABLE old;
            CREATE INDEX retention ON delivered(until);
            ALTER TABLE meta RENAME TO old;
            CREATE TABLE meta AS SELECT identity,highest,receipts,last FROM old;
            DROP TABLE old;
        """)
        if damage:
            with db:
                db.execute('UPDATE envelope SET raw=zeroblob(501)')
        if replaced:
            new = e.LocalIdentity.generate().public
            with db:
                db.execute('UPDATE contact SET key=?,sender=?', (new.ed + new.x, new.contact_id))
        db.close()
        n = self.node(wall=lambda: now)
        self.assertEqual(2, n._store.scalar('PRAGMA user_version'))
        if replaced:
            self.assertEqual(0, n._store.scalar('SELECT count(*) FROM due'))
            self.assertEqual(1, n._store.scalar('SELECT count(*) FROM delivered WHERE sender IS NULL'))
            self.assertEqual(['same'], [m.text for m in n.messages(contact.id, 10)])
            return
        self.assertEqual(1, load(n, [sealed()]).stored)
        self.assertEqual(['same'], [m.text for m in n.messages(contact.id, 10)])
        self.assertEqual(0 if damage else 1, n._store.scalar('SELECT count(*) FROM due'))
