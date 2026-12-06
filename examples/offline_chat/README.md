# Offline Chat Example

Two-party chat with relay visualization demonstrating store-carry-forward for conversational messaging with intermediate relays.

## Purpose

This example shows how DropNet enables messaging between parties that never meet directly, using intermediate nodes as relays. It demonstrates:

- Conversational messaging patterns (request-response)
- Relay/store-carry-forward through intermediate nodes
- Timeline visualization of message propagation
- Delivery latency analysis
- Trace export for detailed analysis

## Setup

```bash
cd examples/offline_chat
pip install -r requirements.txt
```

## Run

### Demo Mode

```bash
python main.py
```

Runs a predefined scenario where Alice and Bob chat via Charlie (relay).

### Interactive Mode

```bash
python main.py --interactive
```

Interactive commands:
- `send <from> <to> <text>` - Send a chat message
- `contact <a> <b> <duration>` - Two nodes meet
- `advance <seconds>` - Advance simulation time
- `check` - Check for new deliveries
- `viz` - Show timeline visualization
- `stats` - Show chat statistics
- `export <file>` - Export trace JSON
- `quit` - Exit

### Different Policies

```bash
python main.py --policy prophet
python main.py --policy spray_and_wait
```

## Expected Output (Demo)

```
=== Offline Chat Demo ===

--- Scenario: Alice and Bob chat via Charlie (relay) ---

📤 alice → bob: Hey Bob! Can you hear me?
🤝 Contact: alice ↔ charlie (30s)
🤝 Contact: charlie ↔ bob (30s)
📥 DELIVERED: alice → bob (60.0s latency, path: alice → charlie → bob)
📤 bob → alice: Loud and clear! How are you?
🤝 Contact: bob ↔ charlie (30s)
🤝 Contact: charlie ↔ alice (30s)
📥 DELIVERED: bob → alice (60.0s latency, path: bob → charlie → alice)
...

CHAT TIMELINE VISUALIZATION
============================================================
[    0.0s] 📤 alice → bob: Hey Bob! Can you hear me?
[    0.0s] 🤝 alice ↔ charlie (30s)
[   30.0s] 🤝 charlie ↔ bob (30s)
[   60.0s] 📥 alice → bob ✓ (60.0s)
[   60.0s] 📤 bob → alice: Loud and clear! How are you?
[   60.0s] 🤝 bob ↔ charlie (30s)
[   90.0s] 🤝 charlie ↔ alice (30s)
[  120.0s] 📥 bob → alice ✓ (60.0s)
...

CHAT STATISTICS
============================================================
Total messages:     4
Delivered:          4
Delivery rate:      100.0%
Avg latency:        60.0s
Min latency:        60.0s
Max latency:        60.0s
Relay events:       8

Trace exported to /tmp/offline_chat_trace.json
```

## Key Concepts Demonstrated

1. **Asynchronous Messaging**: Messages stored until next contact
2. **Multi-hop Relay**: Charlie stores and forwards messages
3. **Delivery Confirmation**: Track when messages arrive
4. **Latency Measurement**: Time from send to delivery
5. **Visualization**: Timeline shows message flow

## Trace Export

The exported JSON trace contains:
- All chat messages with delivery status
- Relay/contact events
- Statistics
- Full simulator trace (if enabled)

Use this for:
- Offline analysis
- Building custom visualizations
- Debugging routing policies

## Configuration

Edit `config.yaml` to define:
- Node roles (user, relay)
- Chat scenario as a sequence of actions
- Contact defaults

## Next Steps

- See `../sensor_network/` for IoT data collection
- See `../../tutorials/01_first_message.md` for basics
- See `../../tutorials/04_campaign_analysis.md` for trace analysis