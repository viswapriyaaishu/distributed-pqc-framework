import base64

import pytest

from dpqc.pbft.authentication import (
    generate_replica_identity,
    sign_pbft_message,
)
from dpqc.pbft.membership import ReplicaMember, ReplicaMembership
from dpqc.pbft.repository import (
    PBFTIdentityMismatch,
    PBFTRepositoryError,
    PBFTLocalVoteConflict,
    PBFTNewViewConflict,
    PBFTRepository,
    PBFTStateRegression,
    PBFTViewChangeConflict,
)
from dpqc.pbft.storage import PBFTStorage


def make_membership(epoch=1, first_identity=None):
    identities = [
        first_identity or generate_replica_identity("replica-1", "Ed25519"),
        generate_replica_identity("replica-2", "Ed25519"),
        generate_replica_identity("replica-3", "Ed25519"),
        generate_replica_identity("replica-4", "Ed25519"),
    ]

    members = [
        ReplicaMember(
            identity=identity.public_identity,
            host="127.0.0.1",
            port=9001 + index,
        )
        for index, identity in enumerate(identities)
    ]

    return ReplicaMembership(
        members,
        epoch=epoch,
        max_byzantine=1,
    ), identities


def make_prepare(identity, digest="a" * 64, epoch=1):
    payload = {
        "membership_epoch": epoch,
        "view": 0,
        "sequence": 1,
        "request_digest": digest,
    }
    return sign_pbft_message(identity, "PREPARE", payload)


def make_repository(path, membership=None, epoch=1):
    if membership is None:
        membership, identities = make_membership(epoch=epoch)
    else:
        identities = None

    storage = PBFTStorage(path)
    repository = PBFTRepository(
        storage,
        membership=membership,
        replica_id="replica-1",
    )
    return storage, repository, identities


def test_repository_initializes_replica_state(tmp_path):
    storage, repository, identities = make_repository(
        tmp_path / "replica.sqlite3"
    )

    state = repository.get_state()

    assert state["replica_id"] == "replica-1"
    assert state["membership_epoch"] == 1
    assert state["current_view"] == 0
    assert state["next_sequence"] == 1
    assert state["last_executed"] == 0

    storage.close()


def test_repository_rejects_different_replica_id(tmp_path):
    membership, _ = make_membership()
    storage = PBFTStorage(tmp_path / "replica.sqlite3")

    PBFTRepository(
        storage,
        membership=membership,
        replica_id="replica-1",
    )
    storage.close()

    reopened = PBFTStorage(tmp_path / "replica.sqlite3")

    with pytest.raises(PBFTIdentityMismatch):
        PBFTRepository(
            reopened,
            membership=membership,
            replica_id="replica-2",
        )

    reopened.close()


def test_repository_rejects_different_membership_epoch(tmp_path):
    membership_one, _ = make_membership(epoch=1)
    membership_two, _ = make_membership(epoch=2)

    storage = PBFTStorage(tmp_path / "replica.sqlite3")
    PBFTRepository(
        storage,
        membership=membership_one,
        replica_id="replica-1",
    )
    storage.close()

    reopened = PBFTStorage(tmp_path / "replica.sqlite3")

    with pytest.raises(PBFTIdentityMismatch):
        PBFTRepository(
            reopened,
            membership=membership_two,
            replica_id="replica-1",
        )

    reopened.close()


def test_repository_rejects_local_replica_not_in_membership(tmp_path):
    membership, _ = make_membership()
    storage = PBFTStorage(tmp_path / "replica.sqlite3")

    with pytest.raises(PBFTIdentityMismatch):
        PBFTRepository(
            storage,
            membership=membership,
            replica_id="replica-unknown",
        )

    storage.close()


def test_append_verified_message_is_idempotent(tmp_path):
    storage, repository, identities = make_repository(
        tmp_path / "replica.sqlite3"
    )
    message = make_prepare(identities[0])

    assert repository.append_verified_message(message) is True
    assert repository.append_verified_message(message) is False
    assert repository.get_message_count() == 1

    storage.close()


def test_equivocation_messages_are_both_retained(tmp_path):
    storage, repository, identities = make_repository(
        tmp_path / "replica.sqlite3"
    )

    first = make_prepare(identities[0], digest="a" * 64)
    second = make_prepare(identities[0], digest="b" * 64)

    assert repository.append_verified_message(first) is True
    assert repository.append_verified_message(second) is True

    messages = repository.get_messages(
        view=0,
        sequence=1,
        message_type="PREPARE",
    )

    assert len(messages) == 2
    assert {item["request_digest"] for item in messages} == {
        "a" * 64,
        "b" * 64,
    }

    storage.close()


def test_repository_rejects_tampered_signed_message(tmp_path):
    storage, repository, identities = make_repository(
        tmp_path / "replica.sqlite3"
    )

    message = make_prepare(identities[0])
    message["payload"]["sequence"] = 2

    with pytest.raises(PBFTIdentityMismatch):
        repository.append_verified_message(message)

    assert repository.get_message_count() == 0
    storage.close()


def test_repository_rejects_unknown_sender(tmp_path):
    storage, repository, _ = make_repository(
        tmp_path / "replica.sqlite3"
    )

    unknown_identity = generate_replica_identity(
        "replica-unknown",
        "Ed25519",
    )
    message = make_prepare(unknown_identity)

    with pytest.raises(PBFTIdentityMismatch):
        repository.append_verified_message(message)

    assert repository.get_message_count() == 0
    storage.close()


def test_repository_rejects_wrong_authentication_algorithm(tmp_path):
    storage, repository, identities = make_repository(
        tmp_path / "replica.sqlite3"
    )

    message = make_prepare(identities[0])
    message["algorithm"] = "ML-DSA-44"

    with pytest.raises(PBFTIdentityMismatch):
        repository.append_verified_message(message)

    assert repository.get_message_count() == 0
    storage.close()


def test_message_log_survives_reopening(tmp_path):
    db_path = tmp_path / "replica.sqlite3"
    storage, repository, identities = make_repository(db_path)

    assert repository.append_verified_message(
        make_prepare(identities[0])
    )
    storage.close()

    reopened_storage, reopened_repository, _ = make_repository(db_path)

    assert reopened_repository.get_message_count() == 1
    stored = reopened_repository.get_messages()

    assert stored[0]["sender"] == "replica-1"
    assert stored[0]["message_type"] == "PREPARE"

    reopened_storage.close()


def test_protocol_state_survives_reopening(tmp_path):
    db_path = tmp_path / "replica.sqlite3"
    storage, repository, _ = make_repository(db_path)

    repository.advance_protocol_state(
        current_view=2,
        next_sequence=15,
        low_watermark=10,
        high_watermark=1010,
        last_executed=9,
    )
    storage.close()

    reopened_storage, reopened_repository, _ = make_repository(db_path)
    state = reopened_repository.get_state()

    assert state["current_view"] == 2
    assert state["next_sequence"] == 15
    assert state["low_watermark"] == 10
    assert state["high_watermark"] == 1010
    assert state["last_executed"] == 9

    reopened_storage.close()


def test_protocol_state_cannot_move_backwards(tmp_path):
    storage, repository, _ = make_repository(
        tmp_path / "replica.sqlite3"
    )

    repository.advance_protocol_state(current_view=3)

    with pytest.raises(PBFTStateRegression):
        repository.advance_protocol_state(current_view=2)

    assert repository.get_state()["current_view"] == 3
    storage.close()


def test_invalid_watermark_range_is_rejected(tmp_path):
    storage, repository, _ = make_repository(
        tmp_path / "replica.sqlite3"
    )

    with pytest.raises(ValueError):
        repository.advance_protocol_state(
            low_watermark=1000,
            high_watermark=1000,
        )

    assert repository.get_state()["low_watermark"] == 0
    storage.close()


def test_message_from_another_epoch_is_rejected(tmp_path):
    storage, repository, identities = make_repository(
        tmp_path / "replica.sqlite3",
        epoch=1,
    )

    message = make_prepare(identities[0], epoch=2)

    with pytest.raises(PBFTIdentityMismatch):
        repository.append_verified_message(message)

    assert repository.get_message_count() == 0
    storage.close()


def test_replica_private_key_is_not_persisted(tmp_path):
    storage, repository, identities = make_repository(
        tmp_path / "replica.sqlite3"
    )

    identity = identities[0]
    repository.append_verified_message(make_prepare(identity))

    stored_text = str(repository.get_messages())
    private_key_b64 = base64.b64encode(
        identity.secret_key
    ).decode("ascii")

    assert private_key_b64 not in stored_text
    assert "secret_key" not in stored_text

    storage.close()


def test_local_vote_repeated_request_returns_original_message(tmp_path):
    storage, repository, identities = make_repository(
        tmp_path / "replica.sqlite3"
    )

    first = make_prepare(identities[0])
    returned_first = repository.record_local_vote(first)
    returned_second = repository.record_local_vote(first)

    assert returned_first == first
    assert returned_second == returned_first
    assert repository.get_message_count() == 1

    votes = storage.query("SELECT * FROM pbft_local_votes")
    assert len(votes) == 1
    assert votes[0]["request_digest"] == "a" * 64

    storage.close()


def test_local_vote_rejects_conflicting_digest(tmp_path):
    storage, repository, identities = make_repository(
        tmp_path / "replica.sqlite3"
    )

    first = make_prepare(identities[0], digest="a" * 64)
    conflicting = make_prepare(identities[0], digest="b" * 64)

    repository.record_local_vote(first)

    with pytest.raises(PBFTLocalVoteConflict):
        repository.record_local_vote(conflicting)

    votes = storage.query("SELECT * FROM pbft_local_votes")
    assert len(votes) == 1
    assert votes[0]["request_digest"] == "a" * 64

    # A rejected conflicting local vote must not enter the message log.
    messages = repository.get_messages(
        view=0,
        sequence=1,
        message_type="PREPARE",
    )
    assert len(messages) == 1
    assert messages[0]["request_digest"] == "a" * 64

    storage.close()


def test_local_vote_survives_reopening(tmp_path):
    db_path = tmp_path / "replica.sqlite3"
    membership, identities = make_membership()

    storage, repository, _ = make_repository(
        db_path,
        membership=membership,
    )

    original = make_prepare(identities[0], digest="a" * 64)
    repository.record_local_vote(original)
    storage.close()

    reopened_storage, reopened_repository, _ = make_repository(
        db_path,
        membership=membership,
    )

    returned = reopened_repository.record_local_vote(original)

    assert returned == original

    votes = reopened_storage.query("SELECT * FROM pbft_local_votes")
    assert len(votes) == 1
    assert votes[0]["message_hash"]

    reopened_storage.close()


def test_local_vote_rejects_conflict_after_reopening(tmp_path):
    db_path = tmp_path / "replica.sqlite3"
    membership, identities = make_membership()

    storage, repository, _ = make_repository(
        db_path,
        membership=membership,
    )

    repository.record_local_vote(
        make_prepare(identities[0], digest="a" * 64)
    )
    storage.close()

    reopened_storage, reopened_repository, _ = make_repository(
        db_path,
        membership=membership,
    )

    conflicting = make_prepare(
        identities[0],
        digest="b" * 64,
    )

    with pytest.raises(PBFTLocalVoteConflict):
        reopened_repository.record_local_vote(conflicting)

    votes = reopened_storage.query("SELECT * FROM pbft_local_votes")
    assert len(votes) == 1
    assert votes[0]["request_digest"] == "a" * 64

    reopened_storage.close()


def test_local_vote_and_message_roll_back_atomically(tmp_path):
    storage, repository, identities = make_repository(
        tmp_path / "replica.sqlite3"
    )

    message = make_prepare(identities[0])

    with storage.transaction() as conn:
        conn.execute(
            """
            CREATE TRIGGER reject_pbft_message
            BEFORE INSERT ON pbft_messages
            BEGIN
                SELECT RAISE(ABORT, 'forced message insertion failure');
            END;
            """
        )

    with pytest.raises(Exception, match="forced message insertion failure"):
        repository.record_local_vote(message)

    assert storage.query("SELECT * FROM pbft_local_votes") == []
    assert repository.get_message_count() == 0

    storage.close()


def make_view_change(
    identity,
    membership,
    *,
    new_view=1,
    checkpoint_digest=None,
    checkpoint_sequence=0,
    checkpoint_messages=None,
    epoch=None,
):
    if epoch is None:
        epoch = membership.epoch

    if checkpoint_digest is None:
        checkpoint_digest = membership.genesis_digest

    if checkpoint_messages is None:
        checkpoint_messages = []

    payload = {
        "membership_epoch": epoch,
        "new_view": new_view,
        "stable_checkpoint": {
            "membership_epoch": epoch,
            "sequence": checkpoint_sequence,
            "state_digest": checkpoint_digest,
            "checkpoint_messages": checkpoint_messages,
        },
        "prepared_certificates": [],
    }
    return sign_pbft_message(identity, "VIEW-CHANGE", payload)


def test_local_view_change_repeated_request_returns_original_message(tmp_path):
    storage, repository, identities = make_repository(
        tmp_path / "replica.sqlite3"
    )

    original = make_view_change(identities[0], repository.membership)

    first = repository.record_local_view_change(original)
    second = repository.record_local_view_change(original)

    assert first == original
    assert second == first
    assert repository.get_message_count() == 1

    votes = storage.query("SELECT * FROM pbft_view_change_votes")
    assert len(votes) == 1
    assert votes[0]["target_view"] == 1

    stored = repository.get_view_change_messages(1)
    assert len(stored) == 1
    assert stored[0] == original

    storage.close()


def test_local_view_change_rejects_unpersisted_non_genesis_checkpoint(
    tmp_path,
):
    storage, repository, identities = make_repository(
        tmp_path / "replica.sqlite3"
    )

    digest = "a" * 64

    checkpoint_messages = [
        sign_pbft_message(
            identity,
            "CHECKPOINT",
            {
                "membership_epoch": repository.membership.epoch,
                "sequence": 1,
                "state_digest": digest,
            },
        )
        for identity in identities[1:]
    ]

    message = make_view_change(
        identities[0],
        repository.membership,
        checkpoint_digest=digest,
        checkpoint_sequence=1,
        checkpoint_messages=checkpoint_messages,
    )

    with pytest.raises(
        PBFTRepositoryError,
        match="not locally persisted and stable",
    ):
        repository.record_local_view_change(message)

    assert storage.query(
        "SELECT * FROM pbft_view_change_votes"
    ) == []

    assert repository.get_view_change_messages(1) == []
    assert repository.get_message_count() == 0

    storage.close()


def test_local_view_change_survives_reopening(tmp_path):
    db_path = tmp_path / "replica.sqlite3"
    membership, identities = make_membership()

    storage, repository, _ = make_repository(
        db_path,
        membership=membership,
    )

    original = make_view_change(identities[0], repository.membership)
    repository.record_local_view_change(original)
    storage.close()

    reopened_storage, reopened_repository, _ = make_repository(
        db_path,
        membership=membership,
    )

    returned = reopened_repository.record_local_view_change(original)

    assert returned == original

    votes = reopened_storage.query(
        "SELECT * FROM pbft_view_change_votes"
    )
    assert len(votes) == 1
    assert votes[0]["message_hash"]

    stored = reopened_repository.get_view_change_messages(1)
    assert len(stored) == 1
    assert stored[0] == original

    reopened_storage.close()


def test_local_view_change_and_message_roll_back_atomically(tmp_path):
    storage, repository, identities = make_repository(
        tmp_path / "replica.sqlite3"
    )

    message = make_view_change(identities[0], repository.membership)

    with storage.transaction() as conn:
        conn.execute(
            """
            CREATE TRIGGER reject_pbft_message
            BEFORE INSERT ON pbft_messages
            BEGIN
                SELECT RAISE(ABORT, 'forced message insertion failure');
            END;
            """
        )

    with pytest.raises(Exception, match="forced message insertion failure"):
        repository.record_local_view_change(message)

    assert storage.query(
        "SELECT * FROM pbft_view_change_votes"
    ) == []
    assert repository.get_message_count() == 0
    assert repository.get_view_change_messages(1) == []

    storage.close()

def test_append_verified_message_rejects_invalid_view_change_evidence(tmp_path):
    storage, repository, identities = make_repository(
        tmp_path / "replica.sqlite3"
    )
    message = make_view_change(
        identities[1],
        repository.membership,
        checkpoint_digest="0" * 64,
    )

    with pytest.raises(PBFTRepositoryError, match="semantic verification failed"):
        repository.append_verified_message(message)

    assert repository.get_message_count() == 0
    storage.close()


def test_local_view_change_rejects_invalid_evidence_without_vote_lock(tmp_path):
    storage, repository, identities = make_repository(
        tmp_path / "replica.sqlite3"
    )
    message = make_view_change(
        identities[0],
        repository.membership,
        checkpoint_digest="0" * 64,
    )

    with pytest.raises(PBFTRepositoryError, match="semantic verification failed"):
        repository.record_local_view_change(message)

    assert storage.query("SELECT * FROM pbft_view_change_votes") == []
    assert repository.get_message_count() == 0
    storage.close()


def test_get_view_change_messages_rejects_tampered_persisted_message(tmp_path):
    storage, repository, identities = make_repository(
        tmp_path / "replica.sqlite3"
    )
    message = make_view_change(identities[1], repository.membership)

    assert repository.append_verified_message(message) is True

    with storage.transaction() as conn:
        conn.execute(
            """
            UPDATE pbft_messages
            SET message_json = REPLACE(message_json, ?, ?)
            WHERE message_type = ?
            """,
            (
                repository.membership.genesis_digest,
                "0" * 64,
                "VIEW-CHANGE",
            ),
        )

    with pytest.raises(
        PBFTRepositoryError,
        match="Persisted VIEW-CHANGE failed semantic verification",
    ):
        repository.get_view_change_messages(1)

    storage.close()


def make_new_view(identity, membership, identities, *, view=1):
    view_changes = [
        make_view_change(
            identities[index],
            membership,
            new_view=view,
        )
        for index in range(3)
    ]

    payload = {
        "membership_epoch": membership.epoch,
        "view": view,
        "view_changes": view_changes,
        "pre_prepares": [],
    }

    return sign_pbft_message(identity, "NEW-VIEW", payload)


def test_accept_new_view_persists_valid_certificate(tmp_path):
    storage, repository, identities = make_repository(
        tmp_path / "replica.sqlite3"
    )

    primary = repository.membership.primary_for_view(1)
    primary_identity = next(
        identity
        for identity in identities
        if identity.replica_id == primary.identity.replica_id
    )

    message = make_new_view(
        primary_identity,
        repository.membership,
        identities,
        view=1,
    )

    accepted = repository.accept_new_view(message)

    assert accepted == message
    assert repository.get_state()["current_view"] == 1

    rows = storage.query("SELECT * FROM pbft_new_views")
    assert len(rows) == 1
    assert rows[0]["view_number"] == 1
    assert rows[0]["primary_replica_id"] == primary.identity.replica_id

    storage.close()


def test_accept_new_view_repeated_message_is_idempotent(tmp_path):
    storage, repository, identities = make_repository(
        tmp_path / "replica.sqlite3"
    )

    primary = repository.membership.primary_for_view(1)
    primary_identity = next(
        identity
        for identity in identities
        if identity.replica_id == primary.identity.replica_id
    )

    message = make_new_view(
        primary_identity,
        repository.membership,
        identities,
        view=1,
    )

    first = repository.accept_new_view(message)
    second = repository.accept_new_view(message)

    assert first == message
    assert second == first
    assert repository.get_state()["current_view"] == 1
    assert len(storage.query("SELECT * FROM pbft_new_views")) == 1

    storage.close()


def test_accept_new_view_rejects_conflicting_certificate(tmp_path):
    storage, repository, identities = make_repository(
        tmp_path / "replica.sqlite3"
    )

    primary = repository.membership.primary_for_view(1)
    primary_identity = next(
        identity
        for identity in identities
        if identity.replica_id == primary.identity.replica_id
    )

    first = make_new_view(
        primary_identity,
        repository.membership,
        identities,
        view=1,
    )

    alternate_view_changes = [
        make_view_change(
            identities[index],
            repository.membership,
            new_view=1,
        )
        for index in (0, 1, 3)
    ]

    conflicting = sign_pbft_message(
        primary_identity,
        "NEW-VIEW",
        {
            "membership_epoch": repository.membership.epoch,
            "view": 1,
            "view_changes": alternate_view_changes,
            "pre_prepares": [],
        },
    )

    repository.accept_new_view(first)

    with pytest.raises(PBFTNewViewConflict):
        repository.accept_new_view(conflicting)

    rows = storage.query("SELECT * FROM pbft_new_views")
    assert len(rows) == 1
    assert rows[0]["message_hash"]

    storage.close()


def test_accepted_new_view_survives_repository_restart(tmp_path):
    database_path = tmp_path / "replica.sqlite3"
    storage, repository, identities = make_repository(database_path)

    primary = repository.membership.primary_for_view(1)
    primary_identity = next(
        identity
        for identity in identities
        if identity.replica_id == primary.identity.replica_id
    )
    message = make_new_view(
        primary_identity,
        repository.membership,
        identities,
        view=1,
    )

    repository.accept_new_view(message)
    storage.close()

    reopened_storage = PBFTStorage(database_path)
    reopened_repository = PBFTRepository(
        reopened_storage,
        membership=repository.membership,
        replica_id="replica-1",
    )

    restored = reopened_repository.get_accepted_new_view(1)

    assert restored == message
    assert reopened_repository.get_state()["current_view"] == 1

    reopened_storage.close()


def test_get_accepted_new_view_rejects_tampered_persisted_message(tmp_path):
    database_path = tmp_path / "replica.sqlite3"
    storage, repository, identities = make_repository(database_path)

    primary = repository.membership.primary_for_view(1)
    primary_identity = next(
        identity
        for identity in identities
        if identity.replica_id == primary.identity.replica_id
    )
    message = make_new_view(
        primary_identity,
        repository.membership,
        identities,
        view=1,
    )

    repository.accept_new_view(message)

    with storage.transaction() as conn:
        conn.execute(
            """
            UPDATE pbft_new_views
            SET message_json = ?
            WHERE membership_epoch = ? AND view_number = ?
            """,
            (
                '{"tampered":true}',
                repository.membership_epoch,
                1,
            ),
        )

    with pytest.raises(PBFTRepositoryError):
        repository.get_accepted_new_view(1)

    storage.close()


def test_accept_new_view_rejects_stale_view(tmp_path):
    storage, repository, identities = make_repository(
        tmp_path / "replica.sqlite3"
    )

    primary = repository.membership.primary_for_view(1)
    primary_identity = next(
        identity
        for identity in identities
        if identity.replica_id == primary.identity.replica_id
    )
    message = make_new_view(
        primary_identity,
        repository.membership,
        identities,
        view=1,
    )

    repository.advance_protocol_state(current_view=2)

    with pytest.raises(PBFTStateRegression):
        repository.accept_new_view(message)

    assert repository.get_state()["current_view"] == 2
    assert repository.storage.query(
        "SELECT * FROM pbft_new_views"
    ) == []

    storage.close()


def test_accept_new_view_rejects_unpersisted_non_genesis_checkpoint(
    tmp_path,
):
    storage, repository, identities = make_repository(
        tmp_path / "replica.sqlite3"
    )

    digest = "a" * 64

    checkpoint_messages = [
        sign_pbft_message(
            identity,
            "CHECKPOINT",
            {
                "membership_epoch": repository.membership.epoch,
                "sequence": 1,
                "state_digest": digest,
            },
        )
        for identity in identities[1:]
    ]

    view_changes = [
        make_view_change(
            identity,
            repository.membership,
            new_view=1,
            checkpoint_digest=digest,
            checkpoint_sequence=1,
            checkpoint_messages=checkpoint_messages,
        )
        for identity in identities[:3]
    ]

    primary = repository.membership.primary_for_view(1)
    primary_identity = next(
        identity
        for identity in identities
        if identity.replica_id == primary.identity.replica_id
    )

    message = sign_pbft_message(
        primary_identity,
        "NEW-VIEW",
        {
            "membership_epoch": repository.membership.epoch,
            "view": 1,
            "view_changes": view_changes,
            "pre_prepares": [],
        },
    )

    with pytest.raises(
        PBFTRepositoryError,
        match="not locally persisted and stable",
    ):
        repository.accept_new_view(message)

    assert repository.get_state()["current_view"] == 0
    assert storage.query("SELECT * FROM pbft_new_views") == []
    assert repository.get_message_count() == 0

    storage.close()


def test_accept_new_view_rejects_genesis_after_execution_advances(
    tmp_path,
):
    storage, repository, identities = make_repository(
        tmp_path / "replica.sqlite3"
    )

    primary = repository.membership.primary_for_view(1)
    primary_identity = next(
        identity
        for identity in identities
        if identity.replica_id == primary.identity.replica_id
    )

    message = make_new_view(
        primary_identity,
        repository.membership,
        identities,
        view=1,
    )

    repository.advance_protocol_state(last_executed=1)

    with pytest.raises(
        PBFTRepositoryError,
        match="Genesis checkpoint cannot be used after local execution has advanced",
    ):
        repository.accept_new_view(message)

    assert repository.get_state()["current_view"] == 0
    assert repository.get_state()["last_executed"] == 1
    assert storage.query("SELECT * FROM pbft_new_views") == []

    storage.close()


def test_accept_new_view_duplicate_replay_after_execution_advances(
    tmp_path,
):
    storage, repository, identities = make_repository(
        tmp_path / "replica.sqlite3"
    )

    primary = repository.membership.primary_for_view(1)
    primary_identity = next(
        identity
        for identity in identities
        if identity.replica_id == primary.identity.replica_id
    )

    message = make_new_view(
        primary_identity,
        repository.membership,
        identities,
        view=1,
    )

    first = repository.accept_new_view(message)

    repository.advance_protocol_state(last_executed=1)

    second = repository.accept_new_view(message)

    assert first == message
    assert second == first
    assert repository.get_state()["current_view"] == 1
    assert repository.get_state()["last_executed"] == 1
    assert len(storage.query("SELECT * FROM pbft_new_views")) == 1

    storage.close()


def make_prepared_new_view(identity, membership, identities):
    from dpqc.crypto import get_provider
    from dpqc.distributed.serialization import b64e
    from dpqc.pbft.messages import TransactionRequest, transaction_request_digest

    provider = get_provider("Ed25519")
    public_key, secret_key = provider.generate_keypair()
    request_bytes = b"PBFT repository persistence regression test"
    signature = provider.sign(request_bytes, secret_key)

    request = TransactionRequest(
        request_id="request-001",
        client_id="client-001",
        client_timestamp=1,
        tx_id="transaction-001",
        algorithm="Ed25519",
        public_key_b64=b64e(public_key),
        message_b64=b64e(request_bytes),
        signature_b64=b64e(signature),
    )
    digest = transaction_request_digest(request)

    old_pre_prepare = sign_pbft_message(
        identities[0],
        "PRE-PREPARE",
        {
            "membership_epoch": membership.epoch,
            "view": 0,
            "sequence": 1,
            "request_digest": digest,
            "request": request.model_dump(mode="json"),
        },
    )

    prepares = [
        sign_pbft_message(
            identities[index],
            "PREPARE",
            {
                "membership_epoch": membership.epoch,
                "view": 0,
                "sequence": 1,
                "request_digest": digest,
            },
        )
        for index in (1, 2)
    ]

    prepared_certificate = {
        "membership_epoch": membership.epoch,
        "view": 0,
        "sequence": 1,
        "request_digest": digest,
        "pre_prepare": old_pre_prepare,
        "prepares": prepares,
    }

    new_pre_prepare = sign_pbft_message(
        identity,
        "PRE-PREPARE",
        {
            "membership_epoch": membership.epoch,
            "view": 1,
            "sequence": 1,
            "request_digest": digest,
            "request": request.model_dump(mode="json"),
        },
    )

    view_changes = [
        sign_pbft_message(
            identities[index],
            "VIEW-CHANGE",
            {
                "membership_epoch": membership.epoch,
                "new_view": 1,
                "stable_checkpoint": {
                    "membership_epoch": membership.epoch,
                    "sequence": 0,
                    "state_digest": membership.genesis_digest,
                    "checkpoint_messages": [],
                },
                "prepared_certificates": [prepared_certificate],
            },
        )
        for index in range(3)
    ]

    new_view = sign_pbft_message(
        identity,
        "NEW-VIEW",
        {
            "membership_epoch": membership.epoch,
            "view": 1,
            "view_changes": view_changes,
            "pre_prepares": [new_pre_prepare],
        },
    )

    return new_view, request, digest


def test_get_accepted_new_view_rejects_missing_installed_slot(tmp_path):
    storage, repository, identities = make_repository(
        tmp_path / "replica.sqlite3"
    )

    primary = repository.membership.primary_for_view(1)
    primary_identity = next(
        item for item in identities
        if item.replica_id == primary.identity.replica_id
    )

    message, request, digest = make_prepared_new_view(
        primary_identity,
        repository.membership,
        identities,
    )

    repository.accept_new_view(message)

    with storage.transaction() as conn:
        conn.execute(
            """
            DELETE FROM pbft_slots
            WHERE view_number = 1 AND sequence_number = 1
            """
        )

    with pytest.raises(PBFTRepositoryError):
        repository.get_accepted_new_view(1)

    storage.close()


def test_get_accepted_new_view_rejects_tampered_installed_slot(tmp_path):
    storage, repository, identities = make_repository(
        tmp_path / "replica.sqlite3"
    )

    primary = repository.membership.primary_for_view(1)
    primary_identity = next(
        item for item in identities
        if item.replica_id == primary.identity.replica_id
    )

    message, request, digest = make_prepared_new_view(
        primary_identity,
        repository.membership,
        identities,
    )

    repository.accept_new_view(message)

    with storage.transaction() as conn:
        conn.execute(
            """
            UPDATE pbft_slots
            SET request_digest = ?
            WHERE view_number = 1 AND sequence_number = 1
            """,
            ("0" * 64,),
        )

    with pytest.raises(PBFTRepositoryError):
        repository.get_accepted_new_view(1)

    storage.close()


def test_get_accepted_new_view_rejects_missing_installed_request(tmp_path):
    storage, repository, identities = make_repository(
        tmp_path / "replica.sqlite3"
    )

    primary = repository.membership.primary_for_view(1)
    primary_identity = next(
        item for item in identities
        if item.replica_id == primary.identity.replica_id
    )

    message, request, digest = make_prepared_new_view(
        primary_identity,
        repository.membership,
        identities,
    )

    repository.accept_new_view(message)

    with storage.transaction() as conn:
        conn.execute(
            """
            DELETE FROM pbft_requests
            WHERE client_id = ? AND request_id = ?
            """,
            (request.client_id, request.request_id),
        )

    with pytest.raises(PBFTRepositoryError):
        repository.get_accepted_new_view(1)

    storage.close()
