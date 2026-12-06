#!/usr/bin/env python3
"""
Offline Chat Example

Two-party chat with relay visualization demonstrating store-carry-forward
for conversational messaging with intermediate relays.
"""
import argparse
import sys
import os
import time
import json
from dataclasses import dataclass, asdict
from typing import List, Dict, Optional

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '../../simulator'))

from dropnet.core import Message, Store, Simulator, Contact


@dataclass
class ChatMessage:
    """Chat message with metadata for visualization."""
    id: str
    from_node: str
    to_node: str
    text: str
    timestamp: float
    delivered: bool = False
    delivery_time: Optional[float] = None
    path: List[str] = None

    def __post_init__(self):
        if self.path is None:
            self.path = []


class OfflineChat:
    """Manages an offline chat simulation with visualization."""

    def __init__(self, policy='epidemic', seed=42):
        self.policy = policy
        self.seed = seed
        self.stores = {}
        self.sim = None
        self.chat_messages: List[ChatMessage] = []
        self.message_counter = 0
        self.relay_events: List[Dict] = []
        self.now = time.time()

    def setup_network(self, node_names: List[str]):
        """Create network nodes."""
        for name in node_names:
            self.stores[name] = Store(f'/tmp/dropnet_chat_{name}.db', name, capacity=65536, dedup_capacity=256)
        self.sim = Simulator(self.stores, policy=self.policy, loss_seed=self.seed, trace=True)

    def send_chat_message(self, from_node: str, to_node: str, text: str):
        """Queue a chat message for sending."""
        self.message_counter += 1
        msg_id = f'chat-{self.message_counter:03d}'

        # Create simulator message
        sim_msg = Message(
            id=msg_id,
            source=from_node,
            destination=to_node,
            created=self.now,
            expires=self.now + 3600,
            text=text,
            hop_limit=8
        )

        # Track for visualization
        chat_msg = ChatMessage(
            id=msg_id,
            from_node=from_node,
            to_node=to_node,
            text=text,
            timestamp=self.now,
            path=[from_node]
        )
        self.chat_messages.append(chat_msg)

        # Inject into simulator
        self.sim.run(messages=[sim_msg], contacts=[], horizon=self.now)
        print(f"📤 {from_node} → {to_node}: {text[:50]}{'...' if len(text) > 50 else ''}")

    def add_contact(self, a: str, b: str, duration: float, rate: int = 10000, budget: int = 50000, loss: float = 0.0):
        """Schedule a contact between two nodes."""
        contact = Contact(
            start=self.now,
            a=a, b=b,
            duration=duration,
            rate=rate,
            budget=budget,
            loss=loss
        )
        self.sim.run(messages=[], contacts=[contact], horizon=self.now + duration)

        # Record relay event for visualization
        self.relay_events.append({
            'time': self.now,
            'nodes': [a, b],
            'duration': duration
        })
        print(f"🤝 Contact: {a} ↔ {b} ({duration}s)")

        self.now += duration

    def advance_time(self, seconds: float):
        """Advance simulation time without contacts."""
        self.sim.run(messages=[], contacts=[], horizon=self.now + seconds)
        self.now += seconds

    def check_deliveries(self):
        """Check for new deliveries and update visualization."""
        for chat_msg in self.chat_messages:
            if not chat_msg.delivered:
                store = self.stores.get(chat_msg.to_node)
                if store:
                    deliveries = store.deliveries()
                    for msg_id, delivery_time, created in deliveries:
                        if msg_id == chat_msg.id:
                            chat_msg.delivered = True
                            chat_msg.delivery_time = delivery_time
                            latency = delivery_time - chat_msg.timestamp
                            print(f"📥 DELIVERED: {chat_msg.from_node} → {chat_msg.to_node} "
                                  f"({latency:.1f}s latency, path: {' → '.join(chat_msg.path)})")

    def get_stats(self) -> Dict:
        """Get chat statistics."""
        total = len(self.chat_messages)
        delivered = sum(1 for m in self.chat_messages if m.delivered)
        latencies = [m.delivery_time - m.timestamp for m in self.chat_messages if m.delivered]

        return {
            'total_messages': total,
            'delivered': delivered,
            'delivery_rate': delivered / total if total > 0 else 0,
            'avg_latency': sum(latencies) / len(latencies) if latencies else 0,
            'min_latency': min(latencies) if latencies else 0,
            'max_latency': max(latencies) if latencies else 0,
            'relay_events': len(self.relay_events)
        }

    def print_visualization(self):
        """Print a timeline visualization of the chat."""
        print("\n" + "=" * 60)
        print("CHAT TIMELINE VISUALIZATION")
        print("=" * 60)

        # Combine all events
        events = []

        for msg in self.chat_messages:
            events.append(('send', msg.timestamp, msg))
            if msg.delivered:
                events.append(('deliver', msg.delivery_time, msg))

        for relay in self.relay_events:
            events.append(('contact', relay['time'], relay))

        events.sort(key=lambda x: x[1])

        start_time = self.chat_messages[0].timestamp if self.chat_messages else self.now

        for event_type, event_time, data in events:
            rel_time = event_time - start_time
            time_str = f"[{rel_time:>7.1f}s]"

            if event_type == 'send':
                msg = data
                print(f"{time_str} 📤 {msg.from_node} → {msg.to_node}: {msg.text[:40]}")
            elif event_type == 'deliver':
                msg = data
                latency = msg.delivery_time - msg.timestamp
                print(f"{time_str} 📥 {msg.from_node} → {msg.to_node} ✓ ({latency:.1f}s)")
            elif event_type == 'contact':
                relay = data
                print(f"{time_str} 🤝 {relay['nodes'][0]} ↔ {relay['nodes'][1]} ({relay['duration']:.0f}s)")

    def export_trace(self, filepath: str):
        """Export simulation trace for analysis."""
        trace_data = {
            'policy': self.policy,
            'seed': self.seed,
            'messages': [asdict(m) for m in self.chat_messages],
            'relays': self.relay_events,
            'stats': self.get_stats(),
            'simulator_trace': self.sim.trace if self.sim.trace else []
        }
        with open(filepath, 'w') as f:
            json.dump(trace_data, f, indent=2)
        print(f"\nTrace exported to {filepath}")

    def cleanup(self):
        """Clean up temporary databases."""
        for store in self.stores.values():
            store.close()
            db_file = f'/tmp/dropnet_chat_{store.node}.db'
            if os.path.exists(db_file):
                os.remove(db_file)


def run_demo():
    """Run a predefined chat demo scenario."""
    print("=== Offline Chat Demo ===\n")

    # Create chat with 3 nodes: Alice, Bob, and a relay (Charlie)
    chat = OfflineChat(policy='epidemic', seed=42)
    chat.setup_network(['alice', 'bob', 'charlie'])

    # Scenario: Alice and Bob want to chat but are never in direct contact
    # Charlie acts as a relay between them

    print("--- Scenario: Alice and Bob chat via Charlie (relay) ---\n")

    # Alice sends first message
    chat.send_chat_message('alice', 'bob', "Hey Bob! Can you hear me?")

    # Alice meets Charlie
    chat.add_contact('alice', 'charlie', 30)

    # Charlie meets Bob (relays message)
    chat.add_contact('charlie', 'bob', 30)

    # Check deliveries
    chat.check_deliveries()

    # Bob replies
    chat.send_chat_message('bob', 'alice', "Loud and clear! How are you?")

    # Bob meets Charlie
    chat.add_contact('bob', 'charlie', 30)

    # Charlie meets Alice (relays reply)
    chat.add_contact('charlie', 'alice', 30)

    # Check deliveries
    chat.check_deliveries()

    # More messages
    chat.send_chat_message('alice', 'bob', "Great! Meeting at 7pm?")
    chat.add_contact('alice', 'charlie', 20)
    chat.add_contact('charlie', 'bob', 20)
    chat.check_deliveries()

    chat.send_chat_message('bob', 'alice', "Perfect! See you there.")
    chat.add_contact('bob', 'charlie', 20)
    chat.add_contact('charlie', 'alice', 20)
    chat.check_deliveries()

    # Print visualization
    chat.print_visualization()

    # Print stats
    stats = chat.get_stats()
    print("\n" + "=" * 60)
    print("CHAT STATISTICS")
    print("=" * 60)
    print(f"Total messages:     {stats['total_messages']}")
    print(f"Delivered:          {stats['delivered']}")
    print(f"Delivery rate:      {stats['delivery_rate']*100:.1f}%")
    print(f"Avg latency:        {stats['avg_latency']:.1f}s")
    print(f"Min latency:        {stats['min_latency']:.1f}s")
    print(f"Max latency:        {stats['max_latency']:.1f}s")
    print(f"Relay events:       {stats['relay_events']}")

    # Export trace
    chat.export_trace('/tmp/offline_chat_trace.json')

    chat.cleanup()


def run_interactive():
    """Run interactive chat mode."""
    print("=== Offline Chat Interactive ===")
    print("Nodes: alice, bob, charlie (relay)")
    print("Commands:")
    print("  send <from> <to> <text>     - Send a message")
    print("  contact <a> <b> <duration>  - Nodes meet")
    print("  advance <seconds>           - Advance time")
    print("  check                       - Check deliveries")
    print("  viz                         - Show visualization")
    print("  stats                       - Show statistics")
    print("  export <file>               - Export trace")
    print("  quit                        - Exit")

    chat = OfflineChat(policy='epidemic', seed=42)
    chat.setup_network(['alice', 'bob', 'charlie'])

    while True:
        try:
            cmd = input("\n> ").strip().split()
            if not cmd:
                continue

            if cmd[0] == 'quit':
                break
            elif cmd[0] == 'send' and len(cmd) >= 4:
                chat.send_chat_message(cmd[1], cmd[2], ' '.join(cmd[3:]))
            elif cmd[0] == 'contact' and len(cmd) >= 4:
                chat.add_contact(cmd[1], cmd[2], float(cmd[3]))
            elif cmd[0] == 'advance' and len(cmd) >= 2:
                chat.advance_time(float(cmd[1]))
            elif cmd[0] == 'check':
                chat.check_deliveries()
            elif cmd[0] == 'viz':
                chat.print_visualization()
            elif cmd[0] == 'stats':
                stats = chat.get_stats()
                for k, v in stats.items():
                    print(f"  {k}: {v}")
            elif cmd[0] == 'export' and len(cmd) >= 2:
                chat.export_trace(cmd[1])
            else:
                print("Unknown command")

        except KeyboardInterrupt:
            break
        except Exception as e:
            print(f"Error: {e}")

    chat.cleanup()


def main():
    parser = argparse.ArgumentParser(description='DropNet Offline Chat')
    parser.add_argument('--interactive', '-i', action='store_true', help='Interactive mode')
    parser.add_argument('--policy', '-p', default='epidemic',
                        choices=['epidemic', 'direct', 'inventory', 'compact',
                                 'prophet', 'spray_and_wait', 'bubble_rap'],
                        help='Forwarding policy')
    args = parser.parse_args()

    if args.interactive:
        run_interactive()
    else:
        run_demo()


if __name__ == '__main__':
    main()