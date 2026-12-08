"""Scheduling policies. ``select`` receives only ELIGIBLE workers (never an
unavailable one) and the number of jobs about to be assigned."""
from __future__ import annotations

import random
from abc import ABC, abstractmethod
from typing import Sequence

from .worker_registry import WorkerRecord


class Scheduler(ABC):
    name: str

    @abstractmethod
    def select(self, candidates: Sequence[WorkerRecord], n_jobs: int, algorithm: str) -> WorkerRecord: ...


class RoundRobin(Scheduler):
    name = "round_robin"

    def __init__(self):
        self._last_id: str | None = None

    def select(self, candidates, n_jobs, algorithm):
        ordered = sorted(candidates, key=lambda w: w.worker_id)
        if self._last_id is None:
            choice = ordered[0]
        else:
            later = [w for w in ordered if w.worker_id > self._last_id]
            choice = later[0] if later else ordered[0]
        self._last_id = choice.worker_id
        return choice


class RandomAssignment(Scheduler):
    name = "random"

    def __init__(self, seed: int | None = 0):
        self._rng = random.Random(seed)

    def select(self, candidates, n_jobs, algorithm):
        return self._rng.choice(sorted(candidates, key=lambda w: w.worker_id))


class LeastOutstanding(Scheduler):
    name = "least_outstanding"

    def select(self, candidates, n_jobs, algorithm):
        return min(candidates, key=lambda w: (w.outstanding_jobs, w.worker_id))


class CapabilityAware(Scheduler):
    """Minimise estimated completion backlog = (outstanding + new) / capability.
    capability = measured EWMA jobs/s if available, else the worker's startup
    calibration (verifies/s for this algorithm x verify_processes), else 1."""
    name = "capability_aware"

    @staticmethod
    def capability(w: WorkerRecord, algorithm: str) -> float:
        if w.ewma_jobs_per_s > 0:
            return w.ewma_jobs_per_s
        cal = (w.capabilities or {}).get("calibration_verifies_per_sec", {}).get(algorithm)
        procs = (w.capabilities or {}).get("verify_processes", 1)
        return float(cal) * procs if cal else 1.0

    def select(self, candidates, n_jobs, algorithm):
        return min(candidates,
                   key=lambda w: ((w.outstanding_jobs + n_jobs) / max(self.capability(w, algorithm), 1e-9), w.worker_id))


def make_scheduler(policy: str, seed: int | None = 0) -> Scheduler:
    table = {"round_robin": RoundRobin, "least_outstanding": LeastOutstanding, "capability_aware": CapabilityAware}
    if policy == "random":
        return RandomAssignment(seed)
    if policy in table:
        return table[policy]()
    raise ValueError(f"unknown scheduling policy {policy!r}")
