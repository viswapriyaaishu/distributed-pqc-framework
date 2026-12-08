"""Pydantic wire models (protocol version 1)."""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from .. import PROTOCOL_VERSION


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class VerifyJob(_Strict):
    """Everything a worker receives for one verification. No secret keys, no
    ground-truth label."""
    job_id: str = Field(min_length=1, max_length=200)
    experiment_id: str = Field(min_length=1, max_length=200)
    tx_id: str = Field(min_length=1, max_length=200)
    algorithm: str = Field(min_length=1, max_length=40)
    public_key_b64: str
    message_b64: str
    signature_b64: str


class VerifyBatchRequest(_Strict):
    protocol_version: int = PROTOCOL_VERSION
    batch_id: str = Field(min_length=1, max_length=200)
    experiment_id: str = Field(min_length=1, max_length=200)
    jobs: list[VerifyJob] = Field(min_length=1, max_length=1000)


class JobResult(_Strict):
    job_id: str
    tx_id: str
    status: Literal["ACCEPTED", "REJECTED", "ERROR"]
    reason: Optional[str] = None
    verify_ns: int = 0            # crypto-only (decode excluded, key parse included)
    duplicate: bool = False       # served from the worker's idempotency cache


class VerifyBatchResponse(_Strict):
    batch_id: str
    worker_id: str
    results: list[JobResult]
    worker_queue_ns: int          # waiting for the verification executor
    worker_handle_ns: int         # whole handler time on the worker
    worker_verify_total_ns: int   # sum of per-job crypto time


class Capabilities(_Strict):
    algorithms: list[str]
    cpu_count_logical: int
    cpu_count_physical: Optional[int] = None
    verify_processes: int = 1
    calibration_verifies_per_sec: dict[str, float] = Field(default_factory=dict)
    max_batch_jobs: int = 1000
    fault_injection_enabled: bool = False


class MachineInfo(_Strict):
    hostname: str = ""
    os: str = ""
    cpu_model: str = ""
    ram_total_mb: int = 0
    python: str = ""
    libraries: dict[str, str] = Field(default_factory=dict)


class RegisterRequest(_Strict):
    protocol_version: int = PROTOCOL_VERSION
    worker_id: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9_.\-]+$")
    host: Optional[str] = None     # advertised address; coordinator falls back to peer IP
    port: int = Field(ge=1, le=65535)
    capabilities: Capabilities
    machine: MachineInfo = Field(default_factory=MachineInfo)


class RegisterResponse(_Strict):
    accepted: bool
    worker_id: str
    status: str
    reachable: bool
    detail: str = ""
    heartbeat_interval_s: float
    coordinator_time: float


class HeartbeatRequest(_Strict):
    worker_id: str
    cpu_percent: float = 0.0
    mem_percent: float = 0.0
    mem_rss_mb: float = 0.0
    outstanding_jobs: int = 0
    jobs_processed: int = 0
    uptime_s: float = 0.0


class HeartbeatResponse(_Strict):
    known: bool
    status: str = ""
    coordinator_time: float = 0.0


class FaultRequest(_Strict):
    mode: Literal["crash", "drop", "hang", "delay", "partition", "clear"]
    count: int = Field(default=1, ge=0, le=1_000_000)       # requests affected (drop/hang/delay)
    delay_ms: int = Field(default=0, ge=0, le=600_000)
    duration_s: float = Field(default=0.0, ge=0.0, le=3600.0)  # partition length
