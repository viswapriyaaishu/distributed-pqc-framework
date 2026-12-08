"""Metric calculations. Definitions (also in docs/EXPERIMENTAL_METHODOLOGY.md):

throughput          = successfully processed verification jobs / elapsed seconds
                      ("processed" = got a cryptographic verdict, ACCEPTED or REJECTED)
speedup             = sequential baseline duration / distributed duration
parallel_efficiency = speedup / number of workers
percentile          = linear interpolation between closest ranks (NumPy 'linear')
"""
from __future__ import annotations

import math
import statistics
import threading
import time
from typing import Sequence

import psutil


def percentile(values: Sequence[float], p: float) -> float:
    if not values:
        return float("nan")
    if not 0 <= p <= 100:
        raise ValueError("p must be within [0, 100]")
    xs = sorted(values)
    if len(xs) == 1:
        return float(xs[0])
    k = (len(xs) - 1) * p / 100.0
    lo, hi = math.floor(k), math.ceil(k)
    if lo == hi:
        return float(xs[lo])
    return float(xs[lo] + (xs[hi] - xs[lo]) * (k - lo))


def latency_stats(values_ms: Sequence[float]) -> dict:
    if not values_ms:
        return {"count": 0, "mean": None, "median": None, "p95": None, "p99": None,
                "min": None, "max": None, "stdev": None}
    return {"count": len(values_ms), "mean": statistics.fmean(values_ms),
            "median": statistics.median(values_ms), "p95": percentile(values_ms, 95),
            "p99": percentile(values_ms, 99), "min": min(values_ms), "max": max(values_ms),
            "stdev": statistics.stdev(values_ms) if len(values_ms) > 1 else 0.0}


def throughput(successful_jobs: int, elapsed_s: float) -> float:
    return successful_jobs / elapsed_s if elapsed_s > 0 else 0.0


def speedup(baseline_s: float, distributed_s: float) -> float | None:
    if baseline_s <= 0 or distributed_s <= 0:
        return None
    return baseline_s / distributed_s


def parallel_efficiency(speedup_value: float | None, workers: int) -> float | None:
    if speedup_value is None or workers <= 0:
        return None
    return speedup_value / workers


def worker_utilization(verify_ns_total: int, duration_s: float, processes: int = 1) -> float:
    """Fraction of wall-clock time the worker spent inside crypto verification."""
    if duration_s <= 0:
        return 0.0
    return min(1.0, verify_ns_total / 1e9 / (duration_s * max(processes, 1)))


class ResourceSampler:
    """Samples this process's CPU% (of one core, so may exceed 100 on
    multi-threaded work) and RSS in a background thread."""

    def __init__(self, interval_s: float = 0.2):
        self.interval_s = interval_s
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._proc = psutil.Process()
        self.cpu: list[float] = []
        self.rss_mb: list[float] = []
        self.system_cpu: list[float] = []

    def _run(self):
        self._proc.cpu_percent(None)
        psutil.cpu_percent(None)
        while not self._stop.wait(self.interval_s):
            self.cpu.append(self._proc.cpu_percent(None))
            self.system_cpu.append(psutil.cpu_percent(None))
            self.rss_mb.append(self._proc.memory_info().rss / 1024 / 1024)

    def __enter__(self):
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)

    def summary(self) -> dict:
        def m(x):
            return statistics.fmean(x) if x else None
        return {"process_cpu_percent_mean": m(self.cpu), "process_cpu_percent_max": max(self.cpu) if self.cpu else None,
                "system_cpu_percent_mean": m(self.system_cpu),
                "rss_mb_mean": m(self.rss_mb), "rss_mb_peak": max(self.rss_mb) if self.rss_mb else None,
                "samples": len(self.cpu)}
