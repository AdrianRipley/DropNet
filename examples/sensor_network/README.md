# Sensor Network Example

IoT sensor data collection via store-carry-forward. Simulates environmental sensors periodically sending data to a collector node via mobile relays (vehicles, drones, etc.).

## Purpose

This example demonstrates how DropNet can be used for IoT data collection in scenarios without continuous connectivity:

- Periodic sensor readings with multiple data types (temperature, humidity, pressure, battery)
- Mobile relays (tractors, drones) that collect data during passes
- Store-carry-forward delivery to a central collector
- Policy comparison for different network conditions
- Data export for analysis (JSON format ready for Pandas/Plotly)

## Setup

```bash
cd examples/sensor_network
pip install -r requirements.txt
```

## Run

### Demo Mode

```bash
python main.py
```

Runs a 2-hour simulation with 4 sensors, 2 mobile relays, and 1 collector.

### Policy Comparison

```bash
python main.py --compare
```

Compares all forwarding policies for the same scenario.

## Expected Output

```
=== Sensor Network Demo ===

Network: 4 sensors + 2 mobile relays + 1 collector
Sensors report every 3-10 minutes
Relays move between fields collecting data

--- Hour 1: Morning collection ---
📤 sensor-01 reading sent
📤 sensor-02 reading sent
📤 sensor-03 reading sent
📤 sensor-04 reading sent
🤝 Contact: sensor-01 ↔ relay-01 (60s)
🤝 Contact: relay-01 ↔ sensor-02 (60s)
🤝 Contact: relay-01 ↔ sensor-03 (60s)
🤝 Contact: relay-01 ↔ collector (120s)

=== Sensor Network Status (t=1745123400) ===
Readings sent:      4
Readings delivered: 4
Delivery rate:      100.0%
Avg latency:        180.0s (3.0 min)
Latency range:      120.0s - 240.0s
Collector queue:    0 pending

--- Hour 2: Drone collection ---
...

=== Sensor Network Status (t=1745134200) ===
Readings sent:      12
Readings delivered: 10
Delivery rate:      83.3%
Avg latency:        2145.6s (35.8 min)
Latency range:      180.0s - 5400.0s
Collector queue:    2 pending

Data exported to /tmp/sensor_network_data.json
```

### Policy Comparison Output

```
=== Policy Comparison for Sensor Network ===

--- Testing epidemic ---
  Delivery rate: 100.0%
  Avg latency:   180.0s

--- Testing direct ---
  Delivery rate: 33.3%
  Avg latency:   180.0s

--- Testing prophet ---
  Delivery rate: 83.3%
  Avg latency:   240.0s

--- Testing spray_and_wait ---
  Delivery rate: 66.7%
  Avg latency:   360.0s

--- Testing bubble_rap ---
  Delivery rate: 50.0%
  Avg latency:   540.0s

=== SUMMARY ===
Policy                 Sent       Delivered  Rate       Avg Latency
------------------------------------------------------------
epidemic               4          4          100.0%     180.0s
direct                 4          1          25.0%      180.0s
prophet                4          3          75.0%      240.0s
spray_and_wait         4          2          50.0%      360.0s
bubble_rap             4          1          25.0%      540.0s
```

## Key Concepts Demonstrated

1. **Periodic Data Generation**: Sensors create readings at configured intervals
2. **Compact Data Format**: Efficient text encoding for low-bandwidth links
3. **Mobile Relays**: Moving nodes that collect and forward data
4. **Opportunistic Contacts**: Relays meet sensors and collector on schedules
5. **Delivery Metrics**: Latency, delivery rate, queue monitoring
6. **Data Export**: JSON format for downstream analysis

## Data Format

Readings use a compact pipe-delimited format:
```
id:sensor-01|t:1745123400|temp:22.5|hum:65.2|pres:1012.3|bat:95%
```

This is ~100 bytes vs ~300 bytes for JSON.

## Exported Data

The exported JSON (`/tmp/sensor_network_data.json`) contains:
- All delivered readings (parsed into structured fields)
- Complete trace of contacts and deliveries
- Statistics summary
- Ready for Pandas analysis (see `../../examples/jupyter/campaign_analysis.ipynb`)

## Configuration

Edit `config.yaml` to adjust:
- Sensor types, locations, reporting intervals
- Relay schedules and contact parameters
- Radio conditions (loss rate, bandwidth)
- Data format and TTL

## Next Steps

- See `../../examples/jupyter/campaign_analysis.ipynb` for data analysis
- See `../../tutorials/04_campaign_analysis.md` for analysis techniques
- See `../../tutorials/03_android_ble.md` for real BLE transport