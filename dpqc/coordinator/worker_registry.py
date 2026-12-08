"""Worker registry + per-worker live statistics + availability state machine.

States: ACTIVE -> UNAVAILABLE (heartbeat_timeout | dispatch_failures | not_reachable)
        UNAVAILABLE -> ACTIVE (re-registration, heartbeat after heartbeat_timeout
                               and a successful reachability check, or a
                               successful probe batch after dispatch_failures)
All mutation happens on the coordinator's single asyncio loop.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable, Optional

ACTIVE = "ACTIVE"
UNAVAILABLE = "UNAVAILABLE"


@dataclass
class WorkerRecord:
    worker_id: str
    host: str
    port: int
    capabilities: dict
    machine: dict
    registered_at: float
    last_heartbeat: float
    status: str = ACTIVE
    unavailable_reason: Optional[str] = None
    unavailable_since: float = 0.0
    probe_after: float = 0.0
    consecutive_failures: int = 0
    # lifetime counters (per experiment values are derived from the batch log)
    assigned_jobs: int = 0
    completed_jobs: int = 0
    failed_jobs: int = 0
    outstanding_jobs: int = 0
    outstanding_batches: int = 0
    bytes_tx: int = 0            # request bytes the coordinator sent to this worker
    bytes_rx: int = 0            # response bytes received from this worker
    verify_ns_total: int = 0
    verify_count: int = 0
    cpu_percent: float = 0.0
    mem_percent: float = 0.0
    mem_rss_mb: float = 0.0
    ewma_jobs_per_s: float = 0.0
    registrations: int = 1

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}"

    @property
    def avg_verify_ms(self) -> float:
        return self.verify_ns_total / self.verify_count / 1e6 if self.verify_count else 0.0

    def public(self) -> dict:
        return {"worker_id": self.worker_id, "host": self.host, "port": self.port, "status": self.status,
                "unavailable_reason": self.unavailable_reason, "assigned_jobs": self.assigned_jobs,
                "completed_jobs": self.completed_jobs, "failed_jobs": self.failed_jobs,
                "outstanding_jobs": self.outstanding_jobs, "avg_verify_ms": round(self.avg_verify_ms, 5),
                "last_heartbeat_age_s": round(time.time() - self.last_heartbeat, 2),
                "bytes_tx": self.bytes_tx, "bytes_rx": self.bytes_rx, "cpu_percent": self.cpu_percent,
                "mem_percent": self.mem_percent, "mem_rss_mb": self.mem_rss_mb,
                "ewma_jobs_per_s": round(self.ewma_jobs_per_s, 1), "registrations": self.registrations,
                "capabilities": self.capabilities, "machine": self.machine}


class WorkerRegistry:
    def __init__(self, heartbeat_timeout_s: float, probe_cooldown_s: float, failure_threshold: int):
        self.workers: dict[str, WorkerRecord] = {}
        self.heartbeat_timeout_s = heartbeat_timeout_s
        self.probe_cooldown_s = probe_cooldown_s
        self.failure_threshold = failure_threshold
        self._listeners: list[Callable[[str, str, str], None]] = []
        self.events: list[dict] = []      # failure/recovery log (also persisted per experiment)

    # ---- events ---------------------------------------------------------
    def add_listener(self, fn: Callable[[str, str, str], None]) -> None:
        """fn(worker_id, new_status, reason)"""
        self._listeners.append(fn)

    def remove_listener(self, fn) -> None:
        if fn in self._listeners:
            self._listeners.remove(fn)

    def _emit(self, kind: str, worker_id: str, detail: str = "") -> None:
        self.events.append({"ts": time.time(), "kind": kind, "worker_id": worker_id, "detail": detail})
        del self.events[:-5000]

    def _notify(self, w: WorkerRecord, reason: str) -> None:
        for fn in list(self._listeners):
            fn(w.worker_id, w.status, reason)

    # ---- registration / heartbeat --------------------------------------
    def register(self, worker_id: str, host: str, port: int, capabilities: dict, machine: dict) -> tuple[WorkerRecord, bool]:
        """Returns (record, is_reregistration). A re-registration (worker
        restart / reconnect) resets availability but keeps lifetime counters."""
        now = time.time()
        existing = self.workers.get(worker_id)
        if existing:
            existing.host, existing.port = host, port
            existing.capabilities, existing.machine = capabilities, machine
            existing.last_heartbeat = now
            existing.registrations += 1
            existing.consecutive_failures = 0
            existing.outstanding_jobs = 0
            existing.outstanding_batches = 0
            self._emit("worker_reregistered", worker_id, f"{host}:{port}")
            if existing.status != ACTIVE:
                self.set_status(existing, ACTIVE, "reregistered")
            return existing, True
        w = WorkerRecord(worker_id, host, port, capabilities, machine, registered_at=now, last_heartbeat=now)
        self.workers[worker_id] = w
        self._emit("worker_registered", worker_id, f"{host}:{port}")
        return w, False

    def heartbeat(self, worker_id: str, cpu: float, mem: float, rss: float) -> Optional[WorkerRecord]:
        w = self.workers.get(worker_id)
        if not w:
            return None
        w.last_heartbeat = time.time()
        w.cpu_percent, w.mem_percent, w.mem_rss_mb = cpu, mem, rss
        return w

    # ---- availability ----------------------------------------------------
    def set_status(self, w: WorkerRecord, status: str, reason: str) -> None:
        if w.status == status:
            return
        w.status = status
        if status == UNAVAILABLE:
            w.unavailable_reason = reason
            w.unavailable_since = time.time()
            w.probe_after = time.time() + self.probe_cooldown_s
            self._emit("worker_unavailable", w.worker_id, reason)
        else:
            w.unavailable_reason = None
            w.consecutive_failures = 0
            self._emit("worker_recovered", w.worker_id, reason)
        self._notify(w, reason)

    def check_heartbeats(self, now: Optional[float] = None) -> list[str]:
        now = now or time.time()
        timed_out = []
        for w in self.workers.values():
            if w.status == ACTIVE and now - w.last_heartbeat > self.heartbeat_timeout_s:
                self.set_status(w, UNAVAILABLE, "heartbeat_timeout")
                timed_out.append(w.worker_id)
        return timed_out

    def record_dispatch_failure(self, worker_id: str, reason: str) -> None:
        w = self.workers.get(worker_id)
        if not w:
            return
        w.consecutive_failures += 1
        self._emit("dispatch_failure", worker_id, reason)
        # an unavailable worker that fails its probe goes back to cooldown
        if w.status == UNAVAILABLE:
            w.probe_after = time.time() + self.probe_cooldown_s
        elif w.consecutive_failures >= self.failure_threshold:
            self.set_status(w, UNAVAILABLE, "dispatch_failures")

    def record_dispatch_success(self, worker_id: str) -> None:
        w = self.workers.get(worker_id)
        if not w:
            return
        w.consecutive_failures = 0
        if w.status == UNAVAILABLE:
            self.set_status(w, ACTIVE, "probe_succeeded")

    def is_eligible(self, w: WorkerRecord, now: Optional[float] = None) -> bool:
        """ACTIVE workers are eligible. A worker UNAVAILABLE because of
        dispatch failures may receive ONE probe batch after its cooldown, but
        only if it still heartbeats (circuit breaker)."""
        now = now or time.time()
        if w.status == ACTIVE:
            return True
        if (w.unavailable_reason == "dispatch_failures" and now >= w.probe_after
                and now - w.last_heartbeat <= self.heartbeat_timeout_s and w.outstanding_batches == 0):
            return True
        return False

    def list(self) -> list[WorkerRecord]:
        return sorted(self.workers.values(), key=lambda w: w.worker_id)
