# SPDX-License-Identifier: GPL-3.0-or-later
"""Complements test_vectors with a coverage manifest and actual durable imports."""
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dropnet_node import envelope as e, frames as f
from dropnet_node.api import AddResult, SendResult
from dropnet_node.node import Node
from dropnet_node.policy import HOUR
from test_vectors import H, VECTORS, load


class Stream(io.BytesIO):
    def read(self, size=-1):
        if not 0 < size <= 1024:
            raise AssertionError('unbounded read')
        return super().read(size)


class NodeVectors(unittest.TestCase):
    def test_manifest(self):
        sections = {'hpke': 1, 'identities': 3, 'envelopes': 28, 'unsupported_envelopes': 3, 'invalid_envelopes': 41,
                    'invalid_codes': 15, 'key_verdicts': 2, 'deliveries': 10, 'frames': 18, 'invalid_frames': 32,
                    'values': 3, 'invalid_values': 8, 'encounters': 16, 'invalid_encounters': 17, 'files': 11}
        self.assertEqual({'README.md', 'invalid_public_keys.txt'} | {k + '.txt' for k in sections},
                         {p.name for p in VECTORS.iterdir() if p.is_file()})
        for name, count in sections.items():
            cases = load(name + '.txt')
            self.assertEqual(count, len(cases), name)
            self.assertEqual(count, len({title for title, rows in cases if rows}), name)

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.people = {}
        for name, values in load('identities.txt'):
            v = dict(values)
            self.people[name] = e.LocalIdentity(H(v['ed_seed']), H(v['x_private']))

    def test_invalid_codes(self):
        node = Node(self.root, wall=lambda: 494000 * HOUR)
        self.addCleanup(node.close)
        base = self.people['alice'].public
        cases = [line.split(' ', 2) for line in (VECTORS / 'invalid_public_keys.txt').read_text().splitlines()
                 if line and not line.startswith('#')]
        self.assertEqual(26, len(cases))
        for kind, raw, reason in cases:
            self.assertIn(kind, ('ed25519', 'x25519'))
            key = e.PublicIdentity(H(raw), base.x) if kind == 'ed25519' else e.PublicIdentity(base.ed, H(raw))
            self.assertEqual(AddResult.INVALID_CODE, node.add_contact('test', key.code(), True)[0], reason)

    def test_non_urlsafe_codes_are_rejected_without_decoder_warnings(self):
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter('error', DeprecationWarning)
            for char in '+/':
                with self.assertRaises(ValueError):
                    e.PublicIdentity.parse(e.CODE_PREFIX + char + 'A' * 85)

    def test_streams(self):
        for i, (name, values) in enumerate(load('files.txt')):
            v = dict(values)
            n = Node(self.root / str(i), carrier=True, wall=lambda: 494000 * HOUR)
            try:
                result = n.import_(Stream(H(v['file'])))
                self.assertEqual(bool(int(v['damaged'])), result.damaged, name)
                self.assertEqual(len(v['items'].split()), result.stored, name)
                out = io.BytesIO()
                self.assertEqual(len(set(v['items'].split())), n.export(out), name)
                self.assertEqual(set(v['items'].split()), {x.id.hex() for x in f.read_file(out.getvalue())})
            finally:
                n.close()

    def test_deliveries(self):
        cases = load('deliveries.txt')
        self.assertEqual(10, len(cases))
        alice = self.people['alice'].public
        for i, (title, rows) in enumerate(cases):
            with self.subTest(story=title):
                hour = int(rows[0][1])
                with patch.object(e.LocalIdentity, 'generate', return_value=self.people['bob']):
                    node = Node(self.root / str(i), wall=lambda: hour * HOUR)
                self.addCleanup(node.close)
                _, contact = node.add_contact('sender', alice.code(), True)
                for field, value in rows:
                    if field == 'hour':
                        hour = int(value)
                        node.maintain()
                    elif field == 'envelope':
                        before = node.overview().unread
                        due = node._store.scalar('SELECT count(*) FROM due')
                        result = node.import_(Stream(f.write_file([e.Envelope(H(value))])))
                        self.assertFalse(result.damaged)
                    elif field == 'shown':
                        self.assertEqual(int(value), node.overview().unread - before)
                        if value == '0':
                            self.assertEqual(due, node._store.scalar('SELECT count(*) FROM due'))
                    elif field == 'key':
                        with patch('dropnet_node.node.seal', wraps=e.seal) as seal:
                            self.assertEqual(SendResult.SAVED, node.send(contact.id, 'reply'))
                        self.assertEqual(H(value), seal.call_args.kwargs['receive_key'] or alice.x)
                    else:
                        self.fail(field)
                node.close()

    def test_node_opens_only_valid_and_never_acknowledges_unsupported(self):
        hour = 494000
        with patch.object(e.LocalIdentity, 'generate', return_value=self.people['bob']):
            node = Node(self.root, wall=lambda: hour * HOUR)
        self.addCleanup(node.close)
        _, contact = node.add_contact('sender', self.people['alice'].public.code(), True)
        shown = 0
        for group in ('invalid_envelopes', 'unsupported_envelopes', 'envelopes'):
            for title, rows in load(group + '.txt'):
                v = dict(rows)
                hour = 0 if v.get('expires') == '1' else 494000
                if 'receive_private' in v:
                    node._keys.weeks.append((494000, 0, H(v['receive_private'])))
                previous = node.overview().unread
                env = e.Envelope(H(v['envelope']))
                result = node.import_(Stream(f.write_file([env])))
                self.assertEqual(1, result.stored, title)
                valid = group != 'invalid_envelopes'
                shown += valid
                self.assertEqual(previous + valid, node.overview().unread, title)
                if valid:
                    self.assertEqual(group == 'unsupported_envelopes', bool(node._store.scalar(
                        'SELECT unsupported FROM message WHERE eid=?', (env.id,))), title)
                if group == 'envelopes':
                    self.assertEqual(H(v['text']).decode(), node._store.scalar(
                        'SELECT text FROM message WHERE eid=?', (env.id,)), title)
                due = node._store.scalar('SELECT raw FROM due WHERE id=?', (env.id,))
                wanted = group == 'envelopes' and H(v['token']) != e.NO_TOKEN
                self.assertEqual(H(v['receipt']) if wanted else None, due, title)
        self.assertEqual(shown, len(node.messages(contact.id, 100)))
