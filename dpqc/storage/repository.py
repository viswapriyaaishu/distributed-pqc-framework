"""Persistence API. Experiments are append-only: creating an experiment with
an existing id raises (never silently overwritten)."""
from __future__ import annotations

import json
import secrets
import time
from typing import Optional

from .database import Database


def new_experiment_id() -> str:
    return time.strftime("exp-%Y%m%d-%H%M%S-", time.gmtime()) + secrets.token_hex(3)


class Repository:
    def __init__(self, db: Database):
        self.db = db

    # ---- experiments ------------------------------------------------------
    def create_experiment(self, experiment_id: str, config: dict, environment: dict) -> None:
        import sqlite3
        try:
            self.db.execute(
                "INSERT INTO experiments(experiment_id,name,kind,suite_id,status,algorithm,config_json,"
                "environment_json,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                (experiment_id, config["name"], config["kind"], config.get("suite_id"), "PENDING",
                 config["algorithm"], json.dumps(config), json.dumps(environment), time.time()))
        except sqlite3.IntegrityError as exc:
            raise ValueError(f"experiment {experiment_id} already exists (refusing to overwrite)") from exc

    def update_experiment(self, experiment_id: str, **fields) -> None:
        sets, vals = [], []
        for k, v in fields.items():
            if k in ("summary", "environment"):
                k, v = k + "_json", json.dumps(v)
            sets.append(f"{k}=?")
            vals.append(v)
        self.db.execute(f"UPDATE experiments SET {','.join(sets)} WHERE experiment_id=?", (*vals, experiment_id))

    def get_experiment(self, experiment_id: str) -> Optional[dict]:
        rows = self.db.query("SELECT * FROM experiments WHERE experiment_id=?", (experiment_id,))
        return self._decode(rows[0]) if rows else None

    def list_experiments(self, kind: str | None = None, suite_id: str | None = None, limit: int = 500) -> list[dict]:
        sql, p = "SELECT * FROM experiments WHERE 1=1", []
        if kind:
            sql += " AND kind=?"; p.append(kind)
        if suite_id:
            sql += " AND suite_id=?"; p.append(suite_id)
        rows = self.db.query(sql + " ORDER BY created_at DESC LIMIT ?", (*p, limit))
        return [self._decode(r) for r in rows]

    @staticmethod
    def _decode(row: dict) -> dict:
        for col in ("config_json", "environment_json", "summary_json"):
            if row.get(col):
                row[col[:-5]] = json.loads(row.pop(col))
            else:
                row.pop(col, None)
        return row

    def find_baseline(self, workload_id: str, algorithm: str) -> Optional[dict]:
        rows = self.db.query("SELECT * FROM experiments WHERE kind='baseline' AND status='COMPLETED' "
                             "AND workload_id=? AND algorithm=? ORDER BY finished_at DESC LIMIT 1",
                             (workload_id, algorithm))
        return self._decode(rows[0]) if rows else None

    # ---- bulk result tables ---------------------------------------------------
    def save_jobs(self, experiment_id: str, jobs) -> None:
        rows = []
        for j in jobs:
            queue_wait = max(0, j.first_dispatch_ns - j.enqueue_ns) if j.first_dispatch_ns else None
            rows.append((experiment_id, j.job_id, j.tx_id, j.algorithm, int(j.expected_valid), j.state, j.status,
                         j.reason, j.attempts, int(j.recovered), j.worker_id, j.verify_ns, j.service_ns, queue_wait))
        self.db.executemany("INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)

    def save_batches(self, experiment_id: str, batches: list[dict]) -> None:
        self.db.executemany(
            "INSERT INTO batches VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [(experiment_id, b["batch_id"], b["worker_id"], b["n_jobs"], b["request_bytes"], b["response_bytes"],
              b["rtt_ns"], b["worker_handle_ns"], b["worker_queue_ns"], b["worker_verify_ns"],
              b["network_overhead_ns"], b["outcome"], b.get("failure_class"), b["sent_at_ns"]) for b in batches])

    def save_failure_events(self, experiment_id: str, events: list[dict]) -> None:
        self.db.executemany("INSERT INTO failure_events(experiment_id,ts,kind,worker_id,detail) VALUES(?,?,?,?,?)",
                            [(experiment_id, e["ts"], e["kind"], e["worker_id"], e.get("detail", "")) for e in events])

    def save_worker_stats(self, experiment_id: str, stats: list[dict]) -> None:
        self.db.executemany("INSERT INTO worker_stats VALUES(?,?,?,?)",
                            [(experiment_id, s["worker_id"], s.get("host"), json.dumps(s)) for s in stats])

    def record_registration(self, worker_id, host, port, capabilities, machine, rereg: bool) -> None:
        self.db.execute("INSERT INTO worker_registrations(worker_id,host,port,registered_at,reregistration,"
                        "capabilities_json,machine_json) VALUES(?,?,?,?,?,?,?)",
                        (worker_id, host, port, time.time(), int(rereg), json.dumps(capabilities), json.dumps(machine)))

    def seed_algorithm_configs(self) -> None:
        from importlib import metadata
        from ..crypto import ALGORITHMS, get_provider
        for a in ALGORITHMS:
            p = get_provider(a)
            if a == "Ed25519":
                lib = "cryptography"
            elif a.startswith("ML-DSA-"):
                lib = "pqcrypto"
            else:
                lib = "falcon-python"
            try:
                ver = metadata.version(lib)
            except metadata.PackageNotFoundError:
                ver = "unknown"
            self.db.execute("INSERT OR REPLACE INTO algorithm_configs VALUES(?,?,?,?,?,?,?)",
                            (a, p.standard, lib, ver, p.get_public_key_size(), p.get_secret_key_size(),
                             p.get_signature_size()))

    # ---- reads ---------------------------------------------------------------
    def table(self, name: str, experiment_id: str | None = None) -> list[dict]:
        allowed = {"jobs", "batches", "failure_events", "worker_stats", "experiments", "worker_registrations",
                   "algorithm_configs"}
        if name not in allowed:
            raise ValueError(f"unknown table {name}")
        if experiment_id and name not in ("worker_registrations", "algorithm_configs"):
            return self.db.query(f"SELECT * FROM {name} WHERE experiment_id=?", (experiment_id,))
        return self.db.query(f"SELECT * FROM {name}")

    def get_job(self, job_id: str) -> list[dict]:
        return self.db.query("SELECT * FROM jobs WHERE job_id=?", (job_id,))
