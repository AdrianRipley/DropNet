# Emergency Broadcast Example

One-to-many emergency alert demonstration using store-carry-forward networking. Simulates emergency alerts propagating through a mobile mesh network.

## Purpose

This example demonstrates how DropNet can be used for emergency communications where infrastructure is unavailable. It shows:

- Broadcasting alerts from a central node to all nodes in a mobile network
- Comparing different forwarding policies for broadcast scenarios
- Analyzing delivery rates and latency under realistic mobility
- Policy-specific metrics (PRoPHET probabilities, Spray-and-Wait copies, Bubble Rap communities)

## Setup

```bash
cd examples/emergency_broadcast
pip install -r requirements.txt
```

## Run

### Single Policy Demo

```bash
# Run with epidemic flooding (default)
python main.py

# Run with specific policy
python main.py --policy prophet
python main.py --policy spray_and_wait
python main.py --policy bubble_rap

# Custom network size
python main.py --nodes 20 --policy epidemic
```

### Policy Comparison

```bash
python main.py --compare
```

This runs all policies and prints a comparison table.

## Expected Output

```
=== Emergency Broadcast Demo (Policy: epidemic) ===
Nodes: 10
Broadcast messages: 9
Contacts: 48
Duration: 2 hours simulated

=== Simulation Results ===
  accepted_transfers: 34
  attempts: 52
  contacts: 48
  generated: 9
  local_delivery: 9
  outcome_accepted_transfers: 34
  outcome_local_delivery: 9
  offered_contact_bytes: 2400000
  source_accepted_transfers: 34
  source_local_delivery: 1
  transmission_seconds: 0.816

=== Delivery Analysis ===
  node-01: EMERGENCY-ALERT-001-00 delivered at 125.3s
  node-02: EMERGENCY-ALERT-001-01 delivered at 245.7s
  ...
  node-09: EMERGENCY-ALERT-001-08 delivered at 4890.2s

Total deliveries: 9/9 (100.0%)
Average delivery time: 1847.3s
Min delivery time: 125.3s
Max delivery time: 4890.2s
```

### Policy Comparison Output

```
=== SUMMARY ===
Policy                 Delivered      Attempts     Contacts   Control Bytes
----------------------------------------------------------------------
epidemic               9              52           48         0
direct                 3              12           48         0
prophet                8              31           48         12450
spray_and_wait         7              24           48         0
bubble_rap             6              18           48         0
```

## Key Concepts Demonstrated

1. **Broadcast Semantics**: Simulated by creating individual messages per destination
2. **Mobility Model**: Random pairwise contacts with configurable meeting patterns
3. **Policy Comparison**: Shows tradeoffs between delivery rate, overhead, and latency
4. **Realistic Loss**: 5% packet loss simulates challenging radio conditions

## Policies Explained

| Policy | Description | Best For |
|--------|-------------|----------|
| `epidemic` | Flood to all encountered nodes | Maximum delivery, high overhead |
| `direct` | Only forward to destination | Minimal overhead, low delivery |
| `prophet` | Probabilistic routing using encounter history | Good delivery/overhead balance |
| `spray_and_wait` | Limited copies then direct delivery | Controlled overhead |
| `bubble_rap` | Social-based forwarding with communities | Human mobility patterns |

## Configuration

Edit `config.yaml` to adjust:
- Network size and node parameters
- Emergency alert content and TTL
- Mobility patterns (contact frequency, duration, loss)
- Policy-specific parameters

## Next Steps

- See `../offline_chat/` for two-party chat with relay visualization
- See `../sensor_network/` for IoT data collection
- See `../../tutorials/02_custom_policy.md` to implement your own policy
- See `../../tutorials/04_campaign_analysis.md` for analyzing campaign results