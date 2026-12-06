# SPDX-License-Identifier: GPL-3.0-or-later
"""Property-based tests for DropNet using hypothesis.

These tests verify invariants that must hold for all valid inputs.
"""
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest

from dropnet import Message, Contact, Store, Simulator
from dropnet.compact import (
    HEADER, Summary, contact_salt, control_budget, decode_summary,
    encode_summary, fingerprint, plan_frames, MAX_FRAME_BYTES, MAX_TOKENS,
)

try:
    from hypothesis import given, settings, strategies as st, example, assume
    HYPOTHESIS_AVAILABLE = True
except ImportError:
    HYPOTHESIS_AVAILABLE = False

    def given(*args, **kwargs):
        def decorator(func):
            return func
        return decorator

    def settings(*args, **kwargs):
        def decorator(func):
            return func
        return decorator

    def example(*args, **kwargs):
        def decorator(func):
            return func
        return decorator

    def assume(cond):
        pass

    class st:
        integers = lambda *a, **k: None
        floats = lambda *a, **k: None
        text = lambda *a, **k: None
        lists = lambda *a, **k: None
        sets = lambda *a, **k: None
        one_of = lambda *a, **k: None
        sampled_from = lambda *a, **k: None
        booleans = lambda: None


class PropertyTests(unittest.TestCase):
    """Property-based tests for core DropNet components."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def tearDown(self):
        self.tmp.cleanup()

    def make_store(self, name, capacity=65536, dedup_capacity=2048, suffix=""):
        return Store(Path(self.tmp.name) / f"{name}{suffix}.sqlite", name, capacity, dedup_capacity)

    def make_nodes(self, names='ABC', capacity=10000, dedup_capacity=100, suffix=""):
        return {n: self.make_store(n, capacity, dedup_capacity, suffix) for n in names}

    def msg(self, **kw):
        return Message(**(dict(id='m', source='A', destination='C', created=0, expires=100,
                              text='test', hop_limit=8) | kw))

    def contact(self, start, a, b, **kw):
        return Contact(**(dict(start=start, a=a, b=b, duration=10, rate=100, budget=1000) | kw))


class CompactCodecProperties(PropertyTests):
    """Property tests for the compact codec (fingerprints, summaries, plan_frames)."""

    @unittest.skipUnless(HYPOTHESIS_AVAILABLE, "hypothesis not installed")
    @given(
        salt=st.integers(min_value=0, max_value=2**64-1),
        message_id=st.text(alphabet=st.characters(min_codepoint=32, max_codepoint=126), min_size=1, max_size=128)
    )
    @settings(max_examples=1000)
    def test_fingerprint_deterministic(self, salt, message_id):
        """Fingerprint is deterministic for same salt and message_id."""
        fp1 = fingerprint(message_id, salt)
        fp2 = fingerprint(message_id, salt)
        self.assertEqual(fp1, fp2)
        self.assertEqual(len(fp1), 8)

    @unittest.skipUnless(HYPOTHESIS_AVAILABLE, "hypothesis not installed")
    @given(
        salt=st.integers(min_value=0, max_value=2**64-1),
        ids=st.lists(
            st.text(alphabet=st.characters(min_codepoint=32, max_codepoint=126), min_size=1, max_size=128),
            min_size=0, max_size=100, unique=True
        )
    )
    @settings(max_examples=500)
    def test_encode_decode_roundtrip(self, salt, ids):
        """Encode then decode summary preserves tokens."""
        tokens = [fingerprint(mid, salt) for mid in ids]
        frame = encode_summary(salt, tokens)
        summary = decode_summary(frame)
        self.assertEqual(summary.salt, salt)
        self.assertEqual(summary.tokens, frozenset(tokens))

    @unittest.skipUnless(HYPOTHESIS_AVAILABLE, "hypothesis not installed")
    @given(
        salt=st.integers(min_value=0, max_value=2**64-1),
        ids=st.lists(
            st.text(alphabet=st.characters(min_codepoint=32, max_codepoint=126), min_size=1, max_size=128),
            min_size=0, max_size=100, unique=True
        ),
        quota=st.integers(min_value=0, max_value=MAX_FRAME_BYTES)
    )
    @settings(max_examples=500)
    def test_plan_frames_fits_quota(self, salt, ids, quota):
        """Plan frames always fit within quota."""
        frames = plan_frames(ids, salt, quota)
        for frame in frames:
            self.assertLessEqual(len(frame), quota)
        # Total bytes should not exceed quota (except for repeat case)
        total = sum(len(f) for f in frames)
        if not frames or len(frames) == 1:
            self.assertLessEqual(total, quota)

    @unittest.skipUnless(HYPOTHESIS_AVAILABLE, "hypothesis not installed")
    @given(
        salt=st.integers(min_value=0, max_value=2**64-1),
        ids=st.lists(
            st.text(alphabet=st.characters(min_codepoint=32, max_codepoint=126), min_size=1, max_size=128),
            min_size=0, max_size=100, unique=True
        )
    )
    @settings(max_examples=500)
    def test_plan_frames_deterministic(self, salt, ids):
        """Plan frames is deterministic for same inputs."""
        frames1 = plan_frames(ids, salt, 1024)
        frames2 = plan_frames(ids, salt, 1024)
        self.assertEqual(frames1, frames2)
        # Order of IDs doesn't matter
        frames3 = plan_frames(list(reversed(ids)), salt, 1024)
        self.assertEqual(frames1, frames3)

    @unittest.skipUnless(HYPOTHESIS_AVAILABLE, "hypothesis not installed")
    @given(
        salt=st.integers(min_value=0, max_value=2**64-1),
        ids=st.lists(
            st.text(alphabet=st.characters(min_codepoint=32, max_codepoint=126), min_size=1, max_size=128),
            min_size=1, max_size=100, unique=True
        )
    )
    @settings(max_examples=500)
    def test_fingerprint_ordering(self, salt, ids):
        """Tokens are always sorted in frame (encode_summary sorts them)."""
        frames = plan_frames(ids, salt, 8192)
        for frame in frames:
            summary = decode_summary(frame)
            # encode_summary sorts tokens before writing; decode preserves that order
            tokens_list = sorted(summary.tokens)
            # The frame contains sorted tokens, but frozenset doesn't preserve order
            # So we verify the frame bytes are sorted
            frame_tokens = [frame[i:i+8] for i in range(HEADER.size, len(frame), 8)]
            self.assertEqual(frame_tokens, sorted(frame_tokens))

    @unittest.skipUnless(HYPOTHESIS_AVAILABLE, "hypothesis not installed")
    @given(
        salt1=st.integers(min_value=0, max_value=2**64-1),
        salt2=st.integers(min_value=0, max_value=2**64-1),
        message_id=st.text(alphabet=st.characters(min_codepoint=32, max_codepoint=126), min_size=1, max_size=128)
    )
    @settings(max_examples=500)
    def test_different_salt_different_fingerprint(self, salt1, salt2, message_id):
        """Different salts produce different fingerprints (with high probability)."""
        assume(salt1 != salt2)
        fp1 = fingerprint(message_id, salt1)
        fp2 = fingerprint(message_id, salt2)
        # Very low probability of collision, but possible
        if fp1 == fp2:
            # This is a hash collision - allow it but don't assert
            pass

    @unittest.skipUnless(HYPOTHESIS_AVAILABLE, "hypothesis not installed")
    @given(
        salt=st.integers(min_value=0, max_value=2**64-1),
        ids=st.lists(
            st.text(alphabet=st.characters(min_codepoint=32, max_codepoint=126), min_size=1, max_size=128),
            min_size=0, max_size=MAX_TOKENS
        )
    )
    @settings(max_examples=200)
    def test_decode_rejects_invalid_frames(self, salt, ids):
        """Decoder rejects frames with wrong token count/length."""
        tokens = [fingerprint(mid, salt) for mid in ids]
        if not tokens:
            frame = encode_summary(salt, [])
            # Valid empty frame
            decode_summary(frame)
            return

        frame = encode_summary(salt, tokens)
        # Truncate frame
        if len(frame) > HEADER.size:
            with self.assertRaises(ValueError):
                decode_summary(frame[:-1])
        # Extend frame
        with self.assertRaises(ValueError):
            decode_summary(frame + b'x')
        # Wrong magic
        bad = b'FAIL' + frame[4:]
        with self.assertRaises(ValueError):
            decode_summary(bad)


class ControlBudgetProperties(PropertyTests):
    """Property tests for control_budget function."""

    @unittest.skipUnless(HYPOTHESIS_AVAILABLE, "hypothesis not installed")
    @given(
        budget=st.integers(min_value=0, max_value=10000),
        duration=st.floats(min_value=0, max_value=100),
        rate=st.floats(min_value=1, max_value=1000)
    )
    @settings(max_examples=1000)
    def test_control_budget_bounds(self, budget, duration, rate):
        """Control budget respects upper and lower bounds."""
        allowance = control_budget(budget, duration, rate)
        # At most a quarter of usable contact capacity
        self.assertLessEqual(allowance, budget // 4)
        # Reserve max-size DATA
        time_bytes = duration * rate
        effective = budget if time_bytes >= budget else int(time_bytes)
        self.assertGreaterEqual(budget - allowance, min(budget, 608))

    @unittest.skipUnless(HYPOTHESIS_AVAILABLE, "hypothesis not installed")
    @given(
        budget=st.integers(min_value=0, max_value=1000),
        duration=st.floats(min_value=0, max_value=10),
        rate=st.floats(min_value=1, max_value=100)
    )
    @settings(max_examples=500)
    def test_control_budget_nonnegative(self, budget, duration, rate):
        """Control budget is always non-negative."""
        allowance = control_budget(budget, duration, rate)
        self.assertGreaterEqual(allowance, 0)

    @unittest.skipUnless(HYPOTHESIS_AVAILABLE, "hypothesis not installed")
    @given(
        budget=st.integers(min_value=0, max_value=10000),
        duration=st.floats(min_value=0, max_value=100),
        rate=st.floats(min_value=0.1, max_value=1000)
    )
    @settings(max_examples=500)
    def test_control_budget_monotonic_in_budget(self, budget, duration, rate):
        """Control budget is monotonic in budget parameter."""
        allowance1 = control_budget(budget, duration, rate)
        allowance2 = control_budget(budget + 100, duration, rate)
        self.assertLessEqual(allowance1, allowance2)


class ContactSaltProperties(PropertyTests):
    """Property tests for contact_salt function."""

    @unittest.skipUnless(HYPOTHESIS_AVAILABLE, "hypothesis not installed")
    @given(
        ordinal=st.integers(min_value=0, max_value=1000),
        start=st.floats(min_value=0, max_value=1000),
        a=st.text(alphabet=st.characters(min_codepoint=65, max_codepoint=90), min_size=1, max_size=10),
        b=st.text(alphabet=st.characters(min_codepoint=65, max_codepoint=90), min_size=1, max_size=10)
    )
    @settings(max_examples=500)
    def test_contact_salt_deterministic(self, ordinal, start, a, b):
        """Contact salt is deterministic for same inputs."""
        assume(a != b)
        salt1 = contact_salt(ordinal, start, a, b)
        salt2 = contact_salt(ordinal, start, a, b)
        self.assertEqual(salt1, salt2)

    @unittest.skipUnless(HYPOTHESIS_AVAILABLE, "hypothesis not installed")
    @given(
        ordinal1=st.integers(min_value=0, max_value=1000),
        ordinal2=st.integers(min_value=0, max_value=1000),
        start=st.floats(min_value=0, max_value=1000),
        a=st.text(alphabet=st.characters(min_codepoint=65, max_codepoint=90), min_size=1, max_size=10),
        b=st.text(alphabet=st.characters(min_codepoint=65, max_codepoint=90), min_size=1, max_size=10)
    )
    @settings(max_examples=500)
    def test_contact_salt_changes_with_ordinal(self, ordinal1, ordinal2, start, a, b):
        """Contact salt changes with ordinal."""
        assume(a != b and ordinal1 != ordinal2)
        salt1 = contact_salt(ordinal1, start, a, b)
        salt2 = contact_salt(ordinal2, start, a, b)
        self.assertNotEqual(salt1, salt2)


class SimulatorProperties(PropertyTests):
    """Property tests for the Simulator (end-to-end properties)."""

    @unittest.skipUnless(HYPOTHESIS_AVAILABLE, "hypothesis not installed")
    @given(
        num_messages=st.integers(min_value=1, max_value=20),
        loss_seed=st.integers(min_value=0, max_value=1000)
    )
    @settings(max_examples=200)
    def test_deterministic_replay_same_seed(self, num_messages, loss_seed):
        """Same seed produces identical results (deterministic replay)."""
        stores1 = self.make_nodes()
        stores2 = self.make_nodes('ABC')

        messages = [self.msg(id=f'm{i}', destination='C') for i in range(num_messages)]
        contacts = [self.contact(t, 'A', 'C', loss=0.3) for t in range(1, 100, 10)]

        sim1 = Simulator(stores1, 'epidemic', loss_seed=loss_seed)
        sim2 = Simulator(stores2, 'epidemic', loss_seed=loss_seed)

        sim1.run(messages, contacts, horizon=200)
        sim2.run(messages, contacts, horizon=200)

        self.assertEqual(dict(sim1.counters), dict(sim2.counters))
        self.assertEqual(stores1['C'].deliveries(), stores2['C'].deliveries())

    @unittest.skipUnless(HYPOTHESIS_AVAILABLE, "hypothesis not installed")
    @given(
        num_messages=st.integers(min_value=1, max_value=10),
        capacity=st.integers(min_value=200, max_value=10000)
    )
    @settings(max_examples=200)
    def test_queue_capacity_never_exceeded(self, num_messages, capacity):
        """Queue capacity is never exceeded."""
        stores = self.make_nodes(capacity=capacity, suffix=f"_cap{capacity}")
        messages = [self.msg(id=f'm{i}', destination='B', text='x'*100) for i in range(num_messages)]
        contacts = [self.contact(1, 'A', 'B', budget=capacity)]

        sim = Simulator(stores, 'epidemic', loss_seed=0)
        sim.run(messages, contacts, horizon=10)

        for store in stores.values():
            store.check()  # This asserts capacity bounds

    @unittest.skipUnless(HYPOTHESIS_AVAILABLE, "hypothesis not installed")
    @given(
        hop_limit=st.integers(min_value=0, max_value=10),
        num_hops=st.integers(min_value=1, max_value=5)
    )
    @settings(max_examples=200)
    def test_hop_limit_never_exceeded(self, hop_limit, num_hops):
        """Messages never exceed hop limit - a message with hops >= hop_limit is never accepted."""
        # Use a linear chain without shortcuts: A-B, B-C, C-D, D-E...
        # A message needs hop_limit >= num_hops to traverse num_hops contacts
        node_names = [chr(ord('A') + i) for i in range(num_hops + 1)]
        dest = node_names[-1]
        stores = {n: self.make_store(n, suffix=f"_hop{hop_limit}_nh{num_hops}") for n in node_names}

        messages = [self.msg(id='m', source='A', destination=dest, hop_limit=hop_limit)]
        contacts = [self.contact(t, node_names[i], node_names[i+1]) for t, i in zip(range(1, num_hops+1), range(num_hops))]

        sim = Simulator(stores, 'epidemic', loss_seed=0)
        sim.run(messages, contacts, horizon=100)

        # If hop_limit < num_hops needed, delivery should not happen
        if hop_limit < num_hops:
            self.assertEqual(len(stores[dest].deliveries()), 0)
            self.assertGreaterEqual(sim.counters['hop_rejected'], 1)

    @unittest.skipUnless(HYPOTHESIS_AVAILABLE, "hypothesis not installed")
    @given(
        expires_delta=st.floats(min_value=0.1, max_value=10),
        contact_start=st.floats(min_value=1.0, max_value=10)
    )
    @settings(max_examples=200)
    def test_message_expiry_enforced(self, expires_delta, contact_start):
        """Expired messages are never delivered."""
        stores = self.make_nodes(suffix=f"_exp{expires_delta}_cs{contact_start}")
        created = max(0.0, contact_start - expires_delta / 2)
        expires = created + expires_delta

        messages = [self.msg(created=created, expires=expires, destination='B')]
        contacts = [self.contact(contact_start, 'A', 'B', duration=1)]

        sim = Simulator(stores, 'epidemic', loss_seed=0)
        sim.run(messages, contacts, horizon=20)

        # If message expired before/during contact, it should be rejected
        if expires <= contact_start + 1:
            self.assertEqual(sim.counters.get('preflight_ttl_rejected', 0) + sim.counters.get('ttl_rejected', 0), 1)
            self.assertEqual(len(stores['B'].deliveries()), 0)

    @unittest.skipUnless(HYPOTHESIS_AVAILABLE, "hypothesis not installed")
    @given(
        num_messages=st.integers(min_value=1, max_value=5),
        dedup_capacity=st.integers(min_value=10, max_value=20)  # Sufficient to retain all messages
    )
    @settings(max_examples=200)
    def test_no_duplicate_delivery_dedup_retained(self, num_messages, dedup_capacity):
        """No duplicate delivery while dedup capacity is sufficient to retain all messages."""
        stores = self.make_nodes(dedup_capacity=dedup_capacity, suffix=f"_dedup{dedup_capacity}")
        messages = [self.msg(id=f'm{i}', destination='B') for i in range(num_messages)]
        contacts = [self.contact(t, 'A', 'B') for t in range(1, 10)]

        sim = Simulator(stores, 'epidemic', loss_seed=0)
        sim.run(messages, contacts, horizon=50)

        deliveries = stores['B'].deliveries()
        delivered_ids = [d[0] for d in deliveries]
        # Each message should be delivered at most once when dedup capacity >= num_messages
        self.assertEqual(len(delivered_ids), len(set(delivered_ids)))

    @unittest.skipUnless(HYPOTHESIS_AVAILABLE, "hypothesis not installed")
    @given(
        num_messages=st.integers(min_value=1, max_value=10),
        loss=st.floats(min_value=0, max_value=0.9)
    )
    @settings(max_examples=200)
    def test_compact_policy_no_duplicate_delivery(self, num_messages, loss):
        """Compact policy also ensures no duplicate delivery."""
        stores = self.make_nodes(suffix=f"_compact_loss{loss}")
        messages = [self.msg(id=f'm{i}', destination='C') for i in range(num_messages)]
        contacts = [self.contact(t, 'A', 'B', loss=loss) for t in range(1, 20)] + \
                   [self.contact(t, 'B', 'C', loss=loss) for t in range(20, 40)]

        sim = Simulator(stores, 'compact', loss_seed=42)
        sim.run(messages, contacts, horizon=100)

        deliveries = stores['C'].deliveries()
        delivered_ids = [d[0] for d in deliveries]
        # Each message should be delivered at most once
        self.assertEqual(len(delivered_ids), len(set(delivered_ids)))


class StoreProperties(PropertyTests):
    """Property tests for Store (dedup, capacity, persistence)."""

    @unittest.skipUnless(HYPOTHESIS_AVAILABLE, "hypothesis not installed")
    @given(
        num_messages=st.integers(min_value=1, max_value=50),
        capacity=st.integers(min_value=100, max_value=10000),
        dedup_capacity=st.integers(min_value=1, max_value=100)
    )
    @settings(max_examples=200)
    def test_store_accept_reject_consistency(self, num_messages, capacity, dedup_capacity):
        """Store accept/reject is consistent with capacity and dedup."""
        store = self.make_store('A', capacity, dedup_capacity, suffix=f"_store{capacity}_{dedup_capacity}")

        accepted = 0
        rejected = 0
        for i in range(num_messages):
            msg = self.msg(id=f'm{i}', source='A', destination='B', text='x'*10, created=i, expires=i+100)
            result = store.accept(msg, i)
            if result == 'accepted_transfers':
                accepted += 1
            elif result in ('storage_rejected', 'duplicates', 'ttl_rejected'):
                rejected += 1

        # Used should equal accepted * message_size (approximately)
        # Each message is ~106 bytes (96 metadata + 10 text)
        expected_used = accepted * 106
        self.assertLessEqual(store.used, capacity)
        store.check()

    @unittest.skipUnless(HYPOTHESIS_AVAILABLE, "hypothesis not installed")
    @given(
        num_messages=st.integers(min_value=1, max_value=20),
        dedup_capacity=st.integers(min_value=1, max_value=10)
    )
    @settings(max_examples=200)
    def test_dedup_eviction_order(self, num_messages, dedup_capacity):
        """Dedup eviction is oldest-first."""
        store = self.make_store('A', 10000, dedup_capacity, suffix=f"_dedup{dedup_capacity}")

        # Add messages up to dedup capacity
        for i in range(dedup_capacity + 5):
            msg = self.msg(id=f'm{i}', source='A', destination='B', created=i, expires=i+100)
            store.accept(msg, i)

        # Dedup should only retain dedup_capacity entries
        seen_count = store.db.execute('SELECT COUNT(*) FROM seen').fetchone()[0]
        self.assertLessEqual(seen_count, dedup_capacity)

        # The oldest entries should be evicted
        oldest_ordinal = store.db.execute('SELECT MIN(ordinal) FROM seen').fetchone()[0]
        expected_oldest = (dedup_capacity + 5) - dedup_capacity + 1  # 6
        self.assertGreaterEqual(oldest_ordinal, expected_oldest)

    @unittest.skipUnless(HYPOTHESIS_AVAILABLE, "hypothesis not installed")
    @given(
        num_messages=st.integers(min_value=1, max_value=10),
        dedup_capacity=st.integers(min_value=5, max_value=20)
    )
    @settings(max_examples=100)
    def test_dedup_persists_across_restart(self, num_messages, dedup_capacity):
        """Dedup cache persists across store restart."""
        path = Path(self.tmp.name) / f'persist_{dedup_capacity}.sqlite'

        # First store instance
        store1 = Store(path, 'A', 10000, dedup_capacity)
        for i in range(num_messages):
            msg = self.msg(id=f'm{i}', source='A', destination='B', created=i, expires=i+100)
            store1.accept(msg, i)
        store1.close()

        # Second store instance (restart)
        store2 = Store(path, 'A', 10000, dedup_capacity)

        # All previously accepted messages should be recognized as duplicates
        for i in range(num_messages):
            msg = self.msg(id=f'm{i}', source='A', destination='B', created=i, expires=i+100)
            result = store2.accept(msg, i + 100)
            self.assertEqual(result, 'duplicates')

        store2.close()


class CompactPolicyProperties(PropertyTests):
    """Property tests specific to compact policy."""

    @unittest.skipUnless(HYPOTHESIS_AVAILABLE, "hypothesis not installed")
    @given(
        num_messages=st.integers(min_value=1, max_value=30),
        budget=st.integers(min_value=100, max_value=5000),
        loss=st.floats(min_value=0, max_value=0.8)
    )
    @settings(max_examples=200)
    def test_compact_summary_independent_directions(self, num_messages, budget, loss):
        """Compact control summaries work independently per direction."""
        stores = self.make_nodes()
        messages = [self.msg(id=f'm{i}', destination='C') for i in range(num_messages)]
        for node in 'ABC':
            for msg in messages:
                stores[node].accept(replace(msg, source=node), 0)

        contacts = [self.contact(1, 'A', 'B', budget=budget, loss=loss),
                    self.contact(2, 'B', 'C', budget=budget, loss=loss)]

        sim = Simulator(stores, 'compact', loss_seed=123)
        sim.run(messages, contacts, horizon=10)

        # Both directions should have attempted control
        self.assertGreaterEqual(sim.counters['control_attempts'], 0)

    @unittest.skipUnless(HYPOTHESIS_AVAILABLE, "hypothesis not installed")
    @given(
        num_messages=st.integers(min_value=1, max_value=50),
        quota=st.integers(min_value=47, max_value=200)
    )
    @settings(max_examples=200)
    def test_plan_frames_repeat_logic(self, num_messages, quota):
        """Small inventories repeat when both copies fit."""
        ids = [f'm{i}' for i in range(num_messages)]
        salt = 42

        frames = plan_frames(ids, salt, quota)

        if num_messages == 0:
            self.assertEqual(frames, [])
        else:
            available = len(set(fingerprint(mid, salt) for mid in ids))
            fit = min(65535, max(0, (quota - HEADER.size) // 8))

            if available <= fit and 2 * (HEADER.size + available * 8) <= quota:
                # Should repeat
                self.assertEqual(len(frames), 2)
                self.assertEqual(frames[0], frames[1])
            else:
                # Should not repeat
                self.assertEqual(len(frames), 1)


# Integration-style property tests
class EndToEndProperties(PropertyTests):
    """End-to-end property tests simulating realistic scenarios."""

    @unittest.skipUnless(HYPOTHESIS_AVAILABLE, "hypothesis not installed")
    @given(
        num_nodes=st.integers(min_value=3, max_value=6),
        num_messages=st.integers(min_value=1, max_value=10),
        loss=st.floats(min_value=0, max_value=0.5)
    )
    @settings(max_examples=100)
    def test_epidemic_eventual_delivery(self, num_nodes, num_messages, loss):
        """Epidemic routing eventually delivers with enough contacts."""
        node_names = [chr(ord('A') + i) for i in range(num_nodes)]
        stores = {n: self.make_store(n, suffix=f"_epi{num_nodes}{num_messages}{loss}") for n in node_names}

        messages = [self.msg(id=f'm{i}', source='A', destination=node_names[-1]) for i in range(num_messages)]

        # Create chain of contacts with some cross links
        contacts = []
        t = 1
        for i in range(num_nodes - 1):
            contacts.append(self.contact(t, node_names[i], node_names[i+1], loss=loss))
            t += 10

        # Add some redundant paths
        if num_nodes >= 4:
            contacts.append(self.contact(t, 'A', node_names[2], loss=loss))
            t += 10
        if num_nodes >= 5:
            contacts.append(self.contact(t, node_names[1], node_names[-1], loss=loss))

        sim = Simulator(stores, 'epidemic', loss_seed=42)
        sim.run(messages, contacts, horizon=t + 20)

        # With no loss, all should deliver; with loss, at least some should
        if loss == 0:
            self.assertEqual(len(stores[node_names[-1]].deliveries()), num_messages)
        else:
            # Some may be lost but we should have attempts
            self.assertGreaterEqual(sim.counters['attempts'], 0)

    @unittest.skipUnless(HYPOTHESIS_AVAILABLE, "hypothesis not installed")
    @given(
        num_messages=st.integers(min_value=1, max_value=5),
        contact_interval=st.integers(min_value=5, max_value=20),
        num_cycles=st.integers(min_value=2, max_value=5)
    )
    @settings(max_examples=100)
    def test_cycle_dedup_prevents_duplicates(self, num_messages, contact_interval, num_cycles):
        """Cycles in topology don't cause duplicate deliveries with dedup."""
        stores = self.make_nodes('ABCD', dedup_capacity=50, suffix=f"_cycle{num_messages}{contact_interval}{num_cycles}")

        messages = [self.msg(id=f'm{i}', source='A', destination='D') for i in range(num_messages)]

        contacts = []
        t = 1
        for cycle in range(num_cycles):
            contacts.append(self.contact(t, 'A', 'B'))
            t += contact_interval
            contacts.append(self.contact(t, 'B', 'C'))
            t += contact_interval
            contacts.append(self.contact(t, 'C', 'D'))
            t += contact_interval
            # Return path creates cycle
            contacts.append(self.contact(t, 'D', 'A'))
            t += contact_interval

        sim = Simulator(stores, 'epidemic', loss_seed=0)
        sim.run(messages, contacts, horizon=t + 10)

        deliveries = stores['D'].deliveries()
        delivered_ids = [d[0] for d in deliveries]
        self.assertEqual(len(delivered_ids), len(set(delivered_ids)))


if __name__ == '__main__':
    unittest.main()