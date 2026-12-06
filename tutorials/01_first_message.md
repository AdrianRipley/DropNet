# Tutorial 1: Send Your First Message in the Simulator

Learn how to use the DropNet simulator to send your first store-carry-forward message.

## Prerequisites

- Python 3.8+
- DropNet simulator (in `../simulator/`)

## Step 1: Understand the Core Components

The simulator has three main components:

1. **Store** - Persistent message storage per node (SQLite-backed)
2. **Message** - A datagram with source, destination, TTL, and payload
3. **Simulator** - Event-driven engine that processes contacts and deliveries
4. **Contact** - A scheduled meeting between two nodes with bandwidth budget

## Step 2: Create a Minimal Script

Create a file `first_message.py`:

```python
#!/usr/bin/env python3
import sys
import os
import time

# Add simulator to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '../simulator'))

from dropnet.core import Message, Store, Simulator, Contact

def main():
    # Current time as simulation start
    now = time.time()

    # Create two nodes with stores
    alice_store = Store('/tmp/alice.db', 'alice', capacity=65536, dedup_capacity=256)
    bob_store = Store('/tmp/bob.db', 'bob', capacity=65536, dedup_capacity=256)

    stores = {'alice': alice_store, 'bob': bob_store}

    # Create simulator with epidemic policy (flood to all encountered nodes)
    sim = Simulator(stores, policy='epidemic', loss_seed=42, trace=True)

    # Create a message from Alice to Bob
    msg = Message(
        id='my-first-message',
        source='alice',
        destination='bob',
        created=now,
        expires=now + 3600,  # 1 hour TTL
        text='Hello Bob! This is my first DropNet message.'
    )

    # Schedule a contact: Alice meets Bob for 30 seconds at 10 KB/s
    contact = Contact(
        start=now + 5,       # Start in 5 seconds
        a='alice',
        b='bob',
        duration=30,         # 30 seconds
        rate=10000,          # 10 KB/s
        budget=50000,        # 50 KB total budget
        loss=0.0             # No packet loss
    )

    # Run simulation
    print("Running simulation...")
    counters = sim.run(messages=[msg], contacts=[contact], horizon=now + 100)

    # Check results
    print("\nResults:")
    for key, value in sorted(counters.items()):
        if value > 0:
            print(f"  {key}: {value}")

    # Check deliveries
    print("\nDeliveries:")
    for name, store in stores.items():
        deliveries = store.deliveries()
        for msg_id, delivery_time, created in deliveries:
            print(f"  {name}: {msg_id} delivered at {delivery_time:.1f}")

    # Cleanup
    alice_store.close()
    bob_store.close()
    os.remove('/tmp/alice.db')
    os.remove('/tmp/bob.db')

if __name__ == '__main__':
    main()
```

## Step 3: Run It

```bash
python first_message.py
```

## Expected Output

```
Running simulation...

Results:
  accepted_transfers: 1
  attempts: 1
  contacts: 1
  generated: 1
  local_delivery: 1
  outcome_accepted_transfers: 1
  outcome_local_delivery: 1
  offered_contact_bytes: 50000
  source_accepted_transfers: 1
  source_local_delivery: 1
  transmission_seconds: 0.008

Deliveries:
  bob: my-first-message delivered at 35.0
```

## What Happened

1. **Message created** at Alice (t=0)
2. **Contact starts** at t=5: Alice meets Bob
3. **Message transferred** during contact (takes ~8ms at 10 KB/s)
4. **Delivered to Bob** at t=35 (contact start + transfer time)
5. **Simulation ends** at t=100

## Key Concepts

| Concept | Description |
|---------|-------------|
| `Message.id` | Unique identifier (max 128 bytes UTF-8) |
| `Message.created` | Unix timestamp when message was created |
| `Message.expires` | Unix timestamp when message expires (TTL) |
| `Message.hop_limit` | Max hops before discard (default 8) |
| `Contact.budget` | Total bytes available for this contact |
| `Contact.rate` | Transfer rate in bytes/second |
| `Contact.loss` | Packet loss probability (0.0 to 1.0) |

## Try It Yourself

1. **Add a third node** (Charlie) and relay through him
2. **Add packet loss** (`loss=0.1` for 10% loss)
3. **Change policy** to `'direct'` (only deliver if destination met)
4. **Send multiple messages** and see epidemic flooding

## Next Steps

- [Tutorial 2: Custom Forwarding Policy](02_custom_policy.md) - Implement your own routing
- [Tutorial 3: Android BLE Transport](03_android_ble.md) - Run on real devices
- [Tutorial 4: Campaign Analysis](04_campaign_analysis.md) - Analyze simulation results