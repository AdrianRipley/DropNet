# SPDX-License-Identifier: GPL-3.0-or-later
"""
Observability integration for DropNet simulator.

Provides per-run metrics, campaign-level aggregations, and resource usage tracking.
"""

from __future__ import annotations

import os
import psutil
import sqlite3
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from observability.metrics import (
    MetricsRegistry,
    get_registry,
    create_simulator_metrics,
)
from observability.logging import (
    get_logger,
    init_logging,
    create_simulator_logger,
    StructuredLogger,
)
from observability.tracing import (
    get_tracer,
    init_tracing,
    Span,
    traced,
)
from observability.health import (
    HealthEndpoint,
    create_simulator_health,
    DatabaseHealthCheck,
    DiskSpaceHealthCheck,
)


@dataclass
class RunMetrics:
    """Metrics for a single simulation run."""
    run_id: str
    policy: str
    nodes: int
    contacts: int
    messages_generated: int = 0
    messages_delivered: int = 0
    messages_dropped: int = 0
    delivery_rate: float = 0.0
    avg_latency_ms: float = 0.0
    p50_latency_ms: float = 0.0
    p95_latency_ms: float = 0.0
    p99_latency_ms: float = 0.0
    total_bytes_transferred: int = 0
    duplicate_count: int = 0
    contact_budget_used: int = 0
    contact_budget_total: int = 0
    storage_peak_bytes: int = 0
    cpu_percent: float = 0.0
    memory_mb: float = 0.0
    sqlite_size_mb: float = 0.0
    duration_ms: float = 0.0
    start_time: float = 0.0
    end_time: float = 0.0
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "run_id": self.run_id,
            "policy": self.policy,
            "nodes": self.nodes,
            "contacts": self.contacts,
            "messages_generated": self.messages_generated,
            "messages_delivered": self.messages_delivered,
            "messages_dropped": self.messages_dropped,
            "delivery_rate": self.delivery_rate,
            "avg_latency_ms": self.avg_latency_ms,
            "p50_latency_ms": self.p50_latency_ms,
            "p95_latency_ms": self.p95_latency_ms,
            "p99_latency_ms": self.p99_latency_ms,
            "total_bytes_transferred": self.total_bytes_transferred,
            "duplicate_count": self.duplicate_count,
            "contact_budget_used": self.contact_budget_used,
            "contact_budget_total": self.contact_budget_total,
            "storage_peak_bytes": self.storage_peak_bytes,
            "cpu_percent": self.cpu_percent,
            "memory_mb": self.memory_mb,
            "sqlite_size_mb": self.sqlite_size_mb,
            "duration_ms": self.duration_ms,
            "start_time": self.start_time,
            "end_time": self.end_time,
            "metadata": self.metadata,
        }


@dataclass
class CampaignMetrics:
    """Aggregated metrics for a campaign (multiple runs)."""
    campaign_id: str
    policies: List[str]
    total_runs: int = 0
    successful_runs: int = 0
    failed_runs: int = 0
    runs: List[RunMetrics] = field(default_factory=list)

    # Aggregated metrics
    avg_delivery_rate: Dict[str, float] = field(default_factory=dict)
    avg_latency_ms: Dict[str, float] = field(default_factory=dict)
    avg_messages_delivered: Dict[str, float] = field(default_factory=dict)
    total_bytes_transferred: int = 0
    total_cpu_time_ms: float = 0.0
    peak_memory_mb: float = 0.0
    total_sqlite_size_mb: float = 0.0
    total_duration_ms: float = 0.0

    def add_run(self, run: RunMetrics) -> None:
        """Add a run to the campaign."""
        self.runs.append(run)
        self.total_runs += 1
        if run.duration_ms > 0:
            self.successful_runs += 1
        else:
            self.failed_runs += 1
        self._recompute_aggregates()

    def _recompute_aggregates(self) -> None:
        """Recompute aggregated metrics."""
        by_policy: Dict[str, List[RunMetrics]] = {}
        for run in self.runs:
            if run.duration_ms <= 0:
                continue
            by_policy.setdefault(run.policy, []).append(run)

        for policy, runs in by_policy.items():
            if not runs:
                continue
            self.avg_delivery_rate[policy] = sum(r.delivery_rate for r in runs) / len(runs)
            self.avg_latency_ms[policy] = sum(r.avg_latency_ms for r in runs) / len(runs)
            self.avg_messages_delivered[policy] = sum(r.messages_delivered for r in runs) / len(runs)

        self.total_bytes_transferred = sum(r.total_bytes_transferred for r in self.runs)
        self.total_cpu_time_ms = sum(r.duration_ms * r.cpu_percent / 100 for r in self.runs)
        self.peak_memory_mb = max((r.memory_mb for r in self.runs), default=0.0)
        self.total_sqlite_size_mb = sum(r.sqlite_size_mb for r in self.runs)
        self.total_duration_ms = sum(r.duration_ms for r in self.runs)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "campaign_id": self.campaign_id,
            "policies": self.policies,
            "total_runs": self.total_runs,
            "successful_runs": self.successful_runs,
            "failed_runs": self.failed_runs,
            "avg_delivery_rate": self.avg_delivery_rate,
            "avg_latency_ms": self.avg_latency_ms,
            "avg_messages_delivered": self.avg_messages_delivered,
            "total_bytes_transferred": self.total_bytes_transferred,
            "total_cpu_time_ms": self.total_cpu_time_ms,
            "peak_memory_mb": self.peak_memory_mb,
            "total_sqlite_size_mb": self.total_sqlite_size_mb,
            "total_duration_ms": self.total_duration_ms,
            "runs": [r.to_dict() for r in self.runs],
        }


class SimulatorObservability:
    """
    Observability manager for simulator runs.

    Tracks per-run metrics, campaign aggregations, and resource usage.
    """

    def __init__(
        self,
        output_dir: Union[str, Path],
        namespace: str = "dropnet",
        subsystem: str = "simulator",
        enable_tracing: bool = False,
        tracing_exporter: str = "console",
        health_port: int = 8080,
    ):
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)

        # Initialize metrics
        self.metrics = get_registry(namespace, subsystem)
        self.sim_metrics = create_simulator_metrics(self.metrics)

        # Initialize logging
        init_logging(format_json=True, service_name=f"{namespace}.simulator")
        self.logger = create_simulator_logger("observability")

        # Initialize tracing
        if enable_tracing:
            init_tracing(service_name=f"{namespace}.simulator", exporter=tracing_exporter)
        self.tracer = get_tracer()

        # Initialize health endpoint
        db_path = self.output_dir / "simulator.sqlite"
        self.health = create_simulator_health(db_path)
        self.health.start()

        # Campaign tracking
        self.current_campaign: Optional[CampaignMetrics] = None
        self.current_run: Optional[RunMetrics] = None
        self._run_start_time: float = 0
        self._resource_monitor_thread: Optional[threading.Thread] = None
        self._monitor_running = False
        self._resource_samples: List[Dict[str, float]] = []
        self._process = psutil.Process()

    def start_campaign(self, campaign_id: str, policies: List[str]) -> CampaignMetrics:
        """Start a new campaign."""
        self.current_campaign = CampaignMetrics(campaign_id=campaign_id, policies=policies)
        self.logger.info("Campaign started", campaign_id=campaign_id, policies=policies)
        return self.current_campaign

    def end_campaign(self) -> Optional[CampaignMetrics]:
        """End current campaign and save results."""
        if not self.current_campaign:
            return None

        campaign = self.current_campaign
        self.current_campaign = None

        # Save campaign metrics
        output_file = self.output_dir / f"campaign_{campaign.campaign_id}_metrics.json"
        import json
        with open(output_file, "w") as f:
            json.dump(campaign.to_dict(), f, indent=2)

        self.logger.info("Campaign completed", campaign_id=campaign.campaign_id, total_runs=campaign.total_runs)
        return campaign

    @contextmanager
    def run(self, run_id: str, policy: str, nodes: int, contacts: int, **metadata):
        """Context manager for a simulation run."""
        run = RunMetrics(
            run_id=run_id,
            policy=policy,
            nodes=nodes,
            contacts=contacts,
            start_time=time.time(),
            metadata=metadata,
        )
        self.current_run = run
        self._run_start_time = time.perf_counter()
        self._resource_samples.clear()
        self._monitor_running = True

        # Start resource monitoring
        self._resource_monitor_thread = threading.Thread(target=self._monitor_resources, daemon=True)
        self._resource_monitor_thread.start()

        # Start tracing span
        span = self.tracer.start_span(
            f"simulation_run_{policy}",
            attributes={
                "run_id": run_id,
                "policy": policy,
                "nodes": nodes,
                "contacts": contacts,
            },
        )

        self.logger.info(
            "Simulation run started",
            run_id=run_id,
            policy=policy,
            nodes=nodes,
            contacts=contacts,
        )

        try:
            yield run
        except Exception as e:
            run.duration_ms = (time.perf_counter() - self._run_start_time) * 1000
            run.end_time = time.time()
            span.record_exception(e)
            span.set_status("ERROR", str(e))
            self.logger.error("Simulation run failed", run_id=run_id, error=str(e))
            raise
        finally:
            run.duration_ms = (time.perf_counter() - self._run_start_time) * 1000
            run.end_time = time.time()
            self._monitor_running = False
            if self._resource_monitor_thread:
                self._resource_monitor_thread.join(timeout=1.0)
            span.end()
            self._finalize_run(run)

    def _monitor_resources(self) -> None:
        """Monitor CPU and memory usage during run."""
        while self._monitor_running:
            try:
                cpu = self._process.cpu_percent(interval=0.1)
                mem = self._process.memory_info().rss / (1024 * 1024)  # MB
                self._resource_samples.append({"cpu": cpu, "memory_mb": mem, "time": time.time()})
            except Exception:
                pass
            time.sleep(0.5)

    def _finalize_run(self, run: RunMetrics) -> None:
        """Finalize run metrics and record to Prometheus."""
        # Compute resource averages
        if self._resource_samples:
            run.cpu_percent = sum(s["cpu"] for s in self._resource_samples) / len(self._resource_samples)
            run.memory_mb = max(s["memory_mb"] for s in self._resource_samples)

        # Get SQLite size
        db_files = list(self.output_dir.glob("*.sqlite"))
        if db_files:
            run.sqlite_size_mb = sum(f.stat().st_size for f in db_files) / (1024 * 1024)

        # Record to Prometheus metrics
        self.sim_metrics["messages_generated"].inc(run.messages_generated, policy=run.policy)
        self.sim_metrics["messages_delivered"].inc(run.messages_delivered, policy=run.policy)
        self.sim_metrics["messages_dropped"].inc(run.messages_dropped, policy=run.policy)
        self.sim_metrics["contacts_total"].inc(run.contacts, policy=run.policy)
        self.sim_metrics["delivery_rate"].set(run.delivery_rate, policy=run.policy)

        if run.avg_latency_ms > 0:
            self.sim_metrics["delivery_latency"].observe(run.avg_latency_ms / 1000, policy=run.policy)

        # Save run metrics
        output_file = self.output_dir / f"run_{run.run_id}_metrics.json"
        import json
        with open(output_file, "w") as f:
            json.dump(run.to_dict(), f, indent=2)

        # Add to campaign
        if self.current_campaign:
            self.current_campaign.add_run(run)

        self.logger.info(
            "Simulation run completed",
            run_id=run.run_id,
            policy=run.policy,
            delivery_rate=run.delivery_rate,
            avg_latency_ms=run.avg_latency_ms,
            duration_ms=run.duration_ms,
        )

    def record_counters(self, counters: Dict[str, int], policy: str) -> None:
        """Record simulation counters to run metrics."""
        if not self.current_run:
            return

        run = self.current_run
        run.messages_generated = counters.get("generated", 0)
        run.messages_delivered = counters.get("local_delivery", 0) + counters.get("accepted_transfers", 0)
        run.messages_dropped = (
            counters.get("ttl_rejected", 0) +
            counters.get("storage_rejected", 0) +
            counters.get("budget_rejected", 0) +
            counters.get("hop_rejected", 0) +
            counters.get("lost_transfers", 0) +
            counters.get("duplicates", 0)
        )
        run.duplicate_count = counters.get("duplicates", 0)
        run.contact_budget_used = counters.get("control_bytes", 0) + counters.get("attempted_bytes", 0)
        run.contact_budget_total = counters.get("offered_contact_bytes", 0)

        if run.messages_generated > 0:
            run.delivery_rate = run.messages_delivered / run.messages_generated

    def record_latencies(self, latencies: List[float]) -> None:
        """Record delivery latencies for percentile calculation."""
        if not self.current_run or not latencies:
            return

        run = self.current_run
        sorted_latencies = sorted(latencies)
        run.avg_latency_ms = sum(sorted_latencies) / len(sorted_latencies) * 1000  # Convert to ms
        run.p50_latency_ms = sorted_latencies[len(sorted_latencies) // 2] * 1000
        run.p95_latency_ms = sorted_latencies[int(len(sorted_latencies) * 0.95)] * 1000
        run.p99_latency_ms = sorted_latencies[int(len(sorted_latencies) * 0.99)] * 1000

    def record_storage_peak(self, peak_bytes: int) -> None:
        """Record peak storage usage."""
        if self.current_run:
            self.current_run.storage_peak_bytes = peak_bytes
            self.sim_metrics["storage_used_bytes"].set(peak_bytes, node="simulator")

    def record_bytes_transferred(self, bytes_count: int) -> None:
        """Record bytes transferred."""
        if self.current_run:
            self.current_run.total_bytes_transferred += bytes_count

    def export_prometheus(self) -> bytes:
        """Export current metrics in Prometheus format."""
        return self.metrics.export_prometheus()

    def get_prometheus_content_type(self) -> str:
        """Get Prometheus content type."""
        return self.metrics.get_content_type()

    def shutdown(self) -> None:
        """Shutdown observability."""
        self.health.stop()
        self.logger.info("Observability shutdown complete")


# Convenience function for quick setup
def create_observability(
    output_dir: Union[str, Path],
    **kwargs
) -> SimulatorObservability:
    """Create and configure simulator observability."""
    return SimulatorObservability(output_dir, **kwargs)