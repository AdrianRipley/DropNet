#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Microbenchmarks for DropNet transport components.

Benchmarks codec, transfer, and store operations with:
- Memory allocation tracking
- Latency percentiles (p50, p95, p99, p99.9)
- Throughput measurements
"""

import gc
import statistics
import sys
import time
import tracemalloc
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory

from dropnet import Message, Contact, Store, Simulator
from dropnet.compact import (
    HEADER, Summary, contact_salt, control_budget, decode_summary,
    encode_summary, fingerprint, plan_frames,
)
from dropnet.local_node import (
    DATA, SUMMARY, HEADER as LN_HEADER, MAX_DATAGRAM,
    packet, unpack_packet, encode_message, decode_message, LocalNode
)


class BenchmarkResult:
    """Container for benchmark results with percentile calculations."""

    def __init__(self, name, iterations, times_ns, memory_bytes=None):
        self.name = name
        self.iterations = iterations
        self.times_ns = sorted(times_ns)
        self.memory_bytes = memory_bytes

    @property
    def mean_ns(self):
        return statistics.mean(self.times_ns)

    @property
    def median_ns(self):
        return statistics.median(self.times_ns)

    @property
    def stdev_ns(self):
        return statistics.stdev(self.times_ns) if len(self.times_ns) > 1 else 0

    def percentile(self, p):
        """Calculate percentile (0-100)."""
        if not self.times_ns:
            return 0
        k = (len(self.times_ns) - 1) * p / 100
        f = int(k)
        c = min(f + 1, len(self.times_ns) - 1)
        if f == c:
            return self.times_ns[f]
        return self.times_ns[f] + (self.times_ns[c] - self.times_ns[f]) * (k - f)

    def p50(self): return self.percentile(50)
    def p95(self): return self.percentile(95)
    def p99(self): return self.percentile(99)
    def p999(self): return self.percentile(99.9)

    def min_ns(self): return self.times_ns[0]
    def max_ns(self): return self.times_ns[-1]

    def ops_per_sec(self):
        if self.mean_ns == 0:
            return float('inf')
        return 1_000_000_000 / self.mean_ns

    def format_ns(self, ns):
        """Format nanoseconds to human readable."""
        if ns < 1000:
            return f"{ns:.1f} ns"
        elif ns < 1_000_000:
            return f"{ns/1000:.2f} µs"
        elif ns < 1_000_000_000:
            return f"{ns/1_000_000:.2f} ms"
        else:
            return f"{ns/1_000_000_000:.2f} s"

    def __str__(self):
        lines = [
            f"\n{self.name}:",
            f"  Iterations: {self.iterations}",
            f"  Mean:       {self.format_ns(self.mean_ns)} ({self.ops_per_sec():,.0f} ops/sec)",
            f"  Median:     {self.format_ns(self.median_ns)}",
            f"  Stdev:      {self.format_ns(self.stdev_ns)}",
            f"  Min:        {self.format_ns(self.min_ns())}",
            f"  Max:        {self.format_ns(self.max_ns())}",
            f"  Percentiles:",
            f"    p50:  {self.format_ns(self.p50())}",
            f"    p95:  {self.format_ns(self.p95())}",
            f"    p99:  {self.format_ns(self.p99())}",
            f"    p99.9:{self.format_ns(self.p999())}",
        ]
        if self.memory_bytes is not None:
            lines.append(f"  Memory:     {self.memory_bytes / 1024:.1f} KB total, {self.memory_bytes / self.iterations:.1f} B/op")
        return "\n".join(lines)


def benchmark(func, iterations, warmup=100, name="Benchmark"):
    """Run a benchmark with warmup and memory tracking."""
    # Warmup
    for _ in range(warmup):
        func()

    gc.collect()
    tracemalloc.start()

    times = []
    for _ in range(iterations):
        start = time.perf_counter_ns()
        func()
        times.append(time.perf_counter_ns() - start)

    current, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    return BenchmarkResult(name, iterations, times, peak)


def benchmark_with_args(func, args_list, warmup=100, name="Benchmark"):
    """Run benchmark with varying arguments."""
    # Warmup
    for args in args_list[:min(warmup, len(args_list))]:
        func(*args)

    gc.collect()
    tracemalloc.start()

    times = []
    for args in args_list:
        start = time.perf_counter_ns()
        func(*args)
        times.append(time.perf_counter_ns() - start)

    current, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    return BenchmarkResult(name, len(args_list), times, peak)


def run_codec_benchmarks():
    """Benchmark compact codec operations."""
    print("\n" + "=" * 60)
    print("CODEC BENCHMARKS")
    print("=" * 60)

    results = []

    # Fingerprint
    def bench_fingerprint():
        fingerprint("test_message_id_12345", 42)

    results.append(benchmark(bench_fingerprint, 100000, name="fingerprint()"))

    # Encode summary (small)
    def bench_encode_small():
        tokens = [fingerprint(f"m{i}", 42) for i in range(10)]
        encode_summary(42, tokens)

    results.append(benchmark(bench_encode_small, 50000, name="encode_summary(10 tokens)"))

    # Encode summary (large)
    def bench_encode_large():
        tokens = [fingerprint(f"m{i}", 42) for i in range(1000)]
        encode_summary(42, tokens)

    results.append(benchmark(bench_encode_large, 10000, name="encode_summary(1000 tokens)"))

    # Decode summary (small)
    tokens = [fingerprint(f"m{i}", 42) for i in range(10)]
    frame = encode_summary(42, tokens)

    def bench_decode_small():
        decode_summary(frame)

    results.append(benchmark(bench_decode_small, 50000, name="decode_summary(10 tokens)"))

    # Decode summary (large)
    tokens = [fingerprint(f"m{i}", 42) for i in range(1000)]
    frame = encode_summary(42, tokens)

    def bench_decode_large():
        decode_summary(frame)

    results.append(benchmark(bench_decode_large, 10000, name="decode_summary(1000 tokens)"))

    # Plan frames
    ids = [f"m{i}" for i in range(100)]

    def bench_plan_frames():
        plan_frames(ids, 42, 8192)

    results.append(benchmark(bench_plan_frames, 20000, name="plan_frames(100 ids)"))

    # Round-trip
    def bench_roundtrip():
        tokens = [fingerprint(f"m{i}", 42) for i in range(50)]
        frame = encode_summary(42, tokens)
        decode_summary(frame)

    results.append(benchmark(bench_roundtrip, 20000, name="encode+decode roundtrip(50 tokens)"))

    # Contact salt
    def bench_contact_salt():
        contact_salt(1, 1.0, "A", "B")

    results.append(benchmark(bench_contact_salt, 100000, name="contact_salt()"))

    # Control budget
    def bench_control_budget():
        control_budget(1000, 10.0, 100.0)

    results.append(benchmark(bench_control_budget, 100000, name="control_budget()"))

    for r in results:
        print(r)

    return results


def run_message_benchmarks():
    """Benchmark message encoding/decoding."""
    print("\n" + "=" * 60)
    print("MESSAGE BENCHMARKS")
    print("=" * 60)

    results = []

    # Create message
    def bench_create_message():
        Message(
            id="test_msg_12345",
            source="A",
            destination="B",
            created=time.time(),
            expires=time.time() + 3600,
            text="Hello, world!" * 10,
            hops=0,
            hop_limit=8
        )

    results.append(benchmark(bench_create_message, 50000, name="Message() creation"))

    # Encode message
    msg = Message(
        id="test_msg_12345",
        source="A",
        destination="B",
        created=time.time(),
        expires=time.time() + 3600,
        text="Hello, world!" * 10,
        hops=0,
        hop_limit=8
    )

    def bench_encode_message():
        encode_message(msg)

    results.append(benchmark(bench_encode_message, 50000, name="encode_message()"))

    # Decode message
    encoded = encode_message(msg)

    def bench_decode_message():
        decode_message(encoded)

    results.append(benchmark(bench_decode_message, 50000, name="decode_message()"))

    # Round-trip
    def bench_message_roundtrip():
        encoded = encode_message(msg)
        decode_message(encoded)

    results.append(benchmark(bench_message_roundtrip, 30000, name="encode+decode message roundtrip"))

    # Large message
    large_msg = Message(
        id="large_msg",
        source="A",
        destination="B",
        created=time.time(),
        expires=time.time() + 3600,
        text="x" * 512,
        hops=0,
        hop_limit=8
    )

    def bench_large_message_roundtrip():
        encoded = encode_message(large_msg)
        decode_message(encoded)

    results.append(benchmark(bench_large_message_roundtrip, 10000, name="large message roundtrip (512B)"))

    for r in results:
        print(r)

    return results


def run_packet_benchmarks():
    """Benchmark packet encoding/decoding."""
    print("\n" + "=" * 60)
    print("PACKET BENCHMARKS")
    print("=" * 60)

    results = []

    session = 42
    body = b"x" * 500

    # Packet
    def bench_packet():
        packet(session, DATA, body)

    results.append(benchmark(bench_packet, 100000, name="packet() encode"))

    # Unpack packet
    framed = packet(session, DATA, body)

    def bench_unpack():
        unpack_packet(framed)

    results.append(benchmark(bench_unpack, 100000, name="unpack_packet()"))

    # Round-trip
    def bench_packet_roundtrip():
        framed = packet(session, DATA, body)
        unpack_packet(framed)

    results.append(benchmark(bench_packet_roundtrip, 50000, name="packet roundtrip"))

    for r in results:
        print(r)

    return results


def run_store_benchmarks():
    """Benchmark Store operations."""
    print("\n" + "=" * 60)
    print("STORE BENCHMARKS")
    print("=" * 60)

    results = []

    with TemporaryDirectory() as tmp:
        store = Store(Path(tmp) / "bench.sqlite", "A", 65536, 2048)

        # Accept message
        def bench_accept():
            msg = Message(
                id=f"m{time.time_ns()}",
                source="A",
                destination="B",
                created=time.time(),
                expires=time.time() + 3600,
                text="test" * 10,
                hops=0,
                hop_limit=8
            )
            store.accept(msg, time.time())

        results.append(benchmark(bench_accept, 10000, name="Store.accept()"))

        # Pre-populate
        for i in range(1000):
            msg = Message(
                id=f"pre_{i}",
                source="A",
                destination="B",
                created=i,
                expires=i + 3600,
                text="x" * 50,
                hops=0,
                hop_limit=8
            )
            store.accept(msg, float(i))

        # Messages query
        def bench_messages():
            store.messages(time.time())

        results.append(benchmark(bench_messages, 10000, name="Store.messages()"))

        # Inventory
        def bench_inventory():
            store.inventory(time.time())

        results.append(benchmark(bench_inventory, 10000, name="Store.inventory()"))

        # Expire
        def bench_expire():
            store.expire(time.time() + 7200)

        results.append(benchmark(bench_expire, 10000, name="Store.expire()"))

        # Deliveries
        def bench_deliveries():
            store.deliveries()

        results.append(benchmark(bench_deliveries, 10000, name="Store.deliveries()"))

        # Check
        def bench_check():
            store.check()

        results.append(benchmark(bench_check, 10000, name="Store.check()"))

        store.close()

    for r in results:
        print(r)

    return results


def run_simulator_benchmarks():
    """Benchmark Simulator operations."""
    print("\n" + "=" * 60)
    print("SIMULATOR BENCHMARKS")
    print("=" * 60)

    results = []

    with TemporaryDirectory() as tmp:
        # Epidemic policy
        stores = {n: Store(Path(tmp) / f"{n}.sqlite", n, 10000, 100) for n in 'ABC'}

        messages = [Message(
            id=f"m{i}",
            source="A",
            destination="C",
            created=0,
            expires=1000,
            text="test" * 10,
            hops=0,
            hop_limit=8
        ) for i in range(10)]

        contacts = [Contact(
            start=t, a="A", b="B", duration=10, rate=100, budget=1000, loss=0.0
        ) for t in range(1, 100, 10)] + [Contact(
            start=t, a="B", b="C", duration=10, rate=100, budget=1000, loss=0.0
        ) for t in range(1, 100, 10)]

        def bench_epidemic():
            sim = Simulator(stores, 'epidemic', loss_seed=0)
            sim.run(messages, contacts, horizon=200)

        results.append(benchmark(bench_epidemic, 100, name="Simulator epidemic (10 msgs, 18 contacts)"))

        for store in stores.values():
            store.close()

        # Compact policy
        stores = {n: Store(Path(tmp) / f"{n}c.sqlite", n, 10000, 100) for n in 'ABC'}

        def bench_compact():
            sim = Simulator(stores, 'compact', loss_seed=0)
            sim.run(messages, contacts, horizon=200)

        results.append(benchmark(bench_compact, 100, name="Simulator compact (10 msgs, 18 contacts)"))

        for store in stores.values():
            store.close()

        # Many messages
        stores = {n: Store(Path(tmp) / f"{n}m.sqlite", n, 100000, 1000) for n in 'ABC'}

        many_messages = [Message(
            id=f"m{i}",
            source="A",
            destination="C",
            created=0,
            expires=1000,
            text="test" * 10,
            hops=0,
            hop_limit=8
        ) for i in range(100)]

        many_contacts = [Contact(
            start=t, a="A", b="B", duration=10, rate=100, budget=10000, loss=0.0
        ) for t in range(1, 100, 10)] + [Contact(
            start=t, a="B", b="C", duration=10, rate=100, budget=10000, loss=0.0
        ) for t in range(1, 100, 10)]

        def bench_many():
            sim = Simulator(stores, 'epidemic', loss_seed=0)
            sim.run(many_messages, many_contacts, horizon=200)

        results.append(benchmark(bench_many, 20, name="Simulator epidemic (100 msgs, 18 contacts)"))

        for store in stores.values():
            store.close()

    for r in results:
        print(r)

    return results


def run_local_node_benchmarks():
    """Benchmark LocalNode operations."""
    print("\n" + "=" * 60)
    print("LOCAL NODE BENCHMARKS")
    print("=" * 60)

    results = []

    class FakeSocket:
        def __init__(self):
            self.sent = []

        def sendto(self, data, destination):
            self.sent.append((data, destination))
            return len(data)

    with TemporaryDirectory() as tmp:
        store = Store(Path(tmp) / "node.sqlite", "A", 65536, 256)
        sock = FakeSocket()
        node = LocalNode(store, sock)

        node.begin(12345, 42)

        # Send summaries
        def bench_send_summaries():
            node.send_summaries()

        results.append(benchmark(bench_send_summaries, 10000, name="LocalNode.send_summaries()"))

        # Offer (no summaries)
        def bench_offer_fallback():
            node.offer()

        results.append(benchmark(bench_offer_fallback, 10000, name="LocalNode.offer() fallback"))

        # Receive summary
        summary_data = packet(42, SUMMARY, encode_summary(42, [b'abcdefgh']))

        def bench_receive_summary():
            node.receive(summary_data, ('127.0.0.1', 12345))

        results.append(benchmark(bench_receive_summary, 10000, name="LocalNode.receive(summary)"))

        # Receive data
        msg = Message(
            id="test", source="A", destination="B",
            created=time.time(), expires=time.time() + 3600,
            text="hello", hops=1, hop_limit=8
        )
        data_packet = packet(42, DATA, encode_message(msg))

        def bench_receive_data():
            node.receive(data_packet, ('127.0.0.1', 12345))

        results.append(benchmark(bench_receive_data, 10000, name="LocalNode.receive(data)"))

        # Drain
        def bench_drain():
            node.drain(0.01)

        results.append(benchmark(bench_drain, 10000, name="LocalNode.drain()"))

        store.close()

    for r in results:
        print(r)

    return results


def run_memory_benchmarks():
    """Benchmark memory allocations."""
    print("\n" + "=" * 60)
    print("MEMORY ALLOCATION BENCHMARKS")
    print("=" * 60)

    results = []

    # Message creation allocation
    def bench_message_alloc():
        Message(
            id="test", source="A", destination="B",
            created=0, expires=100, text="x" * 100,
            hops=0, hop_limit=8
        )

    gc.collect()
    tracemalloc.start()
    for _ in range(10000):
        bench_message_alloc()
    current, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    results.append(BenchmarkResult("Message allocation (10k)", 10000, [0], peak))

    # Frame encoding allocation
    tokens = [fingerprint(f"m{i}", 42) for i in range(100)]

    def bench_encode_alloc():
        encode_summary(42, tokens)

    gc.collect()
    tracemalloc.start()
    for _ in range(10000):
        bench_encode_alloc()
    current, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    results.append(BenchmarkResult("encode_summary allocation (10k)", 10000, [0], peak))

    # Store accept allocation
    with TemporaryDirectory() as tmp:
        store = Store(Path(tmp) / "mem.sqlite", "A", 65536, 2048)

        def bench_store_alloc():
            msg = Message(
                id=f"m{time.time_ns()}", source="A", destination="B",
                created=time.time(), expires=time.time() + 3600,
                text="test" * 10, hops=0, hop_limit=8
            )
            store.accept(msg, time.time())

        gc.collect()
        tracemalloc.start()
        for _ in range(1000):
            bench_store_alloc()
        current, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        results.append(BenchmarkResult("Store.accept allocation (1k)", 1000, [0], peak))

        store.close()

    for r in results:
        print(r)

    return results


def main():
    import argparse
    parser = argparse.ArgumentParser(description='Run DropNet transport benchmarks')
    parser.add_argument('--codec', action='store_true', help='Run codec benchmarks')
    parser.add_argument('--message', action='store_true', help='Run message benchmarks')
    parser.add_argument('--packet', action='store_true', help='Run packet benchmarks')
    parser.add_argument('--store', action='store_true', help='Run store benchmarks')
    parser.add_argument('--simulator', action='store_true', help='Run simulator benchmarks')
    parser.add_argument('--local-node', action='store_true', help='Run local node benchmarks')
    parser.add_argument('--memory', action='store_true', help='Run memory benchmarks')
    parser.add_argument('--all', action='store_true', help='Run all benchmarks')
    parser.add_argument('--iterations', type=int, default=None, help='Override default iterations')
    parser.add_argument('--json', action='store_true', help='Output JSON summary')

    args = parser.parse_args()

    if not any([args.codec, args.message, args.packet, args.store,
                args.simulator, args.local_node, args.memory, args.all]):
        args.all = True

    all_results = []

    if args.codec or args.all:
        all_results.extend(run_codec_benchmarks())

    if args.message or args.all:
        all_results.extend(run_message_benchmarks())

    if args.packet or args.all:
        all_results.extend(run_packet_benchmarks())

    if args.store or args.all:
        all_results.extend(run_store_benchmarks())

    if args.simulator or args.all:
        all_results.extend(run_simulator_benchmarks())

    if args.local_node or args.all:
        all_results.extend(run_local_node_benchmarks())

    if args.memory or args.all:
        all_results.extend(run_memory_benchmarks())

    # Summary
    print("\n" + "=" * 60)
    print("SUMMARY")
    print("=" * 60)
    for r in all_results:
        print(f"{r.name:50s}  {r.format_ns(r.mean_ns):>12s}  {r.ops_per_sec():>12,.0f} ops/s  p99: {r.format_ns(r.p99())}")

    if args.json:
        import json
        summary = {
            r.name: {
                "iterations": r.iterations,
                "mean_ns": r.mean_ns,
                "median_ns": r.median_ns,
                "stdev_ns": r.stdev_ns,
                "min_ns": r.min_ns(),
                "max_ns": r.max_ns(),
                "p50_ns": r.p50(),
                "p95_ns": r.p95(),
                "p99_ns": r.p99(),
                "p999_ns": r.p999(),
                "ops_per_sec": r.ops_per_sec(),
                "memory_bytes": r.memory_bytes
            }
            for r in all_results
        }
        print("\nJSON OUTPUT:")
        print(json.dumps(summary, indent=2))

    return 0


if __name__ == '__main__':
    sys.exit(main())