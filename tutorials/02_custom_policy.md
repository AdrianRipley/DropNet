# Tutorial 2: Implement a Custom Forwarding Policy

Learn how to implement and test custom forwarding policies in the DropNet simulator.

## Prerequisites

- Completed [Tutorial 1: First Message](01_first_message.md)
- Understanding of Python classes and inheritance

## Policy Interface

The simulator uses a string-based policy selector, but you can extend it by adding new policies to the `Simulator` class. The policy determines which messages are forwarded during a contact.

## Built-in Policies

| Policy | Description |
|--------|-------------|
| `epidemic` | Forward to all encountered nodes (flooding) |
| `direct` | Only forward if receiver is destination |
| `inventory` | Exchange inventory vectors, skip known messages |
| `compact` | Bloom filter summary exchange |
| `prophet` | Probabilistic routing using encounter history |
| `spray_and_wait` | Limited copies then wait for destination |
| `bubble_rap` | Social-based with community detection |

## Implementing a Custom Policy

### Option 1: Subclass Simulator (Recommended)

Create `my_policy.py`:

```python
#!/usr/bin/env python3
"""
Custom Policy Example: Geographic Forwarding

Forward messages only to nodes that are geographically closer to the destination.
This simulates nodes with GPS that can make location-based decisions.
"""
import sys
import os
import math
import random
from dataclasses import dataclass
from typing import Dict, Tuple, Optional

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '../simulator'))

from dropnet.core import Message, Store, Simulator, Contact


@dataclass
class NodeLocation:
    """Geographic location of a node."""
    node: str
    lat: float
    lon: float

    def distance_to(self, other: 'NodeLocation') -> float:
        """Haversine distance in kilometers."""
        R = 6371  # Earth radius
        lat1, lon1 = math.radians(self.lat), math.radians(self.lon)
        lat2, lon2 = math.radians(other.lat), math.radians(other.lon)
        dlat = lat2 - lat1
        dlon = lon2 - lon1
        a = math.sin(dlat/2)**2 + math.cos(lat1)*math.cos(lat2)*math.sin(dlon/2)**2
        return 2 * R * math.asin(math.sqrt(a))


class GeographicSimulator(Simulator):
    """Simulator with geographic forwarding policy."""

    def __init__(self, stores, locations: Dict[str, NodeLocation], policy='geographic', **kwargs):
        # Initialize parent with a base policy
        super().__init__(stores, policy='epidemic', **kwargs)
        self.locations = locations
        self.custom_policy = policy

    def start_contact(self, contact, horizon):
        """Override contact handling for geographic policy."""
        if self.custom_policy != 'geographic':
            return super().start_contact(contact, horizon)

        self.counters['contacts'] += 1
        self.counters['offered_contact_bytes'] += contact.budget

        if contact.a in self.busy or contact.b in self.busy:
            self.counters['busy_contacts'] += 1
            return

        # Get locations
        loc_a = self.locations.get(contact.a)
        loc_b = self.locations.get(contact.b)

        if not loc_a or not loc_b:
            # Fallback to epidemic if no location data
            return super().start_contact(contact, horizon)

        # Build candidates with geographic filtering
        candidates = []
        for sender, receiver in ((contact.a, contact.b), (contact.b, contact.a)):
            sender_loc = self.locations[sender]
            receiver_loc = self.locations[receiver]

            for message in self.stores[sender].messages(self.now):
                # Find destination location
                dest_loc = self.locations.get(message.destination)
                if not dest_loc:
                    continue

                # Geographic forwarding: only forward if receiver is closer to destination
                sender_dist = sender_loc.distance_to(dest_loc)
                receiver_dist = receiver_loc.distance_to(dest_loc)

                if receiver_dist < sender_dist:
                    candidates.append((sender, receiver, message))
                    self.log('geo_forward', id=message.id, sender=sender, receiver=receiver,
                             sender_dist=sender_dist, receiver_dist=receiver_dist)
                else:
                    self.counters['geo_suppressed'] += 1
                    self.log('geo_suppress', id=message.id, sender=sender, receiver=receiver,
                             sender_dist=sender_dist, receiver_dist=receiver_dist)

        self.busy.update((contact.a, contact.b))
        state = dict(contact=contact, end=contact.start + contact.duration,
                     remaining=contact.budget, candidates=iter(candidates))
        self.log('contact', a=contact.a, b=contact.b, budget=contact.budget)
        self.advance(state)


def run_geographic_demo():
    """Run a geographic forwarding demo."""
    now = time.time()

    # Define node locations (approximate)
    locations = {
        'node-a': NodeLocation('node-a', 37.7749, -122.4194),  # San Francisco
        'node-b': NodeLocation('node-b', 37.3382, -121.8863),  # San Jose
        'node-c': NodeLocation('node-c', 37.8044, -122.2711),  # Oakland
        'node-d': NodeLocation('node-d', 38.5816, -121.4944),  # Sacramento
    }

    # Create stores
    stores = {}
    for name in locations:
        stores[name] = Store(f'/tmp/geo_{name}.db', name, capacity=65536, dedup_capacity=256)

    # Create custom simulator
    sim = GeographicSimulator(stores, locations, policy='geographic', loss_seed=42, trace=True)

    # Message from SF to Sacramento
    msg = Message(
        id='geo-msg-001',
        source='node-a',
        destination='node-d',
        created=now,
        expires=now + 3600,
        text='Geographic routing test'
    )

    # Contacts: SF <-> Oakland, Oakland <-> San Jose, San Jose <-> Sacramento
    contacts = [
        Contact(now + 5, 'node-a', 'node-c', 30, 10000, 50000, 0.0),  # SF <-> Oakland
        Contact(now + 40, 'node-c', 'node-b', 30, 10000, 50000, 0.0), # Oakland <-> San Jose
        Contact(now + 75, 'node-b', 'node-d', 30, 10000, 50000, 0.0), # San Jose <-> Sacramento
        Contact(now + 10, 'node-a', 'node-b', 30, 10000, 50000, 0.0), # SF <-> San Jose (wrong direction)
    ]

    print("=== Geographic Forwarding Demo ===")
    print("Nodes: SF -> Oakland -> San Jose -> Sacramento")
    print("Message: SF to Sacramento")
    print()

    counters = sim.run(messages=[msg], contacts=contacts, horizon=now + 200)

    print("Results:")
    for key, value in sorted(counters.items()):
        if value > 0:
            print(f"  {key}: {value}")

    # Check deliveries
    print("\nDeliveries:")
    for name, store in stores.items():
        deliveries = store.deliveries()
        for msg_id, delivery_time, created in deliveries:
            print(f"  {name}: {msg_id} at {delivery_time:.1f}")

    # Cleanup
    for store in stores.values():
        store.close()
        db_file = f'/tmp/geo_{store.node}.db'
        if os.path.exists(db_file):
            os.remove(db_file)


if __name__ == '__main__':
    run_geographic_demo()
```

### Option 2: Add Policy to Simulator Class

For deeper integration, add your policy directly to `simulator/dropnet/core.py`:

```python
# In Simulator.__init__, add your policy to the allowed list:
if policy not in ('epidemic', 'direct', 'inventory', 'compact', 'prophet',
                  'spray_and_wait', 'bubble_rap', 'my_custom_policy'):
    raise ValueError('unknown policy')

# In Simulator.start_contact, add your policy handler:
elif self.policy == 'my_custom_policy':
    self.start_my_custom_policy(state)

def start_my_custom_policy(self, state):
    """Your custom forwarding logic here."""
    # Filter candidates based on your criteria
    filtered = []
    for sender, receiver, message in state['candidates']:
        if self.should_forward(sender, receiver, message):
            filtered.append((sender, receiver, message))
        else:
            self.counters['custom_suppressed'] += 1
    state['candidates'] = iter(filtered)
    self.advance(state)

def should_forward(self, sender, receiver, message):
    """Your forwarding decision logic."""
    # Example: only forward if receiver has higher "score" for destination
    return True  # Replace with your logic
```

## Testing Your Policy

Create a test script:

```python
#!/usr/bin/env python3
"""Test custom policy against built-in policies."""
import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '../simulator'))

from dropnet.core import Message, Store, Simulator, Contact
import time

def test_policy(policy_name, **kwargs):
    """Test a single policy."""
    now = time.time()
    stores = {f'node-{i}': Store(f'/tmp/test_{i}.db', f'node-{i}')
              for i in range(5)}

    sim = Simulator(stores, policy=policy_name, loss_seed=42, **kwargs)

    msg = Message('test-msg', 'node-0', 'node-4', now, now+3600, 'test')

    # Chain: 0-1-2-3-4
    contacts = [Contact(now + i*30, f'node-{i}', f'node-{i+1}', 30, 10000, 50000, 0.0)
                for i in range(4)]

    counters = sim.run(messages=[msg], contacts=contacts, horizon=now+200)
    delivered = counters.get('local_delivery', 0) + counters.get('accepted_transfers', 0)

    # Cleanup
    for s in stores.values():
        s.close()
        os.remove(f'/tmp/test_{s.node}.db')

    return delivered, counters


if __name__ == '__main__':
    policies = ['epidemic', 'direct', 'prophet', 'spray_and_wait', 'bubble_rap']

    print(f"{'Policy':<20} {'Delivered':<10} {'Attempts':<10} {'Overhead':<10}")
    print("-" * 50)

    for p in policies:
        delivered, counters = test_policy(p)
        attempts = counters.get('attempts', 0)
        overhead = counters.get('control_bytes', 0)
        print(f"{p:<20} {delivered:<10} {attempts:<10} {overhead:<10}")
```

## Policy Design Guidelines

1. **State Management**: Store policy state in `self` (e.g., `self._my_policy_state`)
2. **Determinism**: Use `self.rng` for reproducible randomness
3. **Metrics**: Increment `self.counters['your_metric']` for tracking
4. **Trace**: Use `self.log('event_name', **fields)` for debugging
5. **Performance**: Keep forwarding decisions O(1) per message

## Common Patterns

| Pattern | Use Case |
|---------|----------|
| Encounter history | PRoPHET-style probabilistic routing |
| Social metrics | Bubble Rap community-based |
| Copy counting | Spray-and-Wait limited replication |
| Bloom filters | Compact summary exchange |
| Geographic | Location-aware forwarding |
| Energy-aware | Battery-conscious forwarding |

## Next Steps

- [Tutorial 3: Android BLE Transport](03_android_ble.md) - Deploy to real devices
- [Tutorial 4: Campaign Analysis](04_campaign_analysis.md) - Analyze results statistically
- See `../examples/` for more policy usage examples