"""Experiment configuration (pydantic; validated at the API boundary)."""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..crypto import ALGORITHMS
from ..distributed.protocol import SCHEDULING_POLICIES


class FaultSpec(BaseModel):
    """Coordinator-triggered failure injection on one worker (needs the worker
    to be started with --enable-fault-injection)."""
    model_config = ConfigDict(extra="forbid")
    worker_id: Optional[str] = None            # default: first participating worker
    mode: Literal["crash", "drop", "hang", "delay", "partition"] = "crash"
    after_completed_jobs: Optional[int] = Field(default=None, ge=0)
    after_seconds: Optional[float] = Field(default=None, ge=0)
    count: int = Field(default=1000, ge=0)
    delay_ms: int = Field(default=0, ge=0)
    duration_s: float = Field(default=0.0, ge=0)

    @model_validator(mode="after")
    def _trigger(self):
        if self.after_completed_jobs is None and self.after_seconds is None:
            self.after_completed_jobs = 0
        return self


class ExperimentConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = "experiment"
    kind: Literal["baseline", "distributed"] = "distributed"
    algorithm: str = "Ed25519"
    n_transactions: int = Field(default=1000, ge=1, le=200_000)
    invalid_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    tamper_modes: list[Literal["message", "signature"]] = Field(default_factory=lambda: ["message", "signature"])
    seed: int = 12345
    num_signers: int = Field(default=16, ge=1, le=10_000)
    # distribution
    num_workers: Optional[int] = Field(default=None, ge=1)
    worker_ids: Optional[list[str]] = None
    scheduling_policy: str = "least_outstanding"
    batch_size: int = Field(default=10, ge=1, le=1000)
    max_inflight_batches_per_worker: int = Field(default=2, ge=1, le=64)
    max_attempts: int = Field(default=3, ge=1, le=20)
    request_timeout_s: float = Field(default=30.0, gt=0)
    worker_wait_timeout_s: float = Field(default=30.0, gt=0)
    fault: Optional[FaultSpec] = None
    suite_id: Optional[str] = None
    notes: str = ""
    reuse_workload: bool = True

    @model_validator(mode="after")
    def _check(self):
        if self.algorithm not in ALGORITHMS:
            raise ValueError(f"algorithm must be one of {ALGORITHMS}")
        if self.scheduling_policy not in SCHEDULING_POLICIES:
            raise ValueError(f"scheduling_policy must be one of {SCHEDULING_POLICIES}")
        return self

    def workload_key(self) -> dict:
        """Parameters that fully determine the workload (cache identity)."""
        return {"algorithm": self.algorithm, "n": self.n_transactions, "invalid_pct": self.invalid_pct,
                "tamper_modes": sorted(self.tamper_modes), "seed": self.seed, "num_signers": self.num_signers}
