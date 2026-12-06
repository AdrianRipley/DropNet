# SPDX-License-Identifier: GPL-3.0-or-later
"""
Health check endpoints for DropNet.

Provides liveness and readiness probes compatible with Kubernetes
and container orchestration systems.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Union
from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs


class HealthStatus(Enum):
    """Health check status."""
    HEALTHY = "healthy"
    DEGRADED = "degraded"
    UNHEALTHY = "unhealthy"


@dataclass
class HealthCheckResult:
    """Result of a health check."""
    name: str
    status: HealthStatus
    message: str = ""
    details: Dict[str, Any] = field(default_factory=dict)
    duration_ms: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "status": self.status.value,
            "message": self.message,
            "details": self.details,
            "duration_ms": self.duration_ms,
        }


class HealthCheck(ABC):
    """Abstract health check."""

    def __init__(self, name: str, timeout_ms: float = 5000):
        self.name = name
        self.timeout_ms = timeout_ms

    @abstractmethod
    def check(self) -> HealthCheckResult:
        """Execute health check."""
        pass

    def _timed_check(self, check_fn: Callable[[], HealthCheckResult]) -> HealthCheckResult:
        """Run check with timing."""
        start = time.perf_counter()
        try:
            result = check_fn()
        except Exception as e:
            result = HealthCheckResult(
                name=self.name,
                status=HealthStatus.UNHEALTHY,
                message=f"Check failed: {e}",
            )
        result.duration_ms = (time.perf_counter() - start) * 1000
        return result


class LivenessProbe:
    """
    Liveness probe - indicates if process should be restarted.

    Should only check if the process is alive, not dependencies.
    """

    def __init__(self):
        self._checks: List[HealthCheck] = []

    def add_check(self, check: HealthCheck) -> None:
        self._checks.append(check)

    def execute(self) -> Dict[str, Any]:
        """Execute all liveness checks."""
        results = [check._timed_check(check.check) for check in self._checks]
        overall = HealthStatus.HEALTHY
        for result in results:
            if result.status == HealthStatus.UNHEALTHY:
                overall = HealthStatus.UNHEALTHY
                break
            elif result.status == HealthStatus.DEGRADED and overall == HealthStatus.HEALTHY:
                overall = HealthStatus.DEGRADED

        return {
            "status": overall.value,
            "checks": [r.to_dict() for r in results],
            "timestamp": time.time(),
        }


class ReadinessProbe:
    """
    Readiness probe - indicates if service can handle requests.

    Should check dependencies (database, network, etc.).
    """

    def __init__(self):
        self._checks: List[HealthCheck] = []

    def add_check(self, check: HealthCheck) -> None:
        self._checks.append(check)

    def execute(self) -> Dict[str, Any]:
        """Execute all readiness checks."""
        results = [check._timed_check(check.check) for check in self._checks]
        overall = HealthStatus.HEALTHY
        for result in results:
            if result.status == HealthStatus.UNHEALTHY:
                overall = HealthStatus.UNHEALTHY
                break
            elif result.status == HealthStatus.DEGRADED and overall == HealthStatus.HEALTHY:
                overall = HealthStatus.DEGRADED

        return {
            "status": overall.value,
            "checks": [r.to_dict() for r in results],
            "timestamp": time.time(),
        }


class HealthEndpoint:
    """
    HTTP health check endpoint server.

    Provides /health/live, /health/ready, and /health endpoints.
    """

    def __init__(
        self,
        host: str = "0.0.0.0",
        port: int = 8080,
        liveness: Optional[LivenessProbe] = None,
        readiness: Optional[ReadinessProbe] = None,
    ):
        self.host = host
        self.port = port
        self.liveness = liveness or LivenessProbe()
        self.readiness = readiness or ReadinessProbe()
        self._server: Optional[HTTPServer] = None
        self._thread: Optional[threading.Thread] = None
        self._running = False

    def start(self) -> None:
        """Start health endpoint server."""
        if self._running:
            return

        class HealthHandler(BaseHTTPRequestHandler):
            def __init__(self, *args, endpoint=None, **kwargs):
                self.endpoint = endpoint
                super().__init__(*args, **kwargs)

            def do_GET(self):
                parsed = urlparse(self.path)
                path = parsed.path

                if path == "/health/live":
                    self._respond(self.endpoint.liveness.execute())
                elif path == "/health/ready":
                    self._respond(self.endpoint.readiness.execute())
                elif path == "/health":
                    # Combined health
                    live = self.endpoint.liveness.execute()
                    ready = self.endpoint.readiness.execute()
                    overall = HealthStatus.HEALTHY
                    if live["status"] == "unhealthy" or ready["status"] == "unhealthy":
                        overall = HealthStatus.UNHEALTHY
                    elif live["status"] == "degraded" or ready["status"] == "degraded":
                        overall = HealthStatus.DEGRADED
                    self._respond({
                        "status": overall.value,
                        "liveness": live,
                        "readiness": ready,
                        "timestamp": time.time(),
                    })
                else:
                    self.send_response(404)
                    self.end_headers()

            def _respond(self, data: Dict[str, Any]):
                status_code = 200
                if data.get("status") == "unhealthy":
                    status_code = 503
                elif data.get("status") == "degraded":
                    status_code = 200  # Still OK but degraded

                self.send_response(status_code)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(data).encode())

            def log_message(self, format, *args):
                pass  # Suppress default logging

        handler = lambda *args, **kwargs: HealthHandler(*args, endpoint=self, **kwargs)
        self._server = HTTPServer((self.host, self.port), handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        self._running = True

    def stop(self) -> None:
        """Stop health endpoint server."""
        if self._server:
            self._server.shutdown()
            self._server.server_close()
            self._running = False
        if self._thread:
            self._thread.join(timeout=5)


# Common health checks

class ProcessHealthCheck(HealthCheck):
    """Basic process health check."""

    def check(self) -> HealthCheckResult:
        return HealthCheckResult(
            name=self.name,
            status=HealthStatus.HEALTHY,
            message="Process is running",
        )


class DatabaseHealthCheck(HealthCheck):
    """SQLite database health check."""

    def __init__(self, db_path: Union[str, Path], name: str = "database", timeout_ms: float = 5000):
        super().__init__(name, timeout_ms)
        self.db_path = Path(db_path)

    def check(self) -> HealthCheckResult:
        def _check():
            if not self.db_path.exists():
                return HealthCheckResult(
                    name=self.name,
                    status=HealthStatus.UNHEALTHY,
                    message=f"Database file not found: {self.db_path}",
                )

            try:
                conn = sqlite3.connect(str(self.db_path), timeout=1.0)
                conn.execute("PRAGMA integrity_check")
                conn.execute("SELECT 1")
                conn.close()

                # Get file size
                size = self.db_path.stat().st_size

                return HealthCheckResult(
                    name=self.name,
                    status=HealthStatus.HEALTHY,
                    message="Database accessible",
                    details={"path": str(self.db_path), "size_bytes": size},
                )
            except sqlite3.Error as e:
                return HealthCheckResult(
                    name=self.name,
                    status=HealthStatus.UNHEALTHY,
                    message=f"Database error: {e}",
                )

        return self._timed_check(_check)


class DiskSpaceHealthCheck(HealthCheck):
    """Disk space health check."""

    def __init__(self, path: Union[str, Path] = ".", name: str = "disk_space",
                 warning_percent: float = 80, critical_percent: float = 95, timeout_ms: float = 5000):
        super().__init__(name, timeout_ms)
        self.path = Path(path)
        self.warning_percent = warning_percent
        self.critical_percent = critical_percent

    def check(self) -> HealthCheckResult:
        def _check():
            import shutil
            total, used, free = shutil.disk_usage(self.path)
            used_percent = (used / total) * 100

            if used_percent >= self.critical_percent:
                status = HealthStatus.UNHEALTHY
                message = f"Critical disk usage: {used_percent:.1f}%"
            elif used_percent >= self.warning_percent:
                status = HealthStatus.DEGRADED
                message = f"High disk usage: {used_percent:.1f}%"
            else:
                status = HealthStatus.HEALTHY
                message = f"Disk usage OK: {used_percent:.1f}%"

            return HealthCheckResult(
                name=self.name,
                status=status,
                message=message,
                details={
                    "path": str(self.path),
                    "total_bytes": total,
                    "used_bytes": used,
                    "free_bytes": free,
                    "used_percent": used_percent,
                },
            )

        return self._timed_check(_check)


class MemoryHealthCheck(HealthCheck):
    """Memory usage health check."""

    def __init__(self, name: str = "memory",
                 warning_percent: float = 80, critical_percent: float = 95, timeout_ms: float = 5000):
        super().__init__(name, timeout_ms)
        self.warning_percent = warning_percent
        self.critical_percent = critical_percent

    def check(self) -> HealthCheckResult:
        def _check():
            try:
                import psutil
                process = psutil.Process()
                mem_info = process.memory_info()
                system_mem = psutil.virtual_memory()

                process_percent = (mem_info.rss / system_mem.total) * 100

                if process_percent >= self.critical_percent:
                    status = HealthStatus.UNHEALTHY
                    message = f"Critical memory usage: {process_percent:.1f}%"
                elif process_percent >= self.warning_percent:
                    status = HealthStatus.DEGRADED
                    message = f"High memory usage: {process_percent:.1f}%"
                else:
                    status = HealthStatus.HEALTHY
                    message = f"Memory usage OK: {process_percent:.1f}%"

                return HealthCheckResult(
                    name=self.name,
                    status=status,
                    message=message,
                    details={
                        "process_rss_bytes": mem_info.rss,
                        "process_vms_bytes": mem_info.vms,
                        "system_total_bytes": system_mem.total,
                        "system_available_bytes": system_mem.available,
                        "process_percent": process_percent,
                    },
                )
            except ImportError:
                return HealthCheckResult(
                    name=self.name,
                    status=HealthStatus.DEGRADED,
                    message="psutil not available for memory check",
                )

        return self._timed_check(_check)


class NetworkHealthCheck(HealthCheck):
    """Network connectivity health check."""

    def __init__(self, host: str = "8.8.8.8", port: int = 53, name: str = "network", timeout_ms: float = 5000):
        super().__init__(name, timeout_ms)
        self.host = host
        self.port = port

    def check(self) -> HealthCheckResult:
        def _check():
            import socket
            start = time.perf_counter()
            try:
                sock = socket.create_connection((self.host, self.port), timeout=self.timeout_ms / 1000)
                sock.close()
                latency_ms = (time.perf_counter() - start) * 1000
                return HealthCheckResult(
                    name=self.name,
                    status=HealthStatus.HEALTHY,
                    message=f"Network reachable ({latency_ms:.1f}ms)",
                    details={"host": self.host, "port": self.port, "latency_ms": latency_ms},
                )
            except (socket.timeout, ConnectionRefusedError, OSError) as e:
                return HealthCheckResult(
                    name=self.name,
                    status=HealthStatus.UNHEALTHY,
                    message=f"Network unreachable: {e}",
                    details={"host": self.host, "port": self.port},
                )

        return self._timed_check(_check)


class CustomHealthCheck(HealthCheck):
    """Custom health check with user-provided function."""

    def __init__(self, name: str, check_fn: Callable[[], HealthCheckResult], timeout_ms: float = 5000):
        super().__init__(name, timeout_ms)
        self._check_fn = check_fn

    def check(self) -> HealthCheckResult:
        return self._timed_check(self._check_fn)


# Global health endpoint instance
_global_health_endpoint: Optional[HealthEndpoint] = None
_health_lock = threading.Lock()


def init_health(
    host: str = "0.0.0.0",
    port: int = 8080,
    liveness_checks: Optional[List[HealthCheck]] = None,
    readiness_checks: Optional[List[HealthCheck]] = None,
) -> HealthEndpoint:
    """Initialize global health endpoint."""
    global _global_health_endpoint
    with _health_lock:
        liveness = LivenessProbe()
        readiness = ReadinessProbe()

        # Default liveness check
        liveness.add_check(ProcessHealthCheck("process"))

        # Add custom checks
        if liveness_checks:
            for check in liveness_checks:
                liveness.add_check(check)

        if readiness_checks:
            for check in readiness_checks:
                readiness.add_check(check)

        _global_health_endpoint = HealthEndpoint(host, port, liveness, readiness)
    return _global_health_endpoint


def get_health_endpoint() -> Optional[HealthEndpoint]:
    """Get global health endpoint."""
    return _global_health_endpoint


def create_simulator_health(db_path: Union[str, Path]) -> HealthEndpoint:
    """Create health endpoint for simulator."""
    return init_health(
        liveness_checks=[
            ProcessHealthCheck("process"),
        ],
        readiness_checks=[
            DatabaseHealthCheck(db_path, "simulator_db"),
            DiskSpaceHealthCheck(".", "disk_space"),
        ],
    )


def create_android_health(db_path: Union[str, Path]) -> HealthEndpoint:
    """Create health endpoint for Android (when running in container)."""
    return init_health(
        liveness_checks=[
            ProcessHealthCheck("process"),
        ],
        readiness_checks=[
            DatabaseHealthCheck(db_path, "android_db"),
            DiskSpaceHealthCheck(".", "disk_space"),
            MemoryHealthCheck("memory"),
        ],
    )