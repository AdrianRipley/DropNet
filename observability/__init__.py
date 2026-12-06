# SPDX-License-Identifier: GPL-3.0-or-later
"""
DropNet Observability — Unified metrics, logging, tracing, and health checks.

This package provides production-grade observability for both the simulator
and Android components, with Prometheus metrics, structured JSON logging,
OpenTelemetry tracing, and health check endpoints.
"""

from .metrics import (
    Counter,
    Gauge,
    Histogram,
    MetricsRegistry,
    get_registry,
    init_metrics,
)
from .logging import (
    StructuredLogger,
    get_logger,
    init_logging,
    LoggingContext,
    CorrelationIdFilter,
)
from .tracing import (
    Tracer,
    Span,
    get_tracer,
    init_tracing,
    TraceContext,
    propagate_trace_context,
    extract_trace_context,
)
from .health import (
    HealthCheck,
    HealthStatus,
    HealthEndpoint,
    LivenessProbe,
    ReadinessProbe,
    init_health,
)

__all__ = [
    # Metrics
    "Counter",
    "Gauge",
    "Histogram",
    "MetricsRegistry",
    "get_registry",
    "init_metrics",
    # Logging
    "StructuredLogger",
    "get_logger",
    "init_logging",
    "LoggingContext",
    "CorrelationIdFilter",
    # Tracing
    "Tracer",
    "Span",
    "get_tracer",
    "init_tracing",
    "TraceContext",
    "propagate_trace_context",
    "extract_trace_context",
    # Health
    "HealthCheck",
    "HealthStatus",
    "HealthEndpoint",
    "LivenessProbe",
    "ReadinessProbe",
    "init_health",
]