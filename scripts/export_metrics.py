#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""
DropNet Metrics Exporter

Exports metrics to Prometheus Pushgateway or file-based exposition.
Supports both simulator and Android metrics.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional, Any

import requests
from prometheus_client import CollectorRegistry, generate_latest, push_to_gateway
from prometheus_client.core import GaugeMetricFamily, CounterMetricFamily, HistogramMetricFamily

# Add observability to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from observability.metrics import MetricsRegistry, get_registry, init_metrics


class MetricsExporter:
    """Export metrics to various backends."""

    def __init__(
        self,
        pushgateway_url: Optional[str] = None,
        output_file: Optional[str] = None,
        job_name: str = "dropnet",
        instance: Optional[str] = None,
    ):
        self.pushgateway_url = pushgateway_url
        self.output_file = output_file
        self.job_name = job_name
        self.instance = instance or f"{os.uname().nodename}:{os.getpid()}"
        self.registry = CollectorRegistry()

    def add_metrics_from_dict(self, metrics: Dict[str, Any], prefix: str = "") -> None:
        """Add metrics from a dictionary (e.g., parsed JSON)."""
        for key, value in metrics.items():
            full_key = f"{prefix}{key}" if prefix else key

            if isinstance(value, (int, float)):
                # Simple gauge
                gauge = GaugeMetricFamily(full_key, f"Exported metric {full_key}", labels={})
                gauge.add_metric([], float(value))
                self.registry.register(gauge)
            elif isinstance(value, dict):
                # Nested metrics - recurse
                self.add_metrics_from_dict(value, f"{full_key}_")
            elif isinstance(value, list) and value and isinstance(value[0], (int, float)):
                # Histogram-like data
                hist = HistogramMetricFamily(full_key, f"Exported histogram {full_key}", labels={})
                for v in value:
                    hist.add_metric([], float(v))
                self.registry.register(hist)

    def add_metrics_from_file(self, file_path: Path, prefix: str = "") -> bool:
        """Load metrics from a JSON file."""
        try:
            with open(file_path) as f:
                data = json.load(f)
            self.add_metrics_from_dict(data, prefix)
            return True
        except Exception as e:
            print(f"Error loading {file_path}: {e}", file=sys.stderr)
            return False

    def add_metrics_from_directory(self, dir_path: Path, prefix: str = "") -> int:
        """Load all JSON metric files from a directory."""
        count = 0
        for file_path in dir_path.glob("*.json"):
            if self.add_metrics_from_file(file_path, prefix):
                count += 1
        return count

    def add_simulator_run_metrics(self, run_dir: Path) -> int:
        """Add metrics from a simulator run directory."""
        count = 0
        for file_path in run_dir.glob("*_metrics.json"):
            # Extract run_id from filename
            run_id = file_path.stem.replace("_metrics", "")
            if self.add_metrics_from_file(file_path, f"dropnet_simulator_run_{run_id}_"):
                count += 1
        return count

    def add_campaign_metrics(self, campaign_file: Path) -> bool:
        """Add aggregated campaign metrics."""
        try:
            with open(campaign_file) as f:
                data = json.load(f)

            # Add campaign-level metrics
            campaign_id = data.get("campaign_id", "unknown")
            prefix = f"dropnet_campaign_{campaign_id}_"

            # Add scalar metrics
            for key in ["total_runs", "successful_runs", "failed_runs",
                       "total_bytes_transferred", "total_cpu_time_ms",
                       "peak_memory_mb", "total_sqlite_size_mb", "total_duration_ms"]:
                if key in data:
                    gauge = GaugeMetricFamily(
                        f"{prefix}{key}",
                        f"Campaign {key}",
                        labels={}
                    )
                    gauge.add_metric([], float(data[key]))
                    self.registry.register(gauge)

            # Add policy-specific metrics
            for policy, value in data.get("avg_delivery_rate", {}).items():
                gauge = GaugeMetricFamily(
                    f"{prefix}avg_delivery_rate",
                    "Average delivery rate by policy",
                    labels=["policy"]
                )
                gauge.add_metric([policy], float(value))
                self.registry.register(gauge)

            for policy, value in data.get("avg_latency_ms", {}).items():
                gauge = GaugeMetricFamily(
                    f"{prefix}avg_latency_ms",
                    "Average latency by policy",
                    labels=["policy"]
                )
                gauge.add_metric([policy], float(value))
                self.registry.register(gauge)

            for policy, value in data.get("avg_messages_delivered", {}).items():
                gauge = GaugeMetricFamily(
                    f"{prefix}avg_messages_delivered",
                    "Average messages delivered by policy",
                    labels=["policy"]
                )
                gauge.add_metric([policy], float(value))
                self.registry.register(gauge)

            return True
        except Exception as e:
            print(f"Error loading campaign metrics: {e}", file=sys.stderr)
            return False

    def add_android_metrics(self, metrics_text: str) -> bool:
        """Parse and add Android metrics from Prometheus text format."""
        try:
            # Simple parser for Prometheus text format
            for line in metrics_text.strip().split('\n'):
                line = line.strip()
                if not line or line.startswith('#'):
                    continue

                # Parse metric line: metric_name{labels} value
                if '{' in line:
                    name_part, rest = line.split('{', 1)
                    labels_part, value_str = rest.split('}', 1)
                    value = float(value_str.strip())

                    # Parse labels
                    labels = {}
                    for label in labels_part.split(','):
                        if '=' in label:
                            k, v = label.split('=', 1)
                            labels[k.strip()] = v.strip().strip('"')
                else:
                    name_part, value_str = line.rsplit(' ', 1)
                    value = float(value_str.strip())
                    labels = {}

                # Register as gauge
                gauge = GaugeMetricFamily(name_part, f"Android metric {name_part}", labels=list(labels.keys()))
                gauge.add_metric(list(labels.values()), value)
                self.registry.register(gauge)

            return True
        except Exception as e:
            print(f"Error parsing Android metrics: {e}", file=sys.stderr)
            return False

    def export_to_pushgateway(self) -> bool:
        """Push metrics to Prometheus Pushgateway."""
        if not self.pushgateway_url:
            print("No pushgateway URL configured", file=sys.stderr)
            return False

        try:
            push_to_gateway(
                self.pushgateway_url,
                job=self.job_name,
                registry=self.registry,
                grouping_key={"instance": self.instance}
            )
            print(f"Pushed metrics to {self.pushgateway_url}")
            return True
        except Exception as e:
            print(f"Failed to push to pushgateway: {e}", file=sys.stderr)
            return False

    def export_to_file(self) -> bool:
        """Write metrics to file in Prometheus format."""
        if not self.output_file:
            print("No output file configured", file=sys.stderr)
            return False

        try:
            output = generate_latest(self.registry)
            Path(self.output_file).write_bytes(output)
            print(f"Wrote metrics to {self.output_file}")
            return True
        except Exception as e:
            print(f"Failed to write metrics file: {e}", file=sys.stderr)
            return False

    def export_to_stdout(self) -> None:
        """Print metrics to stdout in Prometheus format."""
        output = generate_latest(self.registry)
        sys.stdout.buffer.write(output)


def main():
    parser = argparse.ArgumentParser(description="DropNet Metrics Exporter")
    parser.add_argument("--pushgateway", help="Prometheus Pushgateway URL")
    parser.add_argument("--output", help="Output file path")
    parser.add_argument("--job", default="dropnet", help="Job name for Pushgateway")
    parser.add_argument("--instance", help="Instance label")
    parser.add_argument("--simulator-dir", help="Simulator output directory")
    parser.add_argument("--campaign-file", help="Campaign metrics JSON file")
    parser.add_argument("--android-metrics", help="Android metrics file (Prometheus text format)")
    parser.add_argument("--stdout", action="store_true", help="Output to stdout")

    args = parser.parse_args()

    if not any([args.pushgateway, args.output, args.stdout]):
        print("Error: At least one output method required (--pushgateway, --output, or --stdout)")
        return 1

    exporter = MetricsExporter(
        pushgateway_url=args.pushgateway,
        output_file=args.output,
        job_name=args.job,
        instance=args.instance,
    )

    success = True

    # Load simulator run metrics
    if args.simulator_dir:
        sim_dir = Path(args.simulator_dir)
        if sim_dir.exists():
            count = exporter.add_simulator_run_metrics(sim_dir)
            print(f"Loaded {count} simulator run metric files")

    # Load campaign metrics
    if args.campaign_file:
        campaign_file = Path(args.campaign_file)
        if campaign_file.exists():
            if exporter.add_campaign_metrics(campaign_file):
                print(f"Loaded campaign metrics from {campaign_file}")

    # Load Android metrics
    if args.android_metrics:
        android_file = Path(args.android_metrics)
        if android_file.exists():
            metrics_text = android_file.read_text()
            if exporter.add_android_metrics(metrics_text):
                print(f"Loaded Android metrics from {android_file}")

    # Export
    if args.pushgateway:
        success &= exporter.export_to_pushgateway()

    if args.output:
        success &= exporter.export_to_file()

    if args.stdout:
        exporter.export_to_stdout()

    return 0 if success else 1


if __name__ == "__main__":
    sys.exit(main())