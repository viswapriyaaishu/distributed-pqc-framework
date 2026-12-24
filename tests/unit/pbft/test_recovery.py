from __future__ import annotations

import base64

import pytest

from dpqc.crypto import ALGORITHMS, get_provider
from dpqc.distributed.serialization import b64e
from dpqc.pbft.authentication import generate_replica_identity
from dpqc.pbft.consensus import PBFTConsensus
from dpqc.pbft.membership import ReplicaMember, ReplicaMembership
from dpqc.pbft.messages import TransactionRequest
from dpqc.pbft.recovery import (
    PBFTRecoveryError,
    RECOVERY_PROTOCOL,
    build_recovery_bundle,
    install_verified_recovery,
    verify_recovery_bundle,
)
from dpqc.pbft.repository import PBFTRepository
from dpqc.pbft.storage import PBFTStorage


pytestmark = pytest.mark.unit


@pytest.fixture
def recovery_cluster():
    identities = [
        generate_replica_identity(f"replica-{i}", algorithm)
        for i, algorithm in enumerate(ALGORITHMS[:4])
    ]
    membership = ReplicaMembership(
        [
            ReplicaMember(
                identity=identity.public_identity,
                host="127.0.0.1",
                port=9501 + index,
            )
            for index, identity in enumerate(identities)
        ],
        epoch=1,
        max_byzantine=1,
    )

    nodes = {}
    storages = {}
    for identity in identities:
        storage = PBFTStorage(":memory:")
        repository = PBFTRepository(
            storage, membership, identity.replica_id
        )
        nodes[identity.replica_id] = PBFTConsensus(
            identity, membership, repository
        )
        storages[identity.replica_id] = storage

    yield membership, nodes

    for storage in storages.values():
        storage.close()


def make_request(valid_signature=True):
    provider = get_provider("Ed25519")
    public_key, secret_key = provider.generate_keypair()
    message = b"PBFT recovery verification test"
    signature = provider.sign(message, secret_key)

    if not valid_signature:
        signature = bytes([signature[0] ^ 1]) + signature[1:]

    return TransactionRequest(
        request_id="recovery-request-001",
        client_id="recovery-client-001",
        client_timestamp=1,
        tx_id="recovery-transaction-001",
        algorithm="Ed25519",
        public_key_b64=b64e(public_key),
        message_b64=b64e(message),
        signature_b64=b64e(signature),
    )


def make_bundle(nodes, request):
    primary = nodes["replica-0"]
    proposal = primary.propose(request)
    assert len(proposal.outgoing) == 1
    pre_prepare = proposal.outgoing[0]

    prepares = []
    for replica_id, node in nodes.items():
        if replica_id == "replica-0":
            continue
        transition = node.receive(pre_prepare)
        prepares.extend(transition.outgoing)

    assert len(prepares) == 3

    commits = []
    for prepare in prepares:
        sender = prepare["sender"]
        for replica_id, node in nodes.items():
            if replica_id != sender:
                transition = node.receive(prepare)
                commits.extend(transition.outgoing)

    unique_prepares = {
        message["sender"]: message for message in prepares
    }
    unique_commits = {
        message["sender"]: message for message in commits
    }

    assert len(unique_commits) >= 3

    # Simulate COMMIT broadcast: every replica receives the other
    # replicas' signed COMMITs; its own COMMIT is already persisted.
    for replica_id, node in nodes.items():
        for sender, commit in unique_commits.items():
            if sender != replica_id:
                node.receive(commit)

    return {
        "protocol": RECOVERY_PROTOCOL,
        "membership_epoch": 1,
        "source_replica_id": "replica-0",
        "slots": [
            {
                "pre_prepare": pre_prepare,
                "prepare_messages": list(unique_prepares.values()),
                "commit_messages": list(unique_commits.values()),
            }
        ],
    }


def test_verifies_complete_signed_recovery_history(recovery_cluster):
    membership, nodes = recovery_cluster
    bundle = make_bundle(nodes, make_request())

    verified = verify_recovery_bundle(bundle, membership)

    assert verified["last_sequence"] == 1
    assert verified["verified_slot_count"] == 1
    assert verified["slots"][0]["result"] == "ACCEPTED"
    assert verified["slots"][0]["kind"] == "TRANSACTION"


def test_invalid_client_signature_is_recovered_as_rejected(recovery_cluster):
    membership, nodes = recovery_cluster
    bundle = make_bundle(nodes, make_request(valid_signature=False))

    verified = verify_recovery_bundle(bundle, membership)

    assert verified["last_sequence"] == 1
    assert verified["slots"][0]["result"] == "REJECTED"


def test_rejects_recovery_without_commit_quorum(recovery_cluster):
    membership, nodes = recovery_cluster
    bundle = make_bundle(nodes, make_request())
    bundle["slots"][0]["commit_messages"] = (
        bundle["slots"][0]["commit_messages"][:2]
    )

    with pytest.raises(PBFTRecoveryError, match="COMMIT certificate"):
        verify_recovery_bundle(bundle, membership)



def test_installs_verified_recovery_atomically(recovery_cluster):
    membership, nodes = recovery_cluster
    request = make_request()
    bundle = make_bundle(nodes, request)

    storage = PBFTStorage(":memory:")
    try:
        PBFTRepository(storage, membership, "replica-3")

        result = install_verified_recovery(
            bundle, membership, storage, "replica-3"
        )

        assert result["last_executed"] == 1
        assert result["next_sequence"] == 2
        assert result["installed_slots"] == 1
        assert result["inserted_messages"] >= 7

        state = storage.query(
            "SELECT last_executed, next_sequence FROM pbft_state"
        )[0]
        assert state["last_executed"] == 1
        assert state["next_sequence"] == 2

        slots = storage.query(
            "SELECT prepared, committed, executed FROM pbft_slots"
        )
        assert len(slots) == 1
        assert slots[0] == {
            "prepared": 1,
            "committed": 1,
            "executed": 1,
        }

        restored_request = storage.query(
            """
            SELECT status, result_json
            FROM pbft_requests
            WHERE client_id = ? AND request_id = ?
            """,
            (request.client_id, request.request_id),
        )
        assert len(restored_request) == 1
        assert restored_request[0]["status"] == "EXECUTED"
        assert '"result":"ACCEPTED"' in restored_request[0]["result_json"]

        assert len(storage.query("SELECT * FROM pbft_messages")) >= 7
    finally:
        storage.close()


def test_recovery_installation_is_idempotent(recovery_cluster):
    membership, nodes = recovery_cluster
    request = make_request()
    bundle = make_bundle(nodes, request)

    storage = PBFTStorage(":memory:")
    try:
        PBFTRepository(storage, membership, "replica-3")

        first = install_verified_recovery(
            bundle, membership, storage, "replica-3"
        )
        message_count = len(
            storage.query("SELECT * FROM pbft_messages")
        )

        second = install_verified_recovery(
            bundle, membership, storage, "replica-3"
        )

        assert first["inserted_messages"] >= 7
        assert second["inserted_messages"] == 0
        assert second["installed_slots"] == 1
        assert len(storage.query("SELECT * FROM pbft_messages")) == message_count
        assert len(storage.query("SELECT * FROM pbft_slots")) == 1
        assert len(storage.query("SELECT * FROM pbft_requests")) == 1

        state = storage.query(
            "SELECT last_executed, next_sequence FROM pbft_state"
        )[0]
        assert state["last_executed"] == 1
        assert state["next_sequence"] == 2
    finally:
        storage.close()


def test_recovery_conflict_rolls_back_all_changes(recovery_cluster):
    membership, nodes = recovery_cluster
    request = make_request()
    bundle = make_bundle(nodes, request)

    storage = PBFTStorage(":memory:")
    try:
        PBFTRepository(storage, membership, "replica-3")

        with storage.transaction() as conn:
            conn.execute(
                """
                INSERT INTO pbft_slots (
                    view_number, sequence_number, request_digest,
                    pre_prepare_json, prepared, committed, executed
                )
                VALUES (0, 1, 'conflicting-digest', '{}', 0, 0, 0)
                """
            )

        with pytest.raises(
            PBFTRecoveryError, match="local slot conflicts"
        ):
            install_verified_recovery(
                bundle, membership, storage, "replica-3"
            )

        state = storage.query(
            "SELECT last_executed, next_sequence FROM pbft_state"
        )[0]
        assert state["last_executed"] == 0
        assert state["next_sequence"] == 1

        assert storage.query("SELECT * FROM pbft_requests") == []
        assert storage.query("SELECT * FROM pbft_messages") == []

        slots = storage.query(
            "SELECT request_digest FROM pbft_slots"
        )
        assert slots == [{"request_digest": "conflicting-digest"}]
    finally:
        storage.close()



def test_recovery_rejects_unverified_local_suffix(recovery_cluster):
    membership, nodes = recovery_cluster
    bundle = make_bundle(nodes, make_request())

    storage = PBFTStorage(":memory:")
    try:
        PBFTRepository(storage, membership, "replica-3")

        with storage.transaction() as conn:
            conn.execute(
                """
                INSERT INTO pbft_slots (
                    view_number, sequence_number, request_digest,
                    pre_prepare_json, prepared, committed, executed
                )
                VALUES (0, 2, 'unverified-suffix', '{}', 0, 0, 0)
                """
            )

        with pytest.raises(
            PBFTRecoveryError, match="unverified local slot"
        ):
            install_verified_recovery(
                bundle, membership, storage, "replica-3"
            )

        state = storage.query(
            "SELECT last_executed, next_sequence FROM pbft_state"
        )[0]
        assert state["last_executed"] == 0
        assert state["next_sequence"] == 1

        slots = storage.query(
            "SELECT sequence_number, request_digest FROM pbft_slots"
        )
        assert slots == [
            {
                "sequence_number": 2,
                "request_digest": "unverified-suffix",
            }
        ]
        assert storage.query("SELECT * FROM pbft_requests") == []
        assert storage.query("SELECT * FROM pbft_messages") == []
    finally:
        storage.close()


@pytest.mark.parametrize("evidence_kind", ["request", "message"])
def test_recovery_rejects_unverified_local_evidence_suffix(
    recovery_cluster, evidence_kind
):
    membership, nodes = recovery_cluster
    bundle = make_bundle(nodes, make_request())

    storage = PBFTStorage(":memory:")
    try:
        PBFTRepository(storage, membership, "replica-3")

        with storage.transaction() as conn:
            if evidence_kind == "request":
                conn.execute(
                    """
                    INSERT INTO pbft_requests (
                        client_id, request_id, request_digest, request_json,
                        status, sequence_number, first_seen_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        "orphan-client",
                        "orphan-request",
                        "orphan-digest",
                        "{}",
                        "ORDERED",
                        2,
                        1.0,
                    ),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO pbft_messages (
                        message_hash, message_type, sender, membership_epoch,
                        view_number, sequence_number, request_digest,
                        message_json, received_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        "orphan-message-hash",
                        "PREPARE",
                        "replica-0",
                        1,
                        0,
                        2,
                        "orphan-digest",
                        "{}",
                        1.0,
                    ),
                )

        expected_error = (
            "unverified local request"
            if evidence_kind == "request"
            else "unverified local PBFT message"
        )
        with pytest.raises(PBFTRecoveryError, match=expected_error):
            install_verified_recovery(
                bundle, membership, storage, "replica-3"
            )

        state = storage.query(
            "SELECT last_executed, next_sequence FROM pbft_state"
        )[0]
        assert state == {"last_executed": 0, "next_sequence": 1}
        assert storage.query("SELECT * FROM pbft_slots") == []

        messages = storage.query("SELECT * FROM pbft_messages")
        if evidence_kind == "message":
            assert len(messages) == 1
            assert messages[0]["message_hash"] == "orphan-message-hash"
        else:
            assert messages == []

        requests = storage.query("SELECT * FROM pbft_requests")
        if evidence_kind == "request":
            assert len(requests) == 1
            assert requests[0]["request_id"] == "orphan-request"
        else:
            assert requests == []
    finally:
        storage.close()


def test_exports_only_complete_executed_history(recovery_cluster):
    membership, nodes = recovery_cluster
    make_bundle(nodes, make_request())

    for node in nodes.values():
        assert node.execute_committed(0, 1) == "ACCEPTED"

    source = nodes["replica-0"]
    bundle = build_recovery_bundle(source.repository, "replica-0")

    verified = verify_recovery_bundle(bundle, membership)
    assert verified["last_sequence"] == 1
    assert verified["verified_slot_count"] == 1
    assert verified["slots"][0]["result"] == "ACCEPTED"


def test_export_rejects_unexecuted_history(recovery_cluster):
    membership, nodes = recovery_cluster
    make_bundle(nodes, make_request())

    source = nodes["replica-0"]

    with pytest.raises(PBFTRecoveryError, match="executed history"):
        build_recovery_bundle(source.repository, "replica-0")
