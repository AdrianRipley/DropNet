#!/usr/bin/env python3
"""
Emergency Broadcast Example

One-to-many emergency alert demonstration using store-carry-forward.
Simulates emergency alerts propagating through a mesh network.
"""
import argparse
import sys
import os
import time
import random

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '../../simulator'))

from dropnet.core import Message, Store, Simulator, Contact


def create_emergency_network(num_nodes=10, seed=42):
    """Create a network of nodes for emergency broadcast."""
    random.seed(seed)
    stores = {}
    node_names = [f'node-{i:02d}' for i in range(num_nodes)]

    for name in node_names:
        stores[name] = Store(f'/tmp/dropnet_emergency_{name}.db', name, capacity=65536, dedup_capacity=512)

    return stores, node_names


def generate_mobility_contacts(node_names, start_time, duration_hours=2, contact_interval=300,
                               contact_duration=60, rate=5000, budget=50000, loss=0.05, seed=42):
    """Generate random mobility contacts between nodes."""
    random.seed(seed)
    contacts = []
    current_time = start_time
    end_time = start_time + duration_hours * 3600

    while current_time < end_time:
        # Random subset of nodes meet
        num_meeting = random.randint(2, min(4, len(node_names)))
        meeting_nodes = random.sample(node_names, num_meeting)

        # Create pairwise contacts
        for i in range(len(meeting_nodes)):
            for j in range(i + 1, len(meeting_nodes)):
                contacts.append(Contact(
                    start=current_time + random.uniform(0, contact_interval),
                    a=meeting_nodes[i],
                    b=meeting_nodes[j],
                    duration=contact_duration,
                    rate=rate,
                    budget=budget,
                    loss=loss
                ))

        current_time += contact_interval

    # Sort by start time
    contacts.sort(key=lambda c: c.start)
    return contacts


def run_emergency_broadcast(policy='epidemic', num_nodes=10, seed=42):
    """Run emergency broadcast simulation."""
    stores, node_names = create_emergency_network(num_nodes, seed)
    sim = Simulator(stores, policy=policy, loss_seed=seed, trace=True)

    now = time.time()

    # Emergency alert from node-00 (emergency center)
    emergency_msg = Message(
        id='EMERGENCY-ALERT-001',
        source='node-00',
        destination='broadcast',  # Special: deliver to all
        created=now,
        expires=now + 7200,  # 2 hours
        text='EMERGENCY ALERT: Severe weather warning for the area. Seek shelter immediately. '
             'This is a test of the DropNet emergency broadcast system.',
        hop_limit=10
    )

    # For broadcast simulation, we'll create individual messages for each node
    # but with the same content - in reality this would be a multicast
    broadcast_messages = []
    for i, node in enumerate(node_names):
        if node != 'node-00':
            broadcast_messages.append(Message(
                id=f'EMERGENCY-ALERT-001-{i:02d}',
                source='node-00',
                destination=node,
                created=now,
                expires=now + 7200,
                text=emergency_msg.text,
                hop_limit=10
            ))

    # Generate mobility contacts
    contacts = generate_mobility_contacts(node_names, now, seed=seed)

    print(f"=== Emergency Broadcast Demo (Policy: {policy}) ===")
    print(f"Nodes: {num_nodes}")
    print(f"Broadcast messages: {len(broadcast_messages)}")
    print(f"Contacts: {len(contacts)}")
    print(f"Duration: 2 hours simulated")
    print()

    # Run simulation
    counters = sim.run(messages=broadcast_messages, contacts=contacts, horizon=now + 7200)

    # Analyze results
    print("=== Simulation Results ===")
    for key, value in sorted(counters.items()):
        if value > 0:
            print(f"  {key}: {value}")

    # Delivery analysis
    print("\n=== Delivery Analysis ===")
    delivered_count = 0
    delivery_times = []

    for name, store in stores.items():
        deliveries = store.deliveries()
        if deliveries:
            for msg_id, delivery_time, created in deliveries:
                delivered_count += 1
                delivery_times.append(delivery_time - now)
                print(f"  {name}: {msg_id} delivered at {delivery_time - now:.1f}s")

    print(f"\nTotal deliveries: {delivered_count}/{len(broadcast_messages)} "
          f"({100*delivered_count/len(broadcast_messages):.1f}%)")

    if delivery_times:
        print(f"Average delivery time: {sum(delivery_times)/len(delivery_times):.1f}s")
        print(f"Min delivery time: {min(delivery_times):.1f}s")
        print(f"Max delivery time: {max(delivery_times):.1f}s")

    # Policy-specific stats
    if policy == 'prophet':
        print(f"\nPRoPHET suppressed forwards: {counters.get('prophet_suppressed', 0)}")
    elif policy == 'spray_and_wait':
        print(f"\nSpray forwarded: {counters.get('spray_forwarded', 0)}")
        print(f"Wait suppressed: {counters.get('wait_suppressed', 0)}")
    elif policy == 'bubble_rap':
        print(f"\nBubble community forwards: {counters.get('bubble_community_forward', 0)}")
        print(f"Bubble global forwards: {counters.get('bubble_global_forward', 0)}")
        print(f"Bubble suppressed: {counters.get('bubble_suppressed', 0)}")

    # Cleanup
    for store in stores.values():
        store.close()
        db_file = f'/tmp/dropnet_emergency_{store.node}.db'
        if os.path.exists(db_file):
            os.remove(db_file)

    return counters


def compare_policies():
    """Compare different forwarding policies for emergency broadcast."""
    policies = ['epidemic', 'direct', 'prophet', 'spray_and_wait', 'bubble_rap']
    results = {}

    print("=== Policy Comparison for Emergency Broadcast ===\n")

    for policy in policies:
        print(f"\n--- Testing {policy} ---")
        counters = run_emergency_broadcast(policy=policy, num_nodes=10, seed=42)
        results[policy] = counters

    print("\n\n=== SUMMARY ===")
    print(f"{'Policy':<20} {'Delivered':<12} {'Attempts':<12} {'Contacts':<10} {'Control Bytes':<14}")
    print("-" * 70)

    for policy in policies:
        c = results[policy]
        delivered = c.get('accepted_transfers', 0) + c.get('local_delivery', 0)
        attempts = c.get('attempts', 0)
        contacts = c.get('contacts', 0)
        control_bytes = c.get('control_bytes', 0)
        print(f"{policy:<20} {delivered:<12} {attempts:<12} {contacts:<10} {control_bytes:<14}")


def main():
    parser = argparse.ArgumentParser(description='DropNet Emergency Broadcast Demo')
    parser.add_argument('--policy', '-p', default='epidemic',
                        choices=['epidemic', 'direct', 'inventory', 'compact',
                                 'prophet', 'spray_and_wait', 'bubble_rap'],
                        help='Forwarding policy')
    parser.add_argument('--nodes', '-n', type=int, default=10, help='Number of nodes')
    parser.add_argument('--seed', '-s', type=int, default=42, help='Random seed')
    parser.add_argument('--compare', '-c', action='store_true', help='Compare all policies')
    args = parser.parse_args()

    if args.compare:
        compare_policies()
    else:
        run_emergency_broadcast(policy=args.policy, num_nodes=args.nodes, seed=args.seed)


if __name__ == '__main__':
    main()