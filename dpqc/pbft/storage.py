
"""Independent durable SQLite storage for a single PBFT replica."""
from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator


class PBFTStorageError(RuntimeError):
    """Raised when PBFT storage operations fail."""


SCHEMA = """
CREATE TABLE IF NOT EXISTS pbft_state (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    replica_id TEXT NOT NULL,
    membership_epoch INTEGER NOT NULL,
    current_view INTEGER NOT NULL DEFAULT 0,
    next_sequence INTEGER NOT NULL DEFAULT 1,
    low_watermark INTEGER NOT NULL DEFAULT 0,
    high_watermark INTEGER NOT NULL DEFAULT 1000,
    last_executed INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS pbft_messages (
    message_hash TEXT PRIMARY KEY,
    message_type TEXT NOT NULL,
    sender TEXT NOT NULL,
    membership_epoch INTEGER NOT NULL,
    view_number INTEGER,
    sequence_number INTEGER,
    request_digest TEXT,
    message_json TEXT NOT NULL,
    received_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_pbft_messages_slot
ON pbft_messages(view_number, sequence_number);

CREATE INDEX IF NOT EXISTS idx_pbft_messages_sender
ON pbft_messages(sender, view_number, sequence_number);

CREATE INDEX IF NOT EXISTS idx_pbft_messages_type
ON pbft_messages(message_type);

CREATE TABLE IF NOT EXISTS pbft_requests (
    client_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    request_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'RECEIVED',
    sequence_number INTEGER,
    result_json TEXT,
    first_seen_at REAL NOT NULL,
    PRIMARY KEY (client_id, request_id)
);

CREATE TABLE IF NOT EXISTS pbft_slots (
    view_number INTEGER NOT NULL,
    sequence_number INTEGER NOT NULL,
    request_digest TEXT NOT NULL,
    pre_prepare_json TEXT NOT NULL,
    prepared INTEGER NOT NULL DEFAULT 0,
    committed INTEGER NOT NULL DEFAULT 0,
    executed INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (view_number, sequence_number)
);

CREATE TABLE IF NOT EXISTS pbft_local_votes (
    replica_id TEXT NOT NULL,
    membership_epoch INTEGER NOT NULL,
    view_number INTEGER NOT NULL,
    sequence_number INTEGER NOT NULL,
    message_type TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    message_hash TEXT NOT NULL,
    created_at REAL NOT NULL,
    PRIMARY KEY (
        replica_id,
        membership_epoch,
        view_number,
        sequence_number,
        message_type
    )
);

CREATE TABLE IF NOT EXISTS pbft_checkpoints (
    sequence_number INTEGER PRIMARY KEY,
    state_digest TEXT NOT NULL,
    certificate_json TEXT,
    stable INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);

-- A replica can issue only one CHECKPOINT digest per epoch and sequence.
CREATE TABLE IF NOT EXISTS pbft_checkpoint_votes (
    replica_id TEXT NOT NULL,
    membership_epoch INTEGER NOT NULL,
    sequence_number INTEGER NOT NULL,
    state_digest TEXT NOT NULL,
    message_hash TEXT NOT NULL,
    created_at REAL NOT NULL,
    PRIMARY KEY (
        replica_id,
        membership_epoch,
        sequence_number
    )
);

-- A replica can issue only one VIEW-CHANGE digest for a target view.
CREATE TABLE IF NOT EXISTS pbft_view_change_votes (
    replica_id TEXT NOT NULL,
    membership_epoch INTEGER NOT NULL,
    target_view INTEGER NOT NULL,
    message_hash TEXT NOT NULL,
    payload_digest TEXT NOT NULL,
    created_at REAL NOT NULL,
    PRIMARY KEY (
        replica_id,
        membership_epoch,
        target_view
    )
);

-- A replica stores one accepted NEW-VIEW certificate per view.
CREATE TABLE IF NOT EXISTS pbft_new_views (
    membership_epoch INTEGER NOT NULL,
    view_number INTEGER NOT NULL,
    primary_replica_id TEXT NOT NULL,
    message_hash TEXT NOT NULL,
    message_json TEXT NOT NULL,
    accepted_at REAL NOT NULL,
    PRIMARY KEY (
        membership_epoch,
        view_number
    )
);
"""


class PBFTStorage:
    """A local SQLite database owned by one PBFT replica."""

    def __init__(self, path: str | Path):
        self.path = str(path)

        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)

        self.lock = threading.RLock()
        self.conn = sqlite3.connect(
            self.path,
            check_same_thread=False,
            isolation_level=None,
            timeout=30.0,
        )
        self.conn.row_factory = sqlite3.Row

        with self.lock:
            self.conn.execute("PRAGMA busy_timeout = 30000")
            self.conn.execute("PRAGMA foreign_keys = ON")

            if self.path != ":memory:":
                self.conn.execute("PRAGMA journal_mode = WAL")
                self.conn.execute("PRAGMA synchronous = FULL")

            self.conn.executescript(SCHEMA)

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Run a group of database operations atomically."""
        with self.lock:
            try:
                self.conn.execute("BEGIN IMMEDIATE")
                yield self.conn
                self.conn.execute("COMMIT")
            except BaseException:
                if self.conn.in_transaction:
                    self.conn.execute("ROLLBACK")
                raise

    def query(self, sql: str, params: tuple = ()) -> list[dict]:
        with self.lock:
            rows = self.conn.execute(sql, params).fetchall()
            return [dict(row) for row in rows]

    def close(self) -> None:
        with self.lock:
            self.conn.close()
