# SPDX-License-Identifier: GPL-3.0-or-later
"""
OpenTelemetry tracing for DropNet.

Provides trace context propagation, span management, and integration
with OpenTelemetry SDK for distributed tracing.
"""

from __future__ import annotations

import contextvars
import threading
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Dict, Generator, Optional, Union

# OpenTelemetry imports (optional - graceful degradation)
try:
    from opentelemetry import trace
    from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter as OTLPHTTPExporter
    from opentelemetry.exporter.prometheus import PrometheusMetricReader
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor, ConsoleSpanExporter, SimpleSpanProcessor
    from opentelemetry.trace import Span as OTELSpan
    from opentelemetry.trace import SpanContext, SpanKind, TraceFlags, TraceState
    from opentelemetry.propagate import inject, extract
    from opentelemetry.propagators.tracecontext import TraceContextTextMapPropagator
    OTEL_AVAILABLE = True
except ImportError:
    OTEL_AVAILABLE = False
    # Type stubs for when OTEL is not available
    trace = None
    TracerProvider = None
    OTELSpan = None
    SpanContext = None
    SpanKind = None
    TraceFlags = None
    TraceState = None
    Resource = None
    BatchSpanProcessor = None
    ConsoleSpanExporter = None
    SimpleSpanProcessor = None
    inject = None
    extract = None
    TraceContextTextMapPropagator = None


# Context variables for trace propagation
_current_span: contextvars.ContextVar[Optional["Span"]] = contextvars.ContextVar("current_span", default=None)
_trace_context: contextvars.ContextVar[Optional["TraceContext"]] = contextvars.ContextVar("trace_context", default=None)


@dataclass
class TraceContext:
    """Trace context for propagation across service boundaries."""
    trace_id: str
    span_id: str
    trace_flags: int = 1  # sampled
    trace_state: Optional[str] = None

    def to_headers(self) -> Dict[str, str]:
        """Convert to W3C tracecontext headers."""
        headers = {
            "traceparent": f"00-{self.trace_id}-{self.span_id}-{self.trace_flags:02x}",
        }
        if self.trace_state:
            headers["tracestate"] = self.trace_state
        return headers

    @classmethod
    def from_headers(cls, headers: Dict[str, str]) -> Optional["TraceContext"]:
        """Extract trace context from headers."""
        traceparent = headers.get("traceparent") or headers.get("Traceparent")
        if not traceparent:
            return None

        parts = traceparent.split("-")
        if len(parts) != 4:
            return None

        version, trace_id, span_id, flags = parts
        if version != "00":
            return None

        trace_state = headers.get("tracestate") or headers.get("Tracestate")
        return cls(
            trace_id=trace_id,
            span_id=span_id,
            trace_flags=int(flags, 16),
            trace_state=trace_state,
        )


class Span:
    """
    DropNet span abstraction (works with or without OpenTelemetry).
    """

    def __init__(
        self,
        name: str,
        trace_context: Optional[TraceContext] = None,
        parent: Optional["Span"] = None,
        kind: str = "INTERNAL",
        attributes: Optional[Dict[str, Any]] = None,
    ):
        self.name = name
        self.trace_context = trace_context or TraceContext(
            trace_id=uuid.uuid4().hex,
            span_id=uuid.uuid4().hex[:16],
        )
        self.parent = parent
        self.kind = kind
        self.attributes = attributes or {}
        self.start_time = None
        self.end_time = None
        self.status = "OK"
        self.status_message = ""
        self._otel_span: Optional[Any] = None
        self._lock = threading.Lock()

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        if exc_type:
            self.set_status("ERROR", str(exc_val))
        self.end()
        return False

    def start(self) -> None:
        """Start the span."""
        import time
        self.start_time = time.time()
        _current_span.set(self)
        _trace_context.set(self.trace_context)

        # Start OpenTelemetry span if available
        if OTEL_AVAILABLE and trace:
            tracer = trace.get_tracer("dropnet")
            self._otel_span = tracer.start_span(
                self.name,
                kind=getattr(SpanKind, self.kind, SpanKind.INTERNAL),
                attributes=self.attributes,
            )
            self._otel_span.__enter__()

    def end(self) -> None:
        """End the span."""
        import time
        self.end_time = time.time()
        _current_span.set(self.parent)
        if self.parent:
            _trace_context.set(self.parent.trace_context)
        else:
            _trace_context.set(None)

        # End OpenTelemetry span
        if self._otel_span:
            self._otel_span.__exit__(None, None, None)

    def set_attribute(self, key: str, value: Any) -> None:
        """Set span attribute."""
        with self._lock:
            self.attributes[key] = value
            if self._otel_span:
                self._otel_span.set_attribute(key, value)

    def set_attributes(self, attributes: Dict[str, Any]) -> None:
        """Set multiple span attributes."""
        with self._lock:
            self.attributes.update(attributes)
            if self._otel_span:
                for key, value in attributes.items():
                    self._otel_span.set_attribute(key, value)

    def add_event(self, name: str, attributes: Optional[Dict[str, Any]] = None) -> None:
        """Add span event."""
        if self._otel_span:
            self._otel_span.add_event(name, attributes or {})

    def set_status(self, status: str, message: str = "") -> None:
        """Set span status."""
        with self._lock:
            self.status = status
            self.status_message = message
            if self._otel_span:
                from opentelemetry.trace import Status, StatusCode
                self._otel_span.set_status(Status(StatusCode.ERROR if status == "ERROR" else StatusCode.OK, message))

    def record_exception(self, exception: Exception) -> None:
        """Record exception in span."""
        self.set_status("ERROR", str(exception))
        if self._otel_span:
            self._otel_span.record_exception(exception)

    def get_trace_context(self) -> TraceContext:
        """Get trace context for propagation."""
        return self.trace_context

    @property
    def duration_ms(self) -> Optional[float]:
        """Get span duration in milliseconds."""
        if self.start_time and self.end_time:
            return (self.end_time - self.start_time) * 1000
        return None


class Tracer:
    """
    DropNet tracer for creating spans.
    """

    def __init__(self, service_name: str = "dropnet"):
        self.service_name = service_name
        self._lock = threading.Lock()

    def start_span(
        self,
        name: str,
        parent: Optional[Span] = None,
        kind: str = "INTERNAL",
        attributes: Optional[Dict[str, Any]] = None,
        trace_context: Optional[TraceContext] = None,
    ) -> Span:
        """Start a new span."""
        # Determine trace context
        if trace_context:
            # Use provided trace context, create child span ID
            span_context = TraceContext(
                trace_id=trace_context.trace_id,
                span_id=uuid.uuid4().hex[:16],
                trace_flags=trace_context.trace_flags,
                trace_state=trace_context.trace_state,
            )
        elif parent:
            # Child of parent span
            span_context = TraceContext(
                trace_id=parent.trace_context.trace_id,
                span_id=uuid.uuid4().hex[:16],
                trace_flags=parent.trace_context.trace_flags,
                trace_state=parent.trace_context.trace_state,
            )
        else:
            # Check for existing trace context in contextvars
            existing = _trace_context.get()
            if existing:
                span_context = TraceContext(
                    trace_id=existing.trace_id,
                    span_id=uuid.uuid4().hex[:16],
                    trace_flags=existing.trace_flags,
                    trace_state=existing.trace_state,
                )
            else:
                # New trace
                span_context = None

        span = Span(
            name=name,
            trace_context=span_context,
            parent=parent,
            kind=kind,
            attributes=attributes,
        )
        return span

    @contextmanager
    def span(
        self,
        name: str,
        parent: Optional[Span] = None,
        kind: str = "INTERNAL",
        attributes: Optional[Dict[str, Any]] = None,
    ) -> Generator[Span, None, None]:
        """Context manager for span."""
        span = self.start_span(name, parent, kind, attributes)
        try:
            yield span
        finally:
            span.end()


# Global tracer instance
_global_tracer: Optional[Tracer] = None
_tracer_lock = threading.Lock()


def get_tracer(service_name: str = "dropnet") -> Tracer:
    """Get or create global tracer."""
    global _global_tracer
    with _tracer_lock:
        if _global_tracer is None:
            _global_tracer = Tracer(service_name)
        return _global_tracer


def init_tracing(
    service_name: str = "dropnet",
    exporter: str = "console",
    endpoint: Optional[str] = None,
    sample_rate: float = 1.0,
) -> None:
    """
    Initialize OpenTelemetry tracing.

    Args:
        service_name: Service name for resource
        exporter: Exporter type ("console", "otlp-grpc", "otlp-http", "none")
        endpoint: OTLP endpoint (required for OTLP exporters)
        sample_rate: Sampling rate (0.0 to 1.0)
    """
    if not OTEL_AVAILABLE:
        return

    # Create resource
    resource = Resource.create({
        "service.name": service_name,
        "service.version": "0.4.0",
    })

    # Create tracer provider
    provider = TracerProvider(resource=resource)

    # Configure sampler
    from opentelemetry.sdk.trace.sampling import TraceIdRatioBased
    provider._sampler = TraceIdRatioBased(sample_rate)

    # Configure exporter
    if exporter == "console":
        provider.add_span_processor(SimpleSpanProcessor(ConsoleSpanExporter()))
    elif exporter == "otlp-grpc":
        if not endpoint:
            raise ValueError("OTLP gRPC endpoint required")
        otlp_exporter = OTLPSpanExporter(endpoint=endpoint, insecure=True)
        provider.add_span_processor(BatchSpanProcessor(otlp_exporter))
    elif exporter == "otlp-http":
        if not endpoint:
            raise ValueError("OTLP HTTP endpoint required")
        otlp_exporter = OTLPHTTPExporter(endpoint=endpoint)
        provider.add_span_processor(BatchSpanProcessor(otlp_exporter))
    elif exporter != "none":
        raise ValueError(f"Unknown exporter: {exporter}")

    # Set global tracer provider
    trace.set_tracer_provider(provider)


def get_current_span() -> Optional[Span]:
    """Get currently active span."""
    return _current_span.get()


def get_current_trace_context() -> Optional[TraceContext]:
    """Get current trace context."""
    return _trace_context.get()


@contextmanager
def trace_context(context: TraceContext) -> Generator[None, None, None]:
    """Context manager to set trace context."""
    token = _trace_context.set(context)
    try:
        yield
    finally:
        _trace_context.reset(token)


def propagate_trace_context(carrier: Dict[str, str]) -> Dict[str, str]:
    """
    Inject trace context into carrier (headers, metadata, etc.).

    Args:
        carrier: Dictionary to inject headers into

    Returns:
        Updated carrier with trace context headers
    """
    span = get_current_span()
    if span:
        headers = span.get_trace_context().to_headers()
        carrier.update(headers)
    return carrier


def extract_trace_context(carrier: Dict[str, str]) -> Optional[TraceContext]:
    """
    Extract trace context from carrier.

    Args:
        carrier: Dictionary containing trace context headers

    Returns:
        TraceContext if found, None otherwise
    """
    return TraceContext.from_headers(carrier)


def create_span_from_context(
    name: str,
    carrier: Dict[str, str],
    kind: str = "SERVER",
    attributes: Optional[Dict[str, Any]] = None,
) -> Span:
    """
    Create a span from incoming trace context (for server-side).

    Args:
        name: Span name
        carrier: Carrier with trace context headers
        kind: Span kind (SERVER, CONSUMER, etc.)
        attributes: Initial attributes

    Returns:
        New span with extracted trace context
    """
    trace_context = extract_trace_context(carrier)
    tracer = get_tracer()
    return tracer.start_span(name, kind=kind, attributes=attributes, trace_context=trace_context)


# Decorator for automatic tracing
def traced(name: Optional[str] = None, kind: str = "INTERNAL", attributes: Optional[Dict[str, Any]] = None):
    """Decorator to automatically trace a function."""
    def decorator(func):
        import functools

        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            span_name = name or f"{func.__module__}.{func.__qualname__}"
            tracer = get_tracer()
            with tracer.span(span_name, kind=kind, attributes=attributes) as span:
                try:
                    result = func(*args, **kwargs)
                    return result
                except Exception as e:
                    span.record_exception(e)
                    raise
        return wrapper
    return decorator


# Async version
def traced_async(name: Optional[str] = None, kind: str = "INTERNAL", attributes: Optional[Dict[str, Any]] = None):
    """Decorator to automatically trace an async function."""
    def decorator(func):
        import functools

        @functools.wraps(func)
        async def wrapper(*args, **kwargs):
            span_name = name or f"{func.__module__}.{func.__qualname__}"
            tracer = get_tracer()
            with tracer.span(span_name, kind=kind, attributes=attributes) as span:
                try:
                    result = await func(*args, **kwargs)
                    return result
                except Exception as e:
                    span.record_exception(e)
                    raise
        return wrapper
    return decorator