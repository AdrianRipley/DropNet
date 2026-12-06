#!/usr/bin/env python3
"""
Basic Messenger Example

A minimal CLI messenger demonstrating store-carry-forward messaging
using the DropNet simulator core.
"""
import argparse
import sys
import os
import time

# Add simulator to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '../../simulator'))

from dropnet.core import Message, Store, Simulator, Contact


def create_demo_nodes():
    """Create demo nodes with stores."""
    stores = {}
    for name in ['alice', 'bob', 'charlie']:
        stores[name] = Store(f'/tmp/dropnet_{name}.db', name, capacity=65536, dedup_capacity=256)
    return stores


def run_basic_messenger():
    """Run a basic messenger simulation."""
    stores = create_demo_nodes()
    sim = Simulator(stores, policy='epidemic', loss_seed=42, trace=True)

    # Create messages
    now = time.time()
    messages = [
        Message(
            id='msg-001',
            source='alice',
            destination='bob',
            created=now,
            expires=now + 3600,  # 1 hour TTL
            text='Hello Bob! This is Alice.'
        ),
        Message(
            id='msg-002',
            source='bob',
            destination='alice',
            created=now + 10,
            expires=now + 3610,
            text='Hi Alice! Received your message.'
        ),
        Message(
            id='msg-003',
            source='charlie',
            destination='alice',
            created=now + 20,
            expires=now + 3620,
            text='Hey everyone! Charlie here.'
        ),
    ]

    # Create contacts (node meetings)
    contacts = [
        Contact(start=now + 5, a='alice', b='bob', duration=30, rate=10000, budget=50000, loss=0.0),
        Contact(start=now + 25, a='bob', b='charlie', duration=30, rate=10000, budget=50000, loss=0.0),
        Contact(start=now + 45, a='alice', b='charlie', duration=30, rate=10000, budget=50000, loss=0.0),
    ]

    # Run simulation
    print("=== DropNet Basic Messenger Demo ===")
    print(f"Nodes: {list(stores.keys())}")
    print(f"Messages: {len(messages)}")
    print(f"Contacts: {len(contacts)}")
    print()

    counters = sim.run(messages=messages, contacts=contacts, horizon=now + 100)

    # Print results
    print("=== Simulation Results ===")
    for key, value in sorted(counters.items()):
        print(f"  {key}: {value}")

    # Show deliveries
    print("\n=== Deliveries ===")
    for name, store in stores.items():
        deliveries = store.deliveries()
        if deliveries:
            print(f"  {name}: {len(deliveries)} deliveries")
            for msg_id, delivery_time, created in deliveries:
                print(f"    {msg_id} delivered at {delivery_time:.1f} (created {created:.1f})")

    # Cleanup
    for store in stores.values():
        store.close()
        os.remove(store.db._filename if hasattr(store.db, '_filename') else f'/tmp/dropnet_{store.node}.db')

    return counters


def interactive_mode():
    """Run interactive messenger mode."""
    stores = create_demo_nodes()
    sim = Simulator(stores, policy='epidemic', loss_seed=42, trace=False)

    print("=== DropNet Interactive Messenger ===")
    print("Commands: send <from> <to> <text> | contact <a> <b> <duration> | run | quit")
    print("Nodes:", list(stores.keys()))

    now = time.time()
    message_count = 0
    contact_count = 0

    while True:
        try:
            cmd = input("\n> ").strip().split()
            if not cmd:
                continue

            if cmd[0] == 'quit':
                break
            elif cmd[0] == 'send' and len(cmd) >= 4:
                source, dest = cmd[1], cmd[2]
                text = ' '.join(cmd[3:])
                if source not in stores or dest not in stores:
                    print(f"Unknown node. Available: {list(stores.keys())}")
                    continue

                message_count += 1
                msg = Message(
                    id=f'msg-{message_count:03d}',
                    source=source,
                    destination=dest,
                    created=now,
                    expires=now + 3600,
                    text=text
                )
                sim.run(messages=[msg], contacts=[], horizon=now)
                print(f"Sent: {msg.id} from {source} to {dest}")

            elif cmd[0] == 'contact' and len(cmd) >= 4:
                a, b = cmd[1], cmd[2]
                duration = float(cmd[3])
                if a not in stores or b not in stores:
                    print(f"Unknown node. Available: {list(stores.keys())}")
                    continue

                contact_count += 1
                contact = Contact(
                    start=now,
                    a=a, b=b,
                    duration=duration,
                    rate=10000,
                    budget=50000,
                    loss=0.0
                )
                sim.run(messages=[], contacts=[contact], horizon=now + duration)
                print(f"Contact: {a} <-> {b} for {duration}s")

            elif cmd[0] == 'run':
                # Run simulation with current state
                counters = sim.run(messages=[], contacts=[], horizon=now + 60)
                print("Simulation step complete:")
                for k, v in sorted(counters.items()):
                    if v > 0:
                        print(f"  {k}: {v}")

            else:
                print("Unknown command. Try: send, contact, run, quit")

        except KeyboardInterrupt:
            break
        except Exception as e:
            print(f"Error: {e}")

    # Show final deliveries
    print("\n=== Final Deliveries ===")
    for name, store in stores.items():
        deliveries = store.deliveries()
        if deliveries:
            print(f"  {name}: {len(deliveries)} deliveries")

    for store in stores.values():
        store.close()
        db_file = f'/tmp/dropnet_{store.node}.db'
        if os.path.exists(db_file):
            os.remove(db_file)


def main():
    parser = argparse.ArgumentParser(description='DropNet Basic Messenger')
    parser.add_argument('--interactive', '-i', action='store_true', help='Run interactive mode')
    args = parser.parse_args()

    if args.interactive:
        interactive_mode()
    else:
        run_basic_messenger()


if __name__ == '__main__':
    main()