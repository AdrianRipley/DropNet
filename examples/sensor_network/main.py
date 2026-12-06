#!/usr/bin/env python3
"""
Sensor Network Example

IoT sensor data collection via store-carry-forward.
Simulates environmental sensors periodically sending data to a collector node
via mobile relays (vehicles, drones, etc.).
"""
import argparse
import sys
import os
import time
import random
import json
from dataclasses import dataclass, asdict
from typing import List, Dict, Optional

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '../../simulator'))

from dropnet.core import Message, Store, Simulator, Contact


@dataclass
class SensorReading:
    """A single sensor reading."""
    sensor_id: str
    timestamp: float
    temperature: Optional[float] = None
    humidity: Optional[float] = None
    pressure: Optional[float] = None
    battery: Optional[float] = None
    signal_strength: Optional[float] = None

    def to_text(self) -> str:
        """Convert to compact text format."""
        parts = [f"id:{self.sensor_id}", f"t:{self.timestamp:.0f}"]
        if self.temperature is not None:
            parts.append(f"temp:{self.temperature:.1f}")
        if self.humidity is not None:
            parts.append(f"hum:{self.humidity:.1f}")
        if self.pressure is not None:
            parts.append(f"pres:{self.pressure:.1f}")
        if self.battery is not None:
            parts.append(f"bat:{self.battery:.0f}%")
        if self.signal_strength is not None:
            parts.append(f"sig:{self.signal_strength:.0f}dBm")
        return "|".join(parts)

    @classmethod
    def from_text(cls, text: str) -> 'SensorReading':
        """Parse from text format."""
        parts = text.split("|")
        data = {}
        for part in parts:
            if ":" in part:
                k, v = part.split(":", 1)
                data[k] = v
        return cls(
            sensor_id=data.get("id", "unknown"),
            timestamp=float(data.get("t", 0)),
            temperature=float(data["temp"]) if "temp" in data else None,
            humidity=float(data["hum"]) if "hum" in data else None,
            pressure=float(data["pres"]) if "pres" in data else None,
            battery=float(data["bat"].rstrip("%")) if "bat" in data else None,
            signal_strength=float(data["sig"].rstrip("dBm")) if "sig" in data else None
        )


@dataclass
class SensorNode:
    """Configuration for a sensor node."""
    id: str
    location: str
    interval: float  # seconds between readings
    sensors: List[str]  # e.g., ['temperature', 'humidity', 'pressure']
    mobile: bool = False  # True for mobile relays


class SensorNetwork:
    """Manages a sensor network simulation."""

    def __init__(self, policy='epidemic', seed=42):
        self.policy = policy
        self.seed = seed
        self.stores: Dict[str, Store] = {}
        self.sim: Optional[Simulator] = None
        self.sensor_nodes: Dict[str, SensorNode] = {}
        self.collector_node: Optional[str] = None
        self.readings_sent = 0
        self.readings_delivered = 0
        self.delivery_times: List[float] = []
        self.now = time.time()
        self.trace_events: List[Dict] = []

    def setup_network(self, sensor_nodes: List[SensorNode], collector: str):
        """Create network with sensors and collector."""
        self.sensor_nodes = {n.id: n for n in sensor_nodes}
        self.collector_node = collector

        all_nodes = [n.id for n in sensor_nodes] + [collector]

        for name in all_nodes:
            # Sensors need less storage, collector needs more
            capacity = 65536 if name == collector else 32768
            dedup = 512 if name == collector else 256
            self.stores[name] = Store(f'/tmp/dropnet_sensor_{name}.db', name,
                                       capacity=capacity, dedup_capacity=dedup)

        self.sim = Simulator(self.stores, policy=self.policy, loss_seed=self.seed, trace=True)

    def generate_reading(self, sensor: SensorNode) -> SensorReading:
        """Generate a simulated sensor reading."""
        reading = SensorReading(
            sensor_id=sensor.id,
            timestamp=self.now
        )

        # Simulate realistic values
        if 'temperature' in sensor.sensors:
            # Daily temperature cycle + noise
            hour = (self.now / 3600) % 24
            base_temp = 20 + 5 * (1 - abs(hour - 12) / 12)  # Peak at noon
            reading.temperature = round(base_temp + random.uniform(-2, 2), 1)

        if 'humidity' in sensor.sensors:
            # Inverse correlation with temperature
            reading.humidity = round(60 - (reading.temperature - 20) * 2 + random.uniform(-5, 5), 1)
            reading.humidity = max(0, min(100, reading.humidity))

        if 'pressure' in sensor.sensors:
            # Atmospheric pressure around 1013 hPa
            reading.pressure = round(1013 + random.uniform(-10, 10), 1)

        if 'battery' in sensor.sensors:
            # Slow battery drain
            reading.battery = round(max(0, 100 - (self.now / 86400) * 5), 1)

        if 'signal' in sensor.sensors:
            reading.signal_strength = round(-50 + random.uniform(-20, 20), 1)

        return reading

    def send_sensor_reading(self, sensor_id: str):
        """Queue a sensor reading for delivery to collector."""
        sensor = self.sensor_nodes.get(sensor_id)
        if not sensor:
            return

        reading = self.generate_reading(sensor)
        text = reading.to_text()

        self.readings_sent += 1
        msg_id = f"sensor-{sensor_id}-{self.readings_sent:05d}"

        sim_msg = Message(
            id=msg_id,
            source=sensor_id,
            destination=self.collector_node,
            created=self.now,
            expires=self.now + 86400,  # 24 hour TTL
            text=text,
            hop_limit=10
        )

        self.sim.run(messages=[sim_msg], contacts=[], horizon=self.now)

        self.trace_events.append({
            'type': 'reading_sent',
            'time': self.now,
            'sensor': sensor_id,
            'msg_id': msg_id,
            'reading': asdict(reading)
        })

    def add_contact(self, a: str, b: str, duration: float, rate: int = 5000, budget: int = 20000, loss: float = 0.1):
        """Add a contact between two nodes."""
        contact = Contact(
            start=self.now,
            a=a, b=b,
            duration=duration,
            rate=rate,
            budget=budget,
            loss=loss
        )
        self.sim.run(messages=[], contacts=[contact], horizon=self.now + duration)

        self.trace_events.append({
            'type': 'contact',
            'time': self.now,
            'nodes': [a, b],
            'duration': duration,
            'rate': rate,
            'budget': budget,
            'loss': loss
        })

        self.now += duration
        self.check_deliveries()

    def advance_time(self, seconds: float):
        """Advance time and generate periodic readings."""
        steps = int(seconds / 60)  # Check every minute
        for _ in range(steps):
            self.now += 60
            # Generate readings from all sensors
            for sensor in self.sensor_nodes.values():
                if not sensor.mobile and self.now % sensor.interval < 60:
                    self.send_sensor_reading(sensor.id)
            self.sim.run(messages=[], contacts=[], horizon=self.now)
            self.check_deliveries()

        # Remaining time
        remainder = seconds % 60
        if remainder > 0:
            self.now += remainder
            self.sim.run(messages=[], contacts=[], horizon=self.now)
            self.check_deliveries()

    def check_deliveries(self):
        """Check for new deliveries at collector."""
        if not self.collector_node:
            return

        store = self.stores[self.collector_node]
        deliveries = store.deliveries()

        for msg_id, delivery_time, created in deliveries:
            # Check if we already counted this
            already_counted = any(e.get('msg_id') == msg_id for e in self.trace_events if e['type'] == 'delivery')
            if not already_counted:
                self.readings_delivered += 1
                latency = delivery_time - created
                self.delivery_times.append(latency)

                # Parse reading
                try:
                    # Find the message in queue to get text
                    for msg in store.messages(self.now):
                        if msg.id == msg_id:
                            reading = SensorReading.from_text(msg.text)
                            break
                    else:
                        reading = None
                except:
                    reading = None

                self.trace_events.append({
                    'type': 'delivery',
                    'time': delivery_time,
                    'msg_id': msg_id,
                    'latency': latency,
                    'reading': asdict(reading) if reading else None
                })

    def get_stats(self) -> Dict:
        """Get network statistics."""
        delivery_rate = self.readings_delivered / self.readings_sent if self.readings_sent > 0 else 0

        return {
            'readings_sent': self.readings_sent,
            'readings_delivered': self.readings_delivered,
            'delivery_rate': delivery_rate,
            'avg_latency': sum(self.delivery_times) / len(self.delivery_times) if self.delivery_times else 0,
            'min_latency': min(self.delivery_times) if self.delivery_times else 0,
            'max_latency': max(self.delivery_times) if self.delivery_times else 0,
            'collector_queue_size': len(self.stores[self.collector_node].messages(self.now)) if self.collector_node else 0
        }

    def print_status(self):
        """Print current network status."""
        stats = self.get_stats()
        print(f"\n=== Sensor Network Status (t={self.now:.0f}) ===")
        print(f"Readings sent:      {stats['readings_sent']}")
        print(f"Readings delivered: {stats['readings_delivered']}")
        print(f"Delivery rate:      {stats['delivery_rate']*100:.1f}%")
        if stats['delivery_rate'] > 0:
            print(f"Avg latency:        {stats['avg_latency']:.1f}s ({stats['avg_latency']/60:.1f} min)")
            print(f"Latency range:      {stats['min_latency']:.1f}s - {stats['max_latency']:.1f}s")
        print(f"Collector queue:    {stats['collector_queue_size']} pending")

    def export_data(self, filepath: str):
        """Export collected data for analysis."""
        # Get all delivered readings from collector
        readings = []
        if self.collector_node:
            store = self.stores[self.collector_node]
            for msg in store.messages(self.now):
                try:
                    reading = SensorReading.from_text(msg.text)
                    readings.append(asdict(reading))
                except:
                    pass

        data = {
            'config': {
                'policy': self.policy,
                'seed': self.seed,
                'collector': self.collector_node,
                'sensors': {k: asdict(v) for k, v in self.sensor_nodes.items()}
            },
            'stats': self.get_stats(),
            'readings': readings,
            'trace': self.trace_events
        }

        with open(filepath, 'w') as f:
            json.dump(data, f, indent=2)
        print(f"\nData exported to {filepath}")

    def cleanup(self):
        """Clean up temporary databases."""
        for store in self.stores.values():
            store.close()
            db_file = f'/tmp/dropnet_sensor_{store.node}.db'
            if os.path.exists(db_file):
                os.remove(db_file)


def run_demo():
    """Run a predefined sensor network demo."""
    print("=== Sensor Network Demo ===\n")

    # Define sensors
    sensors = [
        SensorNode("sensor-01", "Field A", 300, ['temperature', 'humidity', 'pressure', 'battery']),
        SensorNode("sensor-02", "Field B", 300, ['temperature', 'humidity', 'pressure', 'battery']),
        SensorNode("sensor-03", "Greenhouse", 180, ['temperature', 'humidity', 'pressure']),
        SensorNode("sensor-04", "Weather Station", 600, ['temperature', 'humidity', 'pressure', 'signal']),
        SensorNode("relay-01", "Tractor", 0, [], mobile=True),
        SensorNode("relay-02", "Drone", 0, [], mobile=True),
    ]

    collector = "collector"

    network = SensorNetwork(policy='epidemic', seed=42)
    network.setup_network(sensors, collector)

    print("Network: 4 sensors + 2 mobile relays + 1 collector")
    print("Sensors report every 3-10 minutes")
    print("Relays move between fields collecting data\n")

    # Simulate 2 hours of operation
    print("--- Hour 1: Morning collection ---")

    # Initial readings
    for sensor in sensors:
        if not sensor.mobile:
            network.send_sensor_reading(sensor.id)

    # Morning: tractor visits fields
    network.add_contact('sensor-01', 'relay-01', 60)   # Tractor at Field A
    network.add_contact('relay-01', 'sensor-02', 60)   # Tractor to Field B
    network.add_contact('relay-01', 'sensor-03', 60)   # Tractor to Greenhouse
    network.add_contact('relay-01', 'collector', 120)  # Tractor returns to base

    network.print_status()

    # More time passes, sensors generate more readings
    network.advance_time(1800)  # 30 minutes

    print("\n--- Hour 2: Drone collection ---")
    # Drone does aerial pickup
    network.add_contact('sensor-04', 'relay-02', 60)   # Drone at Weather Station
    network.add_contact('relay-02', 'collector', 60)   # Drone to collector

    network.advance_time(1800)  # 30 minutes

    # Tractor does second round
    network.add_contact('sensor-01', 'relay-01', 60)
    network.add_contact('relay-01', 'sensor-02', 60)
    network.add_contact('relay-01', 'collector', 120)

    network.advance_time(3600)  # 1 hour

    network.print_status()

    # Export data
    network.export_data('/tmp/sensor_network_data.json')

    network.cleanup()


def run_comparison():
    """Compare policies for sensor network."""
    policies = ['epidemic', 'direct', 'prophet', 'spray_and_wait', 'bubble_rap']
    results = {}

    sensors = [
        SensorNode("sensor-01", "Field A", 300, ['temperature', 'humidity']),
        SensorNode("sensor-02", "Field B", 300, ['temperature', 'humidity']),
        SensorNode("relay-01", "Tractor", 0, [], mobile=True),
    ]
    collector = "collector"

    print("=== Policy Comparison for Sensor Network ===\n")

    for policy in policies:
        print(f"\n--- Testing {policy} ---")
        network = SensorNetwork(policy=policy, seed=42)
        network.setup_network(sensors, collector)

        # Same scenario for each policy
        for s in sensors:
            if not s.mobile:
                network.send_sensor_reading(s.id)

        network.add_contact('sensor-01', 'relay-01', 60)
        network.add_contact('relay-01', 'sensor-02', 60)
        network.add_contact('relay-01', 'collector', 120)

        network.advance_time(3600)

        stats = network.get_stats()
        results[policy] = stats
        network.cleanup()

        print(f"  Delivery rate: {stats['delivery_rate']*100:.1f}%")
        print(f"  Avg latency:   {stats['avg_latency']:.1f}s")

    print("\n\n=== SUMMARY ===")
    print(f"{'Policy':<20} {'Sent':<8} {'Delivered':<10} {'Rate':<8} {'Avg Latency':<12}")
    print("-" * 60)
    for policy in policies:
        s = results[policy]
        print(f"{policy:<20} {s['readings_sent']:<8} {s['readings_delivered']:<10} "
              f"{s['delivery_rate']*100:<7.1f}% {s['avg_latency']:<11.1f}s")


def main():
    parser = argparse.ArgumentParser(description='DropNet Sensor Network')
    parser.add_argument('--policy', '-p', default='epidemic',
                        choices=['epidemic', 'direct', 'inventory', 'compact',
                                 'prophet', 'spray_and_wait', 'bubble_rap'],
                        help='Forwarding policy')
    parser.add_argument('--compare', '-c', action='store_true', help='Compare all policies')
    args = parser.parse_args()

    if args.compare:
        run_comparison()
    else:
        run_demo()


if __name__ == '__main__':
    main()