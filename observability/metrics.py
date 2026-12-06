# SPDX-License-Identifier: GPL-3.0-or-later
"""
Prometheus metrics implementation for DropNet.

Provides counters, histograms, and gauges with thread-safe operations
and Prometheus exposition format support.
"""

from __future__ import annotations

import threading
import time
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Union

from prometheus_client import (
    CollectorRegistry,
    Counter as PromCounter,
    Gauge as PromGauge,
    Histogram as PromHistogram,
    generate_latest,
    CONTENT_TYPE_LATEST,
)
from prometheus_client.core import Metric as PromMetric


@dataclass
class MetricLabels:
    """Immutable metric labels."""
    values: Dict[str, str] = field(default_factory=dict)

    def __hash__(self):
        return hash(tuple(sorted(self.values.items())))

    def __eq__(self, other):
        if not isinstance(other, MetricLabels):
            return False
        return self.values == other.values


class Counter:
    """Thread-safe counter metric."""

    def __init__(self, name: str, documentation: str, labels: Optional[List[str]] = None):
        self._name = name
        self._documentation = documentation
        self._label_names = labels or []
        self._lock = threading.Lock()
        self._values: Dict[MetricLabels, float] = defaultdict(float)

    def inc(self, value: float = 1.0, **labels: str) -> None:
        """Increment the counter."""
        if value < 0:
            raise ValueError("Counter cannot be decremented")
        label_obj = MetricLabels(labels)
        with self._lock:
            self._values[label_obj] += value

    def get(self, **labels: str) -> float:
        """Get current counter value."""
        label_obj = MetricLabels(labels)
        with self._lock:
            return self._values.get(label_obj, 0.0)

    def _to_prometheus(self, registry: CollectorRegistry) -> PromCounter:
        """Convert to Prometheus counter."""
        prom_counter = PromCounter(
            self._name,
            self._documentation,
            labelnames=self._label_names,
            registry=registry,
        )
        with self._lock:
            for label_obj, value in self._values.items():
                if label_obj.values:
                    prom_counter.labels(**label_obj.values).inc(value)
                else:
                    prom_counter.inc(value)
        return prom_counter


class Gauge:
    """Thread-safe gauge metric."""

    def __init__(self, name: str, documentation: str, labels: Optional[List[str]] = None):
        self._name = name
        self._documentation = documentation
        self._label_names = labels or []
        self._lock = threading.Lock()
        self._values: Dict[MetricLabels, float] = {}

    def set(self, value: float, **labels: str) -> None:
        """Set gauge value."""
        label_obj = MetricLabels(labels)
        with self._lock:
            self._values[label_obj] = value

    def inc(self, value: float = 1.0, **labels: str) -> None:
        """Increment gauge value."""
        label_obj = MetricLabels(labels)
        with self._lock:
            self._values[label_obj] = self._values.get(label_obj, 0.0) + value

    def dec(self, value: float = 1.0, **labels: str) -> None:
        """Decrement gauge value."""
        label_obj = MetricLabels(labels)
        with self._lock:
            self._values[label_obj] = self._values.get(label_obj, 0.0) - value

    def get(self, **labels: str) -> float:
        """Get current gauge value."""
        label_obj = MetricLabels(labels)
        with self._lock:
            return self._values.get(label_obj, 0.0)

    def _to_prometheus(self, registry: CollectorRegistry) -> PromGauge:
        """Convert to Prometheus gauge."""
        prom_gauge = PromGauge(
            self._name,
            self._documentation,
            labelnames=self._label_names,
            registry=registry,
        )
        with self._lock:
            for label_obj, value in self._values.items():
                if label_obj.values:
                    prom_gauge.labels(**label_obj.values).set(value)
                else:
                    prom_gauge.set(value)
        return prom_gauge


class Histogram:
    """Thread-safe histogram metric with configurable buckets."""

    DEFAULT_BUCKETS = (
        0.005, 0.01, 0.025, 0.05, 0.075, 0.1, 0.25, 0.5, 0.75, 1.0,
        2.5, 5.0, 7.5, 10.0, 25.0, 50.0, 75.0, 100.0, 250.0, 500.0, 750.0, 1000.0,
        float("inf")
    )

    def __init__(
        self,
        name: str,
        documentation: str,
        labels: Optional[List[str]] = None,
        buckets: Optional[List[float]] = None,
    ):
        self._name = name
        self._documentation = documentation
        self._label_names = labels or []
        self._buckets = buckets or self.DEFAULT_BUCKETS
        self._lock = threading.Lock()
        self._values: Dict[MetricLabels, List[float]] = defaultdict(list)

    def observe(self, value: float, **labels: str) -> None:
        """Record an observation."""
        if value < 0:
            raise ValueError("Histogram observations must be non-negative")
        label_obj = MetricLabels(labels)
        with self._lock:
            self._values[label_obj].append(value)

    def get_count(self, **labels: str) -> int:
        """Get observation count."""
        label_obj = MetricLabels(labels)
        with self._lock:
            return len(self._values.get(label_obj, []))

    def get_sum(self, **labels: str) -> float:
        """Get sum of observations."""
        label_obj = MetricLabels(labels)
        with self._lock:
            return sum(self._values.get(label_obj, []))

    def _to_prometheus(self, registry: CollectorRegistry) -> PromHistogram:
        """Convert to Prometheus histogram."""
        prom_histogram = PromHistogram(
            self._name,
            self._documentation,
            labelnames=self._label_names,
            buckets=self._buckets,
            registry=registry,
        )
        with self._lock:
            for label_obj, values in self._values.items():
                for value in values:
                    if label_obj.values:
                        prom_histogram.labels(**label_obj.values).observe(value)
                    else:
                        prom_histogram.observe(value)
        return prom_histogram


class MetricsRegistry:
    """
    Central registry for all metrics.

    Thread-safe collection and Prometheus exposition.
    """

    def __init__(self, namespace: str = "dropnet", subsystem: str = ""):
        self._namespace = namespace
        self._subsystem = subsystem
        self._lock = threading.Lock()
        self._counters: Dict[str, Counter] = {}
        self._gauges: Dict[str, Gauge] = {}
        self._histograms: Dict[str, Histogram] = {}
        self._prometheus_registry = CollectorRegistry()
        self._built = False

    def _prefix(self, name: str) -> str:
        """Apply namespace and subsystem prefixes."""
        parts = [self._namespace]
        if self._subsystem:
            parts.append(self._subsystem)
        parts.append(name)
        return "_".join(parts)

    def counter(
        self,
        name: str,
        documentation: str,
        labels: Optional[List[str]] = None,
    ) -> Counter:
        """Create or get a counter."""
        prefixed = self._prefix(name)
        with self._lock:
            if prefixed not in self._counters:
                self._counters[prefixed] = Counter(prefixed, documentation, labels)
                self._built = False
            return self._counters[prefixed]

    def gauge(
        self,
        name: str,
        documentation: str,
        labels: Optional[List[str]] = None,
    ) -> Gauge:
        """Create or get a gauge."""
        prefixed = self._prefix(name)
        with self._lock:
            if prefixed not in self._gauges:
                self._gauges[prefixed] = Gauge(prefixed, documentation, labels)
                self._built = False
            return self._gauges[prefixed]

    def histogram(
        self,
        name: str,
        documentation: str,
        labels: Optional[List[str]] = None,
        buckets: Optional[List[float]] = None,
    ) -> Histogram:
        """Create or get a histogram."""
        prefixed = self._prefix(name)
        with self._lock:
            if prefixed not in self._histograms:
                self._histograms[prefixed] = Histogram(
                    prefixed, documentation, labels, buckets
                )
                self._built = False
            return self._histograms[prefixed]

    def build_prometheus(self) -> CollectorRegistry:
        """Build Prometheus registry with all metrics."""
        with self._lock:
            if self._built:
                return self._prometheus_registry

            # Clear existing registry
            self._prometheus_registry = CollectorRegistry()

            # Convert all metrics
            for counter in self._counters.values():
                counter._to_prometheus(self._prometheus_registry)
            for gauge in self._gauges.values():
                gauge._to_prometheus(self._prometheus_registry)
            for histogram in self._histograms.values():
                histogram._to_prometheus(self._prometheus_registry)

            self._built = True
            return self._prometheus_registry

    def export_prometheus(self) -> bytes:
        """Export metrics in Prometheus text format."""
        registry = self.build_prometheus()
        return generate_latest(registry)

    def get_content_type(self) -> str:
        """Get Prometheus content type."""
        return CONTENT_TYPE_LATEST

    def reset(self) -> None:
        """Reset all metrics."""
        with self._lock:
            for counter in self._counters.values():
                with counter._lock:
                    counter._values.clear()
            for gauge in self._gauges.values():
                with gauge._lock:
                    gauge._values.clear()
            for histogram in self._histograms.values():
                with histogram._lock:
                    histogram._values.clear()
            self._built = False


# Global registry instance
_global_registry: Optional[MetricsRegistry] = None
_registry_lock = threading.Lock()


def get_registry(namespace: str = "dropnet", subsystem: str = "") -> MetricsRegistry:
    """Get or create global metrics registry."""
    global _global_registry
    with _registry_lock:
        if _global_registry is None:
            _global_registry = MetricsRegistry(namespace, subsystem)
        return _global_registry


def init_metrics(namespace: str = "dropnet", subsystem: str = "") -> MetricsRegistry:
    """Initialize global metrics registry."""
    global _global_registry
    with _registry_lock:
        _global_registry = MetricsRegistry(namespace, subsystem)
    return _global_registry


# Pre-defined metric creators for common DropNet metrics
def create_simulator_metrics(registry: MetricsRegistry) -> Dict[str, Union[Counter, Gauge, Histogram]]:
    """Create standard simulator metrics."""
    return {
        "messages_generated": registry.counter(
            "messages_generated_total",
            "Total messages generated",
            ["policy"],
        ),
        "messages_delivered": registry.counter(
            "messages_delivered_total",
            "Total messages delivered",
            ["policy", "hops"],
        ),
        "messages_dropped": registry.counter(
            "messages_dropped_total",
            "Total messages dropped",
            ["policy", "reason"],
        ),
        "contacts_total": registry.counter(
            "contacts_total",
            "Total contact opportunities",
            ["policy"],
        ),
        "contacts_busy": registry.counter(
            "contacts_busy_total",
            "Contacts declined due to busy nodes",
            ["policy"],
        ),
        "delivery_latency": registry.histogram(
            "delivery_latency_seconds",
            "Message delivery latency",
            ["policy"],
            buckets=[0.1, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0, 120.0, 300.0, float("inf")],
        ),
        "delivery_rate": registry.gauge(
            "delivery_rate",
            "Current delivery rate (delivered/generated)",
            ["policy"],
        ),
        "active_messages": registry.gauge(
            "active_messages",
            "Currently active messages in system",
            ["policy"],
        ),
        "storage_used_bytes": registry.gauge(
            "storage_used_bytes",
            "Storage used in bytes",
            ["node"],
        ),
        "contact_budget_bytes": registry.histogram(
            "contact_budget_bytes",
            "Contact budget in bytes",
            ["policy"],
        ),
    }


def create_android_metrics(registry: MetricsRegistry) -> Dict[str, Union[Counter, Gauge, Histogram]]:
    """Create standard Android metrics."""
    return {
        "ble_connections": registry.counter(
            "ble_connections_total",
            "Total BLE connections",
            ["role"],
        ),
        "ble_connection_failures": registry.counter(
            "ble_connection_failures_total",
            "Total BLE connection failures",
            ["reason"],
        ),
        "messages_sent": registry.counter(
            "messages_sent_total",
            "Total messages sent",
            [],
        ),
        "messages_received": registry.counter(
            "messages_received_total",
            "Total messages received",
            [],
        ),
        "message_size_bytes": registry.histogram(
            "message_size_bytes",
            "Message size in bytes",
            [],
            buckets=[16, 32, 64, 128, 256, 512, 1024, float("inf")],
        ),
        "battery_level": registry.gauge(
            "battery_level_percent",
            "Device battery level",
            [],
        ),
        "network_type": registry.gauge(
            "network_type",
            "Current network type (0=none, 1=wifi, 2=cellular, 3=ble)",
            [],
        ),
        "app_crashes": registry.counter(
            "app_crashes_total",
            "Total application crashes",
            ["type"],
        ),
        "sqlite_size_bytes": registry.gauge(
            "sqlite_size_bytes",
            "SQLite database size in bytes",
            [],
        ),
    }