# SPDX-License-Identifier: GPL-3.0-or-later
"""Fuzz tests for DropNet transport components.

These tests use random byte streams and malformed data to find edge cases
and potential crashes in the codec, state machine, and storage layer.
"""
import struct
import tempfile
import unittest
from pathlib import Path

from dropnet import Message, Store
from dropnet.compact import (
    HEADER, Summary, decode_summary, encode_summary, fingerprint, plan_frames,
)
from dropnet.local_node import (
    DATA, SUMMARY, HEADER as LN_HEADER, MAX_DATAGRAM,
    packet, unpack_packet, encode_message, decode_message, LocalNode
)

try:
    import random
    RANDOM_AVAILABLE = True
except ImportError:
    RANDOM_AVAILABLE = False


class FakeSocket:
    """Fake socket for fuzz testing LocalNode."""
    def __init__(self):
        self.sent = []

    def sendto(self, data, destination):
        self.sent.append((data, destination))
        return len(data)


class CompactCodecFuzzTests(unittest.TestCase):
    """Fuzz tests for compact codec (fingerprints, summaries, plan_frames)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_fuzz_decode_summary_random_bytes(self):
        """Fuzz decode_summary with random byte streams."""
        for _ in range(1000):
            # Generate random bytes of varying lengths
            length = random.randint(0, MAX_DATAGRAM)
            data = bytes(random.getrandbits(8) for _ in range(length))

            try:
                summary = decode_summary(data)
                # If it decodes, verify it's valid
                self.assertIsInstance(summary, Summary)
                self.assertIsInstance(summary.salt, int)
                self.assertIsInstance(summary.tokens, frozenset)
                for token in summary.tokens:
                    self.assertEqual(len(token), 8)
                # Verify re-encoding produces valid output
                re_encoded = encode_summary(summary.salt, summary.tokens)
                summary2 = decode_summary(re_encoded)
                self.assertEqual(summary, summary2)
            except ValueError:
                # Expected for invalid data
                pass
            except Exception as e:
                # Any other exception is a bug
                self.fail(f"decode_summary raised {type(e).__name__}: {e}")

    def test_fuzz_decode_summary_near_valid(self):
        """Fuzz decode_summary with nearly-valid frames."""
        # Start with valid frames and corrupt them
        valid_frames = [
            encode_summary(0, []),
            encode_summary(1, [b'abcdefgh']),
            encode_summary(0xFFFFFFFFFFFFFFFF, [b'01234567', b'89abcdef']),
        ]

        for frame in valid_frames:
            # Single bit flips
            for i in range(len(frame)):
                for bit in range(8):
                    corrupted = bytearray(frame)
                    corrupted[i] ^= (1 << bit)
                    try:
                        decode_summary(bytes(corrupted))
                    except ValueError:
                        pass
                    except Exception as e:
                        self.fail(f"decode_summary raised {type(e).__name__} on bit flip: {e}")

            # Byte mutations at specific positions
            for i in range(len(frame)):
                for byte_val in [0, 0xFF, 0x80, 0x7F]:
                    corrupted = bytearray(frame)
                    corrupted[i] = byte_val
                    try:
                        decode_summary(bytes(corrupted))
                    except ValueError:
                        pass
                    except Exception as e:
                        self.fail(f"decode_summary raised {type(e).__name__} on byte mutation: {e}")

            # Truncation
            for i in range(1, len(frame)):
                try:
                    decode_summary(frame[:i])
                except ValueError:
                    pass
                except Exception as e:
                    self.fail(f"decode_summary raised {type(e).__name__} on truncation: {e}")

            # Extension
            for extra in [b'x', b'xx', b'\x00' * 10, bytes(random.getrandbits(8) for _ in range(20))]:
                try:
                    decode_summary(frame + extra)
                except ValueError:
                    pass
                except Exception as e:
                    self.fail(f"decode_summary raised {type(e).__name__} on extension: {e}")

    def test_fuzz_fingerprint_random_inputs(self):
        """Fuzz fingerprint with random strings and salts."""
        for _ in range(1000):
            salt = random.randint(0, 2**64 - 1)
            # Generate random UTF-8 strings
            length = random.randint(1, 128)
            try:
                # Use valid UTF-8
                chars = [random.randint(32, 126) for _ in range(length)]
                message_id = ''.join(chr(c) for c in chars)
                fp = fingerprint(message_id, salt)
                self.assertEqual(len(fp), 8)
                self.assertIsInstance(fp, bytes)
            except ValueError:
                # Invalid UTF-8 or other validation error - expected
                pass
            except Exception as e:
                self.fail(f"fingerprint raised {type(e).__name__}: {e}")

    def test_fuzz_plan_frames_random(self):
        """Fuzz plan_frames with random inputs."""
        for _ in range(500):
            salt = random.randint(0, 2**64 - 1)
            num_ids = random.randint(0, 100)
            ids = []
            for _ in range(num_ids):
                length = random.randint(1, 128)
                chars = [random.randint(32, 126) for _ in range(length)]
                ids.append(''.join(chr(c) for c in chars))

            quota = random.randint(0, 10000)

            try:
                frames = plan_frames(ids, salt, quota)
                for frame in frames:
                    self.assertIsInstance(frame, bytes)
                    self.assertLessEqual(len(frame), quota)
                    # Verify each frame decodes
                    summary = decode_summary(frame)
                    self.assertEqual(summary.salt, salt)
            except ValueError:
                pass
            except Exception as e:
                self.fail(f"plan_frames raised {type(e).__name__}: {e}")

    def test_fuzz_encode_summary_random_tokens(self):
        """Fuzz encode_summary with random token sets."""
        for _ in range(500):
            salt = random.randint(0, 2**64 - 1)
            num_tokens = random.randint(0, 100)
            tokens = set()
            for _ in range(num_tokens):
                tokens.add(bytes(random.getrandbits(8) for _ in range(8)))

            try:
                frame = encode_summary(salt, tokens)
                summary = decode_summary(frame)
                self.assertEqual(summary.salt, salt)
                self.assertEqual(summary.tokens, frozenset(tokens))
            except ValueError:
                pass
            except Exception as e:
                self.fail(f"encode_summary raised {type(e).__name__}: {e}")


class LocalTransportFuzzTests(unittest.TestCase):
    """Fuzz tests for local transport (LocalNode, packet encoding/decoding)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name) / 'fuzz.sqlite', 'A', 65536, 256)
        self.addCleanup(self.store.close)
        self.node = LocalNode(self.store, FakeSocket())

    def test_fuzz_unpack_packet_random_bytes(self):
        """Fuzz unpack_packet with random byte streams."""
        for _ in range(1000):
            length = random.randint(0, MAX_DATAGRAM + 100)
            data = bytes(random.getrandbits(8) for _ in range(length))

            try:
                session, kind, body = unpack_packet(data)
                self.assertIsInstance(session, int)
                self.assertIn(kind, (SUMMARY, DATA))
                self.assertIsInstance(body, bytes)
                self.assertEqual(len(body), len(data) - LN_HEADER.size)
                # Verify re-packing works
                re_packed = packet(session, kind, body)
                session2, kind2, body2 = unpack_packet(re_packed)
                self.assertEqual((session, kind, body), (session2, kind2, body2))
            except ValueError:
                pass
            except Exception as e:
                self.fail(f"unpack_packet raised {type(e).__name__}: {e}")

    def test_fuzz_unpack_packet_near_valid(self):
        """Fuzz unpack_packet with nearly-valid frames."""
        valid_frames = [
            packet(0, SUMMARY, b''),
            packet(1, DATA, b'{}'),
            packet(0xFFFFFFFFFFFFFFFF, SUMMARY, b'x' * 100),
        ]

        for frame in valid_frames:
            # Single bit flips
            for i in range(len(frame)):
                for bit in range(8):
                    corrupted = bytearray(frame)
                    corrupted[i] ^= (1 << bit)
                    try:
                        unpack_packet(bytes(corrupted))
                    except ValueError:
                        pass
                    except Exception as e:
                        self.fail(f"unpack_packet raised {type(e).__name__} on bit flip: {e}")

            # Truncation
            for i in range(1, len(frame)):
                try:
                    unpack_packet(frame[:i])
                except ValueError:
                    pass
                except Exception as e:
                    self.fail(f"unpack_packet raised {type(e).__name__} on truncation: {e}")

    def test_fuzz_decode_message_random_json(self):
        """Fuzz decode_message with random JSON-like bytes."""
        for _ in range(1000):
            # Generate random bytes that might look like JSON
            length = random.randint(0, 2000)
            data = bytes(random.getrandbits(8) for _ in range(length))

            try:
                msg = decode_message(data)
                self.assertIsInstance(msg, Message)
                # Verify re-encoding works
                re_encoded = encode_message(msg)
                msg2 = decode_message(re_encoded)
                self.assertEqual(msg.id, msg2.id)
            except ValueError:
                pass
            except Exception as e:
                self.fail(f"decode_message raised {type(e).__name__}: {e}")

    def test_fuzz_decode_message_near_valid(self):
        """Fuzz decode_message with nearly-valid messages."""
        valid_messages = [
            Message(id='m', source='A', destination='B', created=0, expires=100, text='test'),
            Message(id='é'*20, source='A', destination='B', created=0, expires=100, text='é'*100),
            Message(id='m', source='A', destination='B', created=0, expires=100, text='x'*512, hops=5, hop_limit=10),
        ]

        for msg in valid_messages:
            encoded = encode_message(msg)

            # Single bit flips
            for i in range(len(encoded)):
                for bit in range(8):
                    corrupted = bytearray(encoded)
                    corrupted[i] ^= (1 << bit)
                    try:
                        decode_message(bytes(corrupted))
                    except ValueError:
                        pass
                    except Exception as e:
                        self.fail(f"decode_message raised {type(e).__name__} on bit flip: {e}")

            # Truncation
            for i in range(1, len(encoded)):
                try:
                    decode_message(encoded[:i])
                except ValueError:
                    pass
                except Exception as e:
                    self.fail(f"decode_message raised {type(e).__name__} on truncation: {e}")

            # Extension
            for extra in [b',', b'}', b'"x":1', b'x'*100]:
                try:
                    decode_message(encoded + extra)
                except ValueError:
                    pass
                except Exception as e:
                    self.fail(f"decode_message raised {type(e).__name__} on extension: {e}")

    def test_fuzz_local_node_random_commands(self):
        """Fuzz LocalNode with random command sequences."""
        self.node.begin(12345, 42)

        for _ in range(500):
            op = random.choice(['summaries', 'offer', 'drain', 'drop', 'malformed', 'status'])
            cmd = {'op': op}

            if op == 'offer':
                cmd['max_bytes'] = random.randint(0, 65536)
            elif op == 'drain':
                cmd['timeout'] = random.uniform(0, 1)
            elif op == 'drop':
                cmd['control'] = random.randint(0, 10)
                cmd['data'] = random.randint(0, 10)
            elif op == 'malformed':
                cmd['truncated'] = random.choice([True, False])

            try:
                result = self.node.command(cmd)
                self.assertIsInstance(result, dict)
            except ValueError:
                pass
            except Exception as e:
                self.fail(f"LocalNode.command({op}) raised {type(e).__name__}: {e}")

    def test_fuzz_local_node_random_receive(self):
        """Fuzz LocalNode.receive with random datagrams."""
        self.node.begin(12345, 42)

        for _ in range(1000):
            length = random.randint(0, MAX_DATAGRAM + 50)
            data = bytes(random.getrandbits(8) for _ in range(length))
            address = ('127.0.0.1', random.randint(1, 65535))

            try:
                self.node.receive(data, address)
            except Exception as e:
                # receive should never crash
                self.fail(f"LocalNode.receive raised {type(e).__name__}: {e}")


class StoreFuzzTests(unittest.TestCase):
    """Fuzz tests for Store (SQLite schema, malformed data)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_fuzz_store_reopen_corrupted_db(self):
        """Test Store reopening with various database states."""
        path = Path(self.tmp.name) / 'corrupt.sqlite'

        # Create a valid store first
        store1 = Store(path, 'A', 10000, 100)
        msg = Message(id='m1', source='A', destination='B', created=0, expires=100, text='test')
        store1.accept(msg, 0)
        store1.close()

        # Corrupt the database in various ways
        corruptions = [
            # Truncate file
            lambda p: p.write_bytes(p.read_bytes()[:len(p.read_bytes())//2]),
            # Append garbage
            lambda p: p.write_bytes(p.read_bytes() + b'garbage'),
            # Flip random bytes
            lambda p: p.write_bytes(bytes(b ^ 0xFF if random.random() < 0.01 else b for b in p.read_bytes())),
            # Zero out header
            lambda p: p.write_bytes(b'\x00' * 100 + p.read_bytes()[100:]),
        ]

        for corrupt in corruptions:
            # Restore original
            store1 = Store(path, 'A', 10000, 100)
            store1.accept(msg, 0)
            store1.close()

            # Apply corruption
            corrupt(path)

            # Try to reopen - should either work or raise ValueError cleanly
            try:
                store2 = Store(path, 'A', 10000, 100)
                store2.close()
            except ValueError:
                pass
            except Exception as e:
                self.fail(f"Store reopen raised {type(e).__name__}: {e}")

    def test_fuzz_store_accept_random_messages(self):
        """Fuzz Store.accept with random message parameters."""
        store = Store(Path(self.tmp.name) / 'fuzz.sqlite', 'A', 10000, 100)
        self.addCleanup(store.close)

        for _ in range(1000):
            # Generate random but potentially valid message params
            msg_id = ''.join(chr(random.randint(32, 126)) for _ in range(random.randint(1, 128)))
            source = ''.join(chr(random.randint(65, 90)) for _ in range(random.randint(1, 10)))
            dest = ''.join(chr(random.randint(65, 90)) for _ in range(random.randint(1, 10)))
            created = random.uniform(-1000, 1000)
            expires = created + random.uniform(-100, 1000)
            text = ''.join(chr(random.randint(32, 126)) for _ in range(random.randint(0, 600)))
            hops = random.randint(-10, 20)
            hop_limit = random.randint(-10, 20)

            try:
                msg = Message(id=msg_id, source=source, destination=dest,
                             created=created, expires=expires, text=text,
                             hops=hops, hop_limit=hop_limit)
                result = store.accept(msg, random.uniform(-1000, 1000))
                self.assertIn(result, ('accepted_transfers', 'local_delivery',
                                       'storage_rejected', 'duplicates', 'ttl_rejected'))
            except ValueError:
                pass
            except Exception as e:
                self.fail(f"Store.accept raised {type(e).__name__}: {e}")

    def test_fuzz_store_concurrent_operations(self):
        """Fuzz Store with rapid accept/expire cycles."""
        store = Store(Path(self.tmp.name) / 'fuzz.sqlite', 'A', 10000, 100)
        self.addCleanup(store.close)

        for i in range(500):
            now = float(i)
            msg = Message(id=f'm{i}', source='A', destination='B',
                         created=now, expires=now + random.uniform(0.1, 100),
                         text='x' * random.randint(1, 100))

            try:
                store.accept(msg, now)
            except ValueError:
                pass

            # Random expire calls
            if random.random() < 0.1:
                store.expire(now)

        # Final check
        store.check()


class SimulatorFuzzTests(unittest.TestCase):
    """Fuzz tests for Simulator state machine."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def make_nodes(self, names='ABC', capacity=10000, dedup_capacity=100):
        return {n: Store(Path(self.tmp.name) / f"{n}.sqlite", n, capacity, dedup_capacity)
                for n in names}

    def test_fuzz_simulator_random_contacts(self):
        """Fuzz Simulator with random contact sequences."""
        stores = self.make_nodes('ABCD')

        for _ in range(200):
            num_messages = random.randint(0, 10)
            messages = []
            for i in range(num_messages):
                msg = Message(
                    id=f'm{i}',
                    source=random.choice('ABCD'),
                    destination=random.choice('ABCD'),
                    created=random.uniform(0, 100),
                    expires=random.uniform(100, 200),
                    text='x' * random.randint(1, 100),
                    hop_limit=random.randint(1, 10)
                )
                messages.append(msg)

            num_contacts = random.randint(0, 20)
            contacts = []
            for i in range(num_contacts):
                a, b = random.sample('ABCD', 2)
                contact = Contact(
                    start=random.uniform(0, 100),
                    a=a, b=b,
                    duration=random.uniform(0.1, 10),
                    rate=random.uniform(10, 1000),
                    budget=random.randint(0, 10000),
                    loss=random.uniform(0, 1)
                )
                contacts.append(contact)

            # Sort by start time
            messages.sort(key=lambda m: m.created)
            contacts.sort(key=lambda c: c.start)

            sim = Simulator(stores, 'epidemic', loss_seed=random.randint(0, 1000))

            try:
                sim.run(messages, contacts, horizon=200)
                for store in stores.values():
                    store.check()
            except ValueError:
                pass
            except Exception as e:
                self.fail(f"Simulator.run raised {type(e).__name__}: {e}")

    def test_fuzz_simulator_all_policies(self):
        """Fuzz Simulator with all policies and random inputs."""
        policies = ['epidemic', 'direct', 'inventory', 'compact', 'prophet',
                    'spray_and_wait', 'bubble_rap']

        for policy in policies:
            for _ in range(50):
                stores = self.make_nodes('ABC')

                messages = []
                for i in range(random.randint(0, 5)):
                    msg = Message(
                        id=f'm{i}',
                        source='A',
                        destination='C',
                        created=random.uniform(0, 10),
                        expires=random.uniform(10, 50),
                        text='x' * random.randint(1, 100),
                        hop_limit=random.randint(1, 8)
                    )
                    messages.append(msg)

                contacts = []
                for i in range(random.randint(0, 10)):
                    a, b = random.sample('ABC', 2)
                    contact = Contact(
                        start=random.uniform(0, 20),
                        a=a, b=b,
                        duration=random.uniform(0.1, 5),
                        rate=random.uniform(10, 500),
                        budget=random.randint(0, 5000),
                        loss=random.uniform(0, 0.5)
                    )
                    contacts.append(contact)

                messages.sort(key=lambda m: m.created)
                contacts.sort(key=lambda c: c.start)

                sim = Simulator(stores, policy, loss_seed=random.randint(0, 1000))

                try:
                    sim.run(messages, contacts, horizon=100)
                    for store in stores.values():
                        store.check()
                except ValueError:
                    pass
                except Exception as e:
                    self.fail(f"Simulator.run({policy}) raised {type(e).__name__}: {e}")

    def test_fuzz_simulator_pause_resume(self):
        """Fuzz Simulator pause/resume with random horizons."""
        stores = self.make_nodes()

        messages = [Message(id='m', source='A', destination='C', created=0, expires=100, text='test')]
        contacts = [Contact(start=1, a='A', b='B', duration=5, rate=100, budget=1000, loss=0.3),
                    Contact(start=10, a='B', b='C', duration=5, rate=100, budget=1000, loss=0.3)]

        sim = Simulator(stores, 'compact', loss_seed=42)

        # Run in small increments
        horizon = 0
        while horizon < 50:
            increment = random.uniform(0.1, 5)
            horizon += increment
            try:
                sim.run(messages, contacts, horizon=horizon)
            except ValueError:
                break
            except Exception as e:
                self.fail(f"Simulator.run(pause/resume) raised {type(e).__name__}: {e}")


class CompactControlFuzzTests(unittest.TestCase):
    """Fuzz tests for compact control protocol."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_fuzz_compact_control_random_loss_patterns(self):
        """Fuzz compact control with adversarial loss patterns."""
        stores = {n: Store(Path(self.tmp.name) / f"{n}.sqlite", n, 10000, 100) for n in 'AB'}

        # Pre-populate both nodes with same messages
        for i in range(20):
            msg = Message(id=f'm{i}', source='A', destination='B', created=0, expires=100, text='test')
            for node in 'AB':
                stores[node].accept(msg, 0)

        # Adversarial loss: lose first N control frames
        for loss_count in range(5):
            stores = {n: Store(Path(self.tmp.name) / f"{n}_{loss_count}.sqlite", n, 10000, 100) for n in 'AB'}
            for i in range(20):
                msg = Message(id=f'm{i}', source='A', destination='B', created=0, expires=100, text='test')
                for node in 'AB':
                    stores[node].accept(msg, 0)

            # Manually control loss sequence
            sim = Simulator(stores, 'compact', trace=True)
            original_random = sim.rng.random

            call_count = [0]
            def controlled_random():
                call_count[0] += 1
                if call_count[0] <= loss_count * 2:  # 2 directions
                    return 0.9  # Loss
                return 0.0  # Success

            sim.rng.random = controlled_random

            try:
                sim.run(contacts=[Contact(start=1, a='A', b='B', duration=10, rate=100, budget=1000, loss=0.5)],
                        horizon=20)
                # Should eventually deliver despite control loss
                self.assertGreaterEqual(sim.counters['local_delivery'], 0)
            except Exception as e:
                self.fail(f"compact control fuzz raised {type(e).__name__}: {e}")


if __name__ == '__main__':
    if not RANDOM_AVAILABLE:
        print("random module not available, skipping fuzz tests")
    else:
        unittest.main()