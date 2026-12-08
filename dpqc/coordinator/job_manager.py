"""Coordinator-side job tracking: lifecycle, bounded retries, duplicate-result
protection. Pure logic (no I/O) so it is exhaustively unit-testable.

Lifecycle:  PENDING -> IN_FLIGHT -> COMPLETED
                 ^          |  (failure, attempts < max)
                 +----------+
            IN_FLIGHT -> FAILED   (failure, attempts exhausted | non-retryable)
COMPLETED and FAILED are terminal. The FIRST verdict for a job_id wins; any
later result for the same job is ignored and counted in duplicates_ignored.
"""
from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass, field
from typing import Deque, Iterable, Optional

PENDING, IN_FLIGHT, COMPLETED, FAILED = "PENDING", "IN_FLIGHT", "COMPLETED", "FAILED"


@dataclass
class Job:
    job_id: str
    index: int
    tx_id: str
    algorithm: str
    expected_valid: bool                  # ground truth: coordinator-only, never sent
    payload: dict                         # the wire fields (no secrets)
    state: str = PENDING
    attempts: int = 0
    excluded_workers: set = field(default_factory=set)
    worker_id: Optional[str] = None       # worker that produced the accepted result
    last_worker_id: Optional[str] = None
    status: Optional[str] = None          # ACCEPTED / REJECTED / ERROR
    reason: Optional[str] = None
    verify_ns: int = 0
    failure_history: list = field(default_factory=list)
    enqueue_ns: int = 0
    first_dispatch_ns: int = 0
    dispatch_ns: int = 0
    done_ns: int = 0
    service_ns: int = 0                   # batch RTT of the successful attempt
    recovered: bool = False               # completed after >=1 failed attempt


class JobManager:
    def __init__(self, max_attempts: int = 3):
        self.max_attempts = max_attempts
        self.jobs: dict[str, Job] = {}
        self._pending: Deque[str] = deque()
        self.duplicates_ignored = 0
        self.late_results_accepted = 0
        self.retry_attempts = 0           # number of re-dispatches caused by failures
        self.reassigned_job_ids: set[str] = set()

    # ---- construction ---------------------------------------------------
    def add_jobs(self, jobs: Iterable[Job]) -> None:
        now = time.perf_counter_ns()
        for j in jobs:
            if j.job_id in self.jobs:
                raise ValueError(f"duplicate job_id {j.job_id}")
            j.enqueue_ns = now
            self.jobs[j.job_id] = j
            self._pending.append(j.job_id)

    # ---- dispatch --------------------------------------------------------
    def next_batch(self, n: int, worker_id: Optional[str] = None) -> list[Job]:
        """Pop up to n PENDING jobs. If worker_id is given, jobs that already
        failed on that worker are skipped (kept pending) as long as another
        worker may take them - retried jobs prefer a different worker."""
        batch, skipped = [], []
        while self._pending and len(batch) < n:
            jid = self._pending.popleft()
            job = self.jobs[jid]
            if job.state != PENDING:          # completed late while queued
                continue
            if worker_id is not None and worker_id in job.excluded_workers:
                skipped.append(jid)
                continue
            batch.append(job)
        self._pending.extendleft(reversed(skipped))
        return batch

    def mark_in_flight(self, jobs: Iterable[Job], worker_id: str) -> None:
        now = time.perf_counter_ns()
        for j in jobs:
            j.state = IN_FLIGHT
            j.attempts += 1
            j.last_worker_id = worker_id
            j.dispatch_ns = now
            if not j.first_dispatch_ns:
                j.first_dispatch_ns = now

    # ---- outcomes ----------------------------------------------------------
    def complete(self, job_id: str, worker_id: str, status: str, reason: Optional[str],
                 verify_ns: int, service_ns: int = 0) -> bool:
        """Record a worker verdict. Returns False if ignored as a duplicate."""
        job = self.jobs.get(job_id)
        if job is None:
            self.duplicates_ignored += 1
            return False
        if job.state in (COMPLETED, FAILED):
            self.duplicates_ignored += 1
            return False
        if job.state == PENDING:              # response arrived after we re-queued it
            self.late_results_accepted += 1
        job.state = COMPLETED
        job.worker_id, job.status, job.reason = worker_id, status, reason
        job.verify_ns, job.service_ns = verify_ns, service_ns
        job.done_ns = time.perf_counter_ns()
        job.recovered = bool(job.failure_history)
        return True

    def fail_batch(self, jobs: Iterable[Job], worker_id: str, failure_class: str, retryable: bool = True) -> tuple[list[Job], list[Job]]:
        """A transport/worker failure affected these jobs. Returns
        (requeued, permanently_failed). Jobs already terminal are untouched."""
        requeued, failed = [], []
        for j in jobs:
            if j.state != IN_FLIGHT:
                continue
            j.failure_history.append({"worker_id": worker_id, "class": failure_class, "attempt": j.attempts})
            j.excluded_workers.add(worker_id)
            self.reassigned_job_ids.add(j.job_id)
            if retryable and j.attempts < self.max_attempts:
                j.state = PENDING
                self._pending.appendleft(j.job_id)
                self.retry_attempts += 1
                requeued.append(j)
            else:
                j.state = FAILED
                j.reason = f"{failure_class} after {j.attempts} attempt(s)"
                j.done_ns = time.perf_counter_ns()
                failed.append(j)
        return requeued, failed

    def fail_pending(self, reason: str) -> list[Job]:
        """Give up on every still-pending job (e.g. no worker available)."""
        out = []
        for jid in list(self._pending):
            j = self.jobs[jid]
            if j.state == PENDING:
                j.state, j.reason, j.done_ns = FAILED, reason, time.perf_counter_ns()
                out.append(j)
        self._pending.clear()
        return out

    def relax_exclusions(self) -> None:
        """If every worker is excluded for some pending jobs, allow them again."""
        for jid in self._pending:
            self.jobs[jid].excluded_workers.clear()

    # ---- inspection ------------------------------------------------------
    def counts(self) -> dict:
        c = {PENDING: 0, IN_FLIGHT: 0, COMPLETED: 0, FAILED: 0}
        for j in self.jobs.values():
            c[j.state] += 1
        return c

    def pending_count(self) -> int:
        return sum(1 for jid in self._pending if self.jobs[jid].state == PENDING)

    def all_done(self) -> bool:
        return all(j.state in (COMPLETED, FAILED) for j in self.jobs.values())
