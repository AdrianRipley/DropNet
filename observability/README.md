# SPDX-License-Identifier: GPL-3.0-or-later
# DropNet Observability

Production-grade observability for DropNet simulator and Android components.

## Overview

This package provides:

- **Metrics** (`metrics.py`): Prometheus-compatible counters, gauges, histograms
- **Logging** (`logging.py`): Structured JSON logging with correlation IDs
- **Tracing** (`tracing.py`): OpenTelemetry trace context propagation
- **Health** (`health.py`): Kubernetes-compatible liveness/readiness probes

## Quick Start

### Python (Simulator)

```python
from observability import (
    init_metrics, init_logging, init_tracing, init_health,
    get_logger, get_tracer, get_registry
)

# Initialize all observability components
init_metrics(namespace="dropnet", subsystem="simulator")
init_logging(level=logging.INFO, format_json=True)
init_tracing(service_name="dropnet-simulator", exporter="console")
health = init_health(port=8080)

# Get logger with structured context
logger = get_logger("dropnet.simulator")

# Use in simulation runs
with tracer.span("simulation_run", attributes={"policy": "epidemic"}) as span:
    logger.info("Starting simulation", policy="epidemic", nodes=10)
    # ... run simulation ...
    logger.info("Simulation complete", delivery_rate=0.85)

# Export Prometheus metrics
metrics = get_registry()
print(metrics.export_prometheus().decode())
```

### Android (Kotlin)

```kotlin
// In Application.onCreate()
Observability.initialize(this, "http://pushgateway:9091/metrics/job/dropnet")
Observability.setupCrashHandler()

// Record metrics
Observability.incrementCounter("messages_sent_total")
Observability.setGauge("battery_level_percent", 85.0)
Observability.observeHistogram("message_size_bytes", 256.0)
Observability.recordTiming("ble_transfer", 150)

// Structured logging
Observability.info("Message sent", mapOf("destination" to "abc-123", "size" to 256))

// Scoped logger with bound context
val logger = Observability.withContext(mapOf("component" to "ble"))
logger.info("Connection established", mapOf("peer" to "def-456"))

// Start metrics HTTP server for Prometheus scraping
Observability.startMetricsServer(9090)
```

## Metrics

### Counter
```python
counter = registry.counter("messages_total", "Total messages", ["policy"])
counter.inc(labels={"policy": "epidemic"})
```

### Gauge
```python
gauge = registry.gauge("active_connections", "Active connections")
gauge.set(42)
gauge.inc()
gauge.dec()
```

### Histogram
```python
histogram = registry.histogram("latency_seconds", "Latency", buckets=[0.1, 0.5, 1.0, 5.0])
histogram.observe(0.25)
```

### Pre-defined Metrics
```python
from observability.metrics import create_simulator_metrics, create_android_metrics

sim_metrics = create_simulator_metrics(registry)
android_metrics = create_android_metrics(registry)
```

## Logging

### Structured Logging
```python
logger = get_logger("dropnet.component")

# With context manager
with logger.context(correlation_id="abc123", operation="transfer"):
    logger.info("Transfer started", peer="node-1")
    logger.info("Transfer complete", bytes=1024)

# Bound logger
bound = logger.bind(component="ble", version="1.0")
bound.info("BLE scan started")
```

### Correlation IDs
```python
from observability.logging import set_correlation_id, get_correlation_id

set_correlation_id("my-correlation-id")
# All subsequent logs will include this correlation ID
```

## Tracing

### Manual Spans
```python
from observability.tracing import get_tracer

tracer = get_tracer()

with tracer.span("operation_name", kind="SERVER", attributes={"key": "value"}) as span:
    span.set_attribute("additional", "data")
    span.add_event("checkpoint", {"step": 1})
    # ... do work ...
```

### Decorators
```python
from observability.tracing import traced, traced_async

@traced("my_operation", kind="INTERNAL")
def my_function():
    return "result"

@traced_async("async_operation")
async def my_async_function():
    return await something()
```

### Context Propagation
```python
# Client side: inject trace context into headers
headers = {}
propagate_trace_context(headers)
# Send headers with request

# Server side: extract trace context from headers
trace_context = extract_trace_context(incoming_headers)
span = create_span_from_context("handle_request", incoming_headers)
```

## Health Checks

### Liveness Probe (process health)
```python
from observability.health import LivenessProbe, ProcessHealthCheck

liveness = LivenessProbe()
liveness.add_check(ProcessHealthCheck("process"))
result = liveness.execute()
```

### Readiness Probe (dependencies)
```python
from observability.health import ReadinessProbe, DatabaseHealthCheck, DiskSpaceHealthCheck

readiness = ReadinessProbe()
readiness.add_check(DatabaseHealthCheck("/data/dropnet.sqlite"))
readiness.add_check(DiskSpaceHealthCheck(".", warning_percent=80, critical_percent=95))
result = readiness.execute()
```

### HTTP Health Endpoint
```python
from observability.health import HealthEndpoint, create_simulator_health

health = create_simulator_health("/data/dropnet.sqlite")
health.start()  # Starts HTTP server on port 8080
# GET /health/live  -> liveness
# GET /health/ready -> readiness
# GET /health       -> combined
health.stop()
```

## Deployment

### Docker Compose
```bash
docker-compose -f docker-compose.observability.yaml up -d
```

This starts:
- Prometheus (port 9090)
- Pushgateway (port 9091)
- Grafana (port 3000)
- Jaeger (port 16686)
- Loki (port 3100)
- DropNet Simulator (port 8080/9090)

### Kubernetes
```bash
kubectl apply -f k8s/deployment.yaml
```

Includes:
- Deployment with liveness/readiness probes
- Service for metrics scraping
- PersistentVolume for data
- ConfigMap for configuration
- RBAC for service account

### Grafana Dashboards
Pre-built dashboards in `grafana/dashboards/`:
- `dropnet-simulator.json` - Campaign metrics
- `dropnet-android.json` - Device metrics
- `dropnet-comparison.json` - Policy comparison

Import via Grafana UI or provision automatically with datasources config.

## Metrics Export

### Pushgateway (Batch Jobs)
```bash
python scripts/export_metrics.py \
    --pushgateway http://pushgateway:9091 \
    --simulator-dir ./simulator/outputs \
    --campaign-file ./simulator/outputs/campaign_metrics.json
```

### File Export
```bash
python scripts/export_metrics.py \
    --output /tmp/metrics.prom \
    --simulator-dir ./simulator/outputs
```

### HTTP Scraping
The simulator and Android components expose `/metrics` endpoint for Prometheus scraping.

## Alerting Rules

Prometheus alerting rules in `prometheus/rules/dropnet-alerts.yml`:
- Delivery rate thresholds
- Latency percentiles
- Message drop rates
- Battery/network/memory (Android)
- Infrastructure (disk, CPU, memory)

## Configuration

Environment variables:
- `DROP_METRICS_NAMESPACE` - Metrics namespace (default: "dropnet")
- `DROP_METRICS_SUBSYSTEM` - Metrics subsystem (default: "")
- `DROP_PUSHGATEWAY_URL` - Pushgateway URL for batch export
- `DROP_HEALTH_PORT` - Health endpoint port (default: 8080)
- `OTEL_EXPORTER_OTLP_ENDPOINT` - OTLP endpoint for tracing

## Requirements

Python:
- prometheus-client >= 0.19
- opentelemetry-api >= 1.20
- opentelemetry-sdk >= 1.20
- opentelemetry-exporter-otlp >= 1.20
- psutil >= 5.9

Android:
- Gson (for JSON serialization)
- AndroidX Lifecycle (for ProcessLifecycleOwner)
- Min SDK 26 (Android 8.0)

## License

GPL-3.0-or-later