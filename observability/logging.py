# SPDX-License-Identifier: GPL-3.0-or-later
"""
Structured JSON logging for DropNet.

Provides correlation IDs, context propagation, and structured output
compatible with log aggregation systems (ELK, Loki, etc.).
"""

from __future__ import annotations

import json
import logging
import sys
import threading
import time
import uuid
from contextvars import ContextVar
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from typing import Any, Dict, Optional, Union
from logging import LogRecord


# Context variables for correlation ID and structured context
_correlation_id: ContextVar[Optional[str]] = ContextVar("correlation_id", default=None)
_structured_context: ContextVar[Dict[str, Any]] = ContextVar("structured_context", default_factory=dict)


@dataclass
class LoggingContext:
    """Structured logging context that can be attached to log records."""
    correlation_id: Optional[str] = None
    trace_id: Optional[str] = None
    span_id: Optional[str] = None
    service: str = "dropnet"
    component: Optional[str] = None
    operation: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary, excluding None values."""
        result = {}
        for key, value in asdict(self).items():
            if value is not None:
                if isinstance(value, dict) and not value:
                    continue
                result[key] = value
        return result


class CorrelationIdFilter(logging.Filter):
    """Logging filter that injects correlation ID and context into records."""

    def __init__(self, service_name: str = "dropnet"):
        super().__init__()
        self.service_name = service_name

    def filter(self, record: LogRecord) -> bool:
        # Get correlation ID from context
        correlation_id = _correlation_id.get()
        if correlation_id:
            record.correlation_id = correlation_id
        else:
            # Generate new correlation ID if not present
            correlation_id = str(uuid.uuid4())[:8]
            record.correlation_id = correlation_id
            _correlation_id.set(correlation_id)

        # Get structured context
        context = _structured_context.get()
        if context:
            for key, value in context.items():
                setattr(record, key, value)

        # Add service name
        record.service = self.service_name

        # Add timestamp in ISO format
        record.timestamp = datetime.now(timezone.utc).isoformat()

        return True


class StructuredFormatter(logging.Formatter):
    """JSON formatter for structured logging."""

    def __init__(self, include_extra: bool = True):
        super().__init__()
        self.include_extra = include_extra

    def format(self, record: LogRecord) -> str:
        # Base log structure
        log_entry = {
            "timestamp": getattr(record, "timestamp", datetime.now(timezone.utc).isoformat()),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "service": getattr(record, "service", "dropnet"),
            "correlation_id": getattr(record, "correlation_id", None),
        }

        # Add trace context if available
        if hasattr(record, "trace_id"):
            log_entry["trace_id"] = record.trace_id
        if hasattr(record, "span_id"):
            log_entry["span_id"] = record.span_id

        # Add component and operation
        if hasattr(record, "component"):
            log_entry["component"] = record.component
        if hasattr(record, "operation"):
            log_entry["operation"] = record.operation

        # Add exception info
        if record.exc_info:
            log_entry["exception"] = self.formatException(record.exc_info)

        # Add extra fields
        if self.include_extra:
            extra_fields = {}
            for key, value in record.__dict__.items():
                if key not in {
                    "name", "msg", "args", "created", "filename", "funcName",
                    "levelname", "levelno", "lineno", "module", "msecs",
                    "message", "msg", "name", "pathname", "process",
                    "processName", "relativeCreated", "thread", "threadName",
                    "exc_info", "exc_text", "stack_info", "timestamp",
                    "level", "logger", "service", "correlation_id",
                    "trace_id", "span_id", "component", "operation"
                }:
                    extra_fields[key] = value
            if extra_fields:
                log_entry["extra"] = extra_fields

        return json.dumps(log_entry, ensure_ascii=False, default=str)


class StructuredLogger:
    """
    Structured logger with context management.

    Usage:
        logger = StructuredLogger("dropnet.simulator")
        with logger.context(correlation_id="abc123", component="simulator"):
            logger.info("Starting simulation", policy="epidemic", nodes=10)
    """

    def __init__(self, name: str, level: int = logging.INFO):
        self._logger = logging.getLogger(name)
        self._logger.setLevel(level)
        self._context_stack: list[Dict[str, Any]] = []

    def _log(self, level: int, message: str, **kwargs: Any) -> None:
        """Log with structured context."""
        # Merge context from stack
        extra = {}
        for ctx in self._context_stack:
            extra.update(ctx)
        extra.update(kwargs)

        self._logger.log(level, message, extra=extra)

    def debug(self, message: str, **kwargs: Any) -> None:
        self._log(logging.DEBUG, message, **kwargs)

    def info(self, message: str, **kwargs: Any) -> None:
        self._log(logging.INFO, message, **kwargs)

    def warning(self, message: str, **kwargs: Any) -> None:
        self._log(logging.WARNING, message, **kwargs)

    def error(self, message: str, **kwargs: Any) -> None:
        self._log(logging.ERROR, message, **kwargs)

    def critical(self, message: str, **kwargs: Any) -> None:
        self._log(logging.CRITICAL, message, **kwargs)

    def exception(self, message: str, **kwargs: Any) -> None:
        self._log(logging.ERROR, message, **kwargs)

    def context(self, **kwargs: Any) -> "ContextManager":
        """Create a context manager for structured logging context."""
        return ContextManager(self, kwargs)

    def bind(self, **kwargs: Any) -> "BoundLogger":
        """Create a bound logger with fixed context."""
        return BoundLogger(self, kwargs)


class ContextManager:
    """Context manager for structured logging context."""

    def __init__(self, logger: StructuredLogger, context: Dict[str, Any]):
        self._logger = logger
        self._context = context
        self._token = None

    def __enter__(self):
        self._logger._context_stack.append(self._context)
        # Also set contextvars for cross-thread propagation
        self._token = _structured_context.set(
            {**_structured_context.get(), **self._context}
        )
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self._logger._context_stack.pop()
        _structured_context.reset(self._token)


class BoundLogger:
    """Logger with bound context."""

    def __init__(self, logger: StructuredLogger, context: Dict[str, Any]):
        self._logger = logger
        self._context = context

    def _log(self, level: int, message: str, **kwargs: Any) -> None:
        merged = {**self._context, **kwargs}
        self._logger._log(level, message, **merged)

    def debug(self, message: str, **kwargs: Any) -> None:
        self._log(logging.DEBUG, message, **kwargs)

    def info(self, message: str, **kwargs: Any) -> None:
        self._log(logging.INFO, message, **kwargs)

    def warning(self, message: str, **kwargs: Any) -> None:
        self._log(logging.WARNING, message, **kwargs)

    def error(self, message: str, **kwargs: Any) -> None:
        self._log(logging.ERROR, message, **kwargs)

    def critical(self, message: str, **kwargs: Any) -> None:
        self._log(logging.CRITICAL, message, **kwargs)

    def exception(self, message: str, **kwargs: Any) -> None:
        self._log(logging.ERROR, message, **kwargs)

    def context(self, **kwargs: Any) -> ContextManager:
        return self._logger.context(**{**self._context, **kwargs})


def get_logger(name: str, level: int = logging.INFO) -> StructuredLogger:
    """Get or create a structured logger."""
    return StructuredLogger(name, level)


def init_logging(
    level: int = logging.INFO,
    format_json: bool = True,
    service_name: str = "dropnet",
    output_stream: Any = sys.stdout,
) -> None:
    """Initialize global logging configuration."""
    # Clear existing handlers
    root_logger = logging.getLogger()
    root_logger.handlers.clear()
    root_logger.setLevel(level)

    # Create handler
    handler = logging.StreamHandler(output_stream)
    handler.setLevel(level)

    # Add correlation ID filter
    handler.addFilter(CorrelationIdFilter(service_name))

    # Set formatter
    if format_json:
        handler.setFormatter(StructuredFormatter())
    else:
        handler.setFormatter(logging.Formatter(
            "%(timestamp)s | %(levelname)-8s | %(correlation_id)s | %(name)s | %(message)s"
        ))

    root_logger.addHandler(handler)

    # Suppress noisy loggers
    logging.getLogger("urllib3").setLevel(logging.WARNING)
    logging.getLogger("asyncio").setLevel(logging.WARNING)


def set_correlation_id(correlation_id: Optional[str] = None) -> str:
    """Set correlation ID for current context."""
    if correlation_id is None:
        correlation_id = str(uuid.uuid4())
    _correlation_id.set(correlation_id)
    return correlation_id


def get_correlation_id() -> Optional[str]:
    """Get current correlation ID."""
    return _correlation_id.get()


def set_structured_context(**kwargs: Any) -> None:
    """Set structured context for current context."""
    current = _structured_context.get()
    current.update(kwargs)
    _structured_context.set(current)


def clear_structured_context() -> None:
    """Clear structured context."""
    _structured_context.set({})


# Convenience function for creating loggers with common DropNet configuration
def create_simulator_logger(component: str) -> StructuredLogger:
    """Create a logger for simulator components."""
    logger = get_logger(f"dropnet.simulator.{component}")
    return logger.bind(component="simulator", subsystem=component)


def create_android_logger(component: str) -> StructuredLogger:
    """Create a logger for Android components."""
    logger = get_logger(f"dropnet.android.{component}")
    return logger.bind(component="android", subsystem=component)