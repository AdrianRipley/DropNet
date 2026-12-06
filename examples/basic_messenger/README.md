# Basic Messenger Example

A minimal CLI messenger demonstrating store-carry-forward messaging using the DropNet simulator core.

## Purpose

This example shows the simplest way to use DropNet's simulator to send messages between nodes that meet opportunistically. It demonstrates:

- Creating nodes with persistent stores
- Sending messages with TTL (time-to-live)
- Scheduling contacts between nodes
- Running simulations with different forwarding policies
- Viewing delivery results

## Setup

```bash
cd examples/basic_messenger
pip install -r requirements.txt
```

## Run

### Demo Mode (non-interactive)

```bash
python main.py
```

This runs a pre-configured simulation with 3 nodes (alice, bob, charlie) exchanging messages over 3 contacts.

### Interactive Mode

```bash
python main.py --interactive
```

This starts an interactive session where you can:
- `send <from> <to> <text>` - Send a message
- `contact <a> <b> <duration>` - Schedule a contact between nodes
- `run` - Advance simulation time
- `quit` - Exit

### Using Configuration File

```bash
python main.py --config config.yaml
```

## Expected Output

```
=== DropNet Basic Messenger Demo ===
Nodes: ['alice', 'bob', 'charlie']
Messages: 3
Contacts: 3

=== Simulation Results ===
  accepted_transfers: 2
  attempts: 3
  budget_rejected: 0
  completed_transfers: 3
  contacts: 3
  generated: 3
  local_delivery: 3
  outcome_accepted_transfers: 2
  outcome_local_delivery: 3
  offered_contact_bytes: 150000
  source_accepted_transfers: 2
  source_local_delivery: 1
  transmission_seconds: 0.024
  ttl_rejected: 0

=== Deliveries ===
  alice: 2 deliveries
    msg-002 delivered at 35.0 (created 10.0)
    msg-003 delivered at 75.0 (created 20.0)
  bob: 1 deliveries
    msg-001 delivered at 35.0 (created 0.0)
  charlie: 0 deliveries
```

## Key Concepts Demonstrated

1. **Store**: Each node has a bounded SQLite-backed store for messages
2. **Message**: Messages have source, destination, TTL, hop limit, and text payload
3. **Contact**: Nodes exchange messages when they meet (with bandwidth budget)
4. **Policy**: The `epidemic` policy forwards to all encountered nodes
5. **Simulation**: Deterministic event-driven simulation with reproducible results

## Next Steps

- Try different policies: `--policy prophet`, `--policy spray_and_wait`
- Add packet loss: `--loss 0.1` in contacts
- Experiment with larger networks and more complex contact patterns
- See `../emergency_broadcast/` for one-to-many messaging
- See `../offline_chat/` for two-party chat with relay visualization