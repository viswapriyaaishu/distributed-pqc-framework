"""SQLite connection + schema. One shared connection guarded by a lock."""
from __future__ import annotations

import sqlite3
import threading
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS experiments(
  experiment_id TEXT PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL, suite_id TEXT,
  status TEXT NOT NULL, algorithm TEXT, workload_id TEXT, config_json TEXT NOT NULL,
  environment_json TEXT, created_at REAL NOT NULL, started_at REAL, finished_at REAL,
  summary_json TEXT, error TEXT);
CREATE TABLE IF NOT EXISTS worker_registrations(
  id INTEGER PRIMARY KEY AUTOINCREMENT, worker_id TEXT NOT NULL, host TEXT, port INTEGER,
  registered_at REAL, reregistration INTEGER, capabilities_json TEXT, machine_json TEXT);
CREATE TABLE IF NOT EXISTS worker_stats(
  experiment_id TEXT NOT NULL, worker_id TEXT NOT NULL, host TEXT, stats_json TEXT NOT NULL,
  PRIMARY KEY(experiment_id, worker_id));
CREATE TABLE IF NOT EXISTS jobs(
  experiment_id TEXT NOT NULL, job_id TEXT NOT NULL, tx_id TEXT, algorithm TEXT,
  expected_valid INTEGER, state TEXT, verdict TEXT, reason TEXT, attempts INTEGER,
  recovered INTEGER, worker_id TEXT, verify_ns INTEGER, service_ns INTEGER,
  queue_wait_ns INTEGER, PRIMARY KEY(experiment_id, job_id));
CREATE TABLE IF NOT EXISTS batches(
  experiment_id TEXT NOT NULL, batch_id TEXT NOT NULL, worker_id TEXT, n_jobs INTEGER,
  request_bytes INTEGER, response_bytes INTEGER, rtt_ns INTEGER, worker_handle_ns INTEGER,
  worker_queue_ns INTEGER, worker_verify_ns INTEGER, network_overhead_ns INTEGER,
  outcome TEXT, failure_class TEXT, sent_at_ns INTEGER, PRIMARY KEY(experiment_id, batch_id));
CREATE TABLE IF NOT EXISTS failure_events(
  id INTEGER PRIMARY KEY AUTOINCREMENT, experiment_id TEXT, ts REAL, kind TEXT, worker_id TEXT, detail TEXT);
CREATE TABLE IF NOT EXISTS algorithm_configs(
  algorithm TEXT PRIMARY KEY, standard TEXT, library TEXT, library_version TEXT,
  public_key_bytes INTEGER, secret_key_bytes INTEGER, signature_bytes INTEGER);
CREATE INDEX IF NOT EXISTS idx_jobs_exp ON jobs(experiment_id);
CREATE INDEX IF NOT EXISTS idx_batches_exp ON batches(experiment_id);
CREATE INDEX IF NOT EXISTS idx_fail_exp ON failure_events(experiment_id);
"""


class Database:
    def __init__(self, path: str | Path):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.conn = sqlite3.connect(self.path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        with self.lock:
            self.conn.execute("PRAGMA journal_mode=WAL")
            self.conn.executescript(SCHEMA)
            self.conn.commit()

    def execute(self, sql: str, params=()):
        with self.lock:
            cur = self.conn.execute(sql, params)
            self.conn.commit()
            return cur

    def executemany(self, sql: str, rows):
        with self.lock:
            self.conn.executemany(sql, rows)
            self.conn.commit()

    def query(self, sql: str, params=()) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.conn.execute(sql, params).fetchall()]

    def close(self):
        with self.lock:
            self.conn.close()
