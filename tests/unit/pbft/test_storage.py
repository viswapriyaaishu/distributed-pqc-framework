import sqlite3

import pytest

from dpqc.pbft.storage import PBFTStorage


def test_storage_creates_database_and_schema(tmp_path):
    db_path = tmp_path / "replica.sqlite3"

    storage = PBFTStorage(db_path)

    tables = {
        row["name"]
        for row in storage.query(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        )
    }

    assert {
        "pbft_state",
        "pbft_messages",
        "pbft_requests",
        "pbft_slots",
        "pbft_checkpoints",
        "pbft_local_votes",
    }.issubset(tables)

    storage.close()


def test_file_storage_uses_wal_mode(tmp_path):
    db_path = tmp_path / "replica.sqlite3"
    storage = PBFTStorage(db_path)

    result = storage.query("PRAGMA journal_mode")

    assert result[0]["journal_mode"].lower() == "wal"

    storage.close()


def test_storage_persists_data_after_reopening(tmp_path):
    db_path = tmp_path / "replica.sqlite3"

    storage = PBFTStorage(db_path)
    with storage.transaction() as conn:
        conn.execute(
            """
            INSERT INTO pbft_state (
                singleton, replica_id, membership_epoch
            )
            VALUES (1, 'replica-1', 1)
            """
        )
    storage.close()

    reopened = PBFTStorage(db_path)
    rows = reopened.query(
        "SELECT replica_id, membership_epoch FROM pbft_state"
    )

    assert rows == [
        {"replica_id": "replica-1", "membership_epoch": 1}
    ]

    reopened.close()


def test_transaction_rolls_back_on_error(tmp_path):
    db_path = tmp_path / "replica.sqlite3"
    storage = PBFTStorage(db_path)

    with pytest.raises(RuntimeError, match="force rollback"):
        with storage.transaction() as conn:
            conn.execute(
                """
                INSERT INTO pbft_state (
                    singleton, replica_id, membership_epoch
                )
                VALUES (1, 'replica-1', 1)
                """
            )
            raise RuntimeError("force rollback")

    assert storage.query("SELECT * FROM pbft_state") == []

    storage.close()


def test_storage_rejects_duplicate_singleton_state(tmp_path):
    storage = PBFTStorage(tmp_path / "replica.sqlite3")

    with storage.transaction() as conn:
        conn.execute(
            """
            INSERT INTO pbft_state (
                singleton, replica_id, membership_epoch
            )
            VALUES (1, 'replica-1', 1)
            """
        )

    with pytest.raises(sqlite3.IntegrityError):
        with storage.transaction() as conn:
            conn.execute(
                """
                INSERT INTO pbft_state (
                    singleton, replica_id, membership_epoch
                )
                VALUES (1, 'replica-2', 1)
                """
            )

    rows = storage.query("SELECT replica_id FROM pbft_state")
    assert rows == [{"replica_id": "replica-1"}]

    storage.close()

def test_transaction_rolls_back_on_keyboard_interrupt(tmp_path):
    db_path = tmp_path / "replica.sqlite3"
    storage = PBFTStorage(db_path)

    with pytest.raises(KeyboardInterrupt):
        with storage.transaction() as conn:
            conn.execute(
                """
                INSERT INTO pbft_state (
                    singleton, replica_id, membership_epoch
                )
                VALUES (1, 'replica-1', 1)
                """
            )
            raise KeyboardInterrupt()

    assert storage.query("SELECT * FROM pbft_state") == []

    storage.close()