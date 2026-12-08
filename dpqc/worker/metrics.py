"""Worker-side counters (thread-safe enough for asyncio single-loop use)."""
from __future__ import annotations

import time
from dataclasses import dataclass, field

import psutil


@dataclass
class WorkerMetrics:
    started: float = field(default_factory=time.time)
    batches_received: int = 0
    jobs_processed: int = 0
    jobs_accepted: int = 0
    jobs_rejected: int = 0
    jobs_error: int = 0
    duplicates_served: int = 0
    bytes_received: int = 0
    bytes_sent: int = 0
    outstanding_jobs: int = 0
    verify_ns_total: int = 0
    _proc: psutil.Process = field(default_factory=lambda: psutil.Process(), repr=False)

    def __post_init__(self):
        psutil.cpu_percent(interval=None)  # prime
        self._proc.cpu_percent(interval=None)

    def snapshot(self) -> dict:
        vm = psutil.virtual_memory()
        return {
            "uptime_s": round(time.time() - self.started, 2),
            "batches_received": self.batches_received,
            "jobs_processed": self.jobs_processed,
            "jobs_accepted": self.jobs_accepted,
            "jobs_rejected": self.jobs_rejected,
            "jobs_error": self.jobs_error,
            "duplicates_served": self.duplicates_served,
            "bytes_received": self.bytes_received,
            "bytes_sent": self.bytes_sent,
            "outstanding_jobs": self.outstanding_jobs,
            "avg_verify_ms": round(self.verify_ns_total / max(self.jobs_processed, 1) / 1e6, 5),
            "cpu_percent": psutil.cpu_percent(interval=None),
            "mem_percent": vm.percent,
            "mem_rss_mb": round(self._proc.memory_info().rss / 1024 / 1024, 1),
        }
