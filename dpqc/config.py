"""Configuration: config/default.yaml, overridden by DPQC_* environment
variables, overridden by CLI flags. No IP address is hard-coded."""
from __future__ import annotations

import os
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = ROOT / "config" / "default.yaml"


@dataclass
class Settings:
    # networking
    coordinator_host: str = "0.0.0.0"
    coordinator_port: int = 8000
    coordinator_url: str = "http://127.0.0.1:8000"   # what workers/CLIs call
    worker_host: str = "0.0.0.0"
    worker_port: int = 9001
    auth_token: str = ""
    # liveness
    heartbeat_interval_s: float = 2.0
    heartbeat_timeout_s: float = 6.0
    probe_cooldown_s: float = 4.0
    failure_threshold: int = 2
    # dispatch
    scheduling_policy: str = "least_outstanding"
    batch_size: int = 10
    max_inflight_batches_per_worker: int = 2
    max_attempts: int = 3
    request_timeout_s: float = 30.0
    worker_wait_timeout_s: float = 30.0
    # storage
    db_path: str = "results/dpqc.sqlite3"
    results_dir: str = "results"
    cors_origins: list[str] = field(default_factory=lambda: ["http://localhost:8501", "http://127.0.0.1:8501"])

    def validate(self) -> "Settings":
        from .distributed.protocol import SCHEDULING_POLICIES
        if self.scheduling_policy not in SCHEDULING_POLICIES:
            raise ValueError(f"scheduling_policy must be one of {SCHEDULING_POLICIES}")
        if self.heartbeat_timeout_s <= self.heartbeat_interval_s:
            raise ValueError("heartbeat_timeout_s must exceed heartbeat_interval_s")
        return self


def _coerce(value: Any, template: Any) -> Any:
    if isinstance(template, bool):
        return str(value).lower() in ("1", "true", "yes")
    if isinstance(template, int):
        return int(value)
    if isinstance(template, float):
        return float(value)
    if isinstance(template, list):
        return [v.strip() for v in value.split(",")] if isinstance(value, str) else list(value)
    return str(value)


def load_settings(path: str | os.PathLike | None = None, overrides: dict[str, Any] | None = None) -> Settings:
    s = Settings()
    cfg_path = Path(path) if path else Path(os.environ.get("DPQC_CONFIG", DEFAULT_CONFIG))
    if cfg_path.exists():
        data = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
        for f in fields(Settings):
            if f.name in data:
                setattr(s, f.name, _coerce(data[f.name], getattr(s, f.name)))
    for f in fields(Settings):
        env = os.environ.get("DPQC_" + f.name.upper())
        if env not in (None, ""):
            setattr(s, f.name, _coerce(env, getattr(s, f.name)))
    for k, v in (overrides or {}).items():
        if v is not None and hasattr(s, k):
            setattr(s, k, v)
    return s.validate()
