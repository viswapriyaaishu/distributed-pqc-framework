from __future__ import annotations

import copy
import sqlite3

import pytest

from dpqc.crypto import ALGORITHMS, get_provider
from dpqc.distributed.serialization import b64e
from dpqc.pbft.authentication import (
    generate_replica_identity,
    sign_pbft_message,
)
from dpqc.pbft.consensus import (
    PBFTConsensus,
    PBFTConsensusError,
    PBFTProtocolViolation,
    PBFTSafetyViolation,
)
from dpqc.pbft.messages import (
    PBFTMessageType,
    TransactionRequest,
    payload_for_message,
    transaction_request_digest,
    no_op_request_digest,
)
from dpqc.pbft.membership import ReplicaMember, ReplicaMembership
from dpqc.pbft.repository import (
    PBFTCheckpointConflict,
    PBFTIdentityMismatch,
    PBFTRepository,
    PBFTRepositoryError,
)
from dpqc.pbft.storage import PBFTStorage


pytestmark = pytest.mark.unit


@pytest.fixture
def cluster():
    identities = [
        generate_replica_identity(f"replica-{i}", algorithm)
        for i, algorithm in enumerate(ALGORITHMS[:4])
    ]

    members = [
        ReplicaMember(
            identity=identity.public_identity,
            host="127.0.0.1",
            port=9101 + index,
        )
        for index, identity in enumerate(identities)
    ]

    membership = ReplicaMembership(
        members,
        epoch=1,
        max_byzantine=1,
    )

    nodes = {}
    storages = {}

    for identity in identities:
        storage = PBFTStorage(":memory:")
        repository = PBFTRepository(
            storage,
            membership,
            identity.replica_id,
        )
        nodes[identity.replica_id] = PBFTConsensus(
            identity,
            membership,
            repository,
        )
        storages[identity.replica_id] = storage

    yield {
        "identities": identities,
        "membership": membership,
        "nodes": nodes,
        "storages": storages,
    }

    for storage in storages.values():
        storage.close()


def make_valid_request() -> TransactionRequest:
    provider = get_provider("Ed25519")
    public_key, secret_key = provider.generate_keypair()
    message = b"PBFT consensus integration test transaction"
    signature = provider.sign(message, secret_key)

    return TransactionRequest(
        request_id="request-001",
        client_id="client-001",
        client_timestamp=1,
        tx_id="transaction-001",
        algorithm="Ed25519",
        public_key_b64=b64e(public_key),
        message_b64=b64e(message),
        signature_b64=b64e(signature),
    )


def broadcast_prepares(cluster, request):
    nodes = cluster["nodes"]
    primary = nodes["replica-0"]

    proposal = primary.propose(request)
    assert len(proposal.outgoing) == 1
    pre_prepare = proposal.outgoing[0]

    prepares = []

    # The primary sends PRE-PREPARE to all backups.
    for replica_id, node in nodes.items():
        if replica_id == "replica-0":
            continue

        transition = node.receive(pre_prepare)
        prepares.extend(transition.outgoing)

    assert len(prepares) == 3
    assert all(message["type"] == "PREPARE" for message in prepares)

    commits = []

    # Each backup's PREPARE is delivered to every other replica.
    for prepare in prepares:
        sender = prepare["sender"]

        for replica_id, node in nodes.items():
            if replica_id == sender:
                continue

            transition = node.receive(prepare)
            commits.extend(transition.outgoing)

    # All four replicas should have become prepared and emitted COMMIT.
    commit_senders = {message["sender"] for message in commits}
    assert commit_senders == set(nodes)

    return request, pre_prepare, prepares, commits


def complete_commit_broadcast(cluster, commits):
    nodes = cluster["nodes"]

    for commit in commits:
        sender = commit["sender"]

        for replica_id, node in nodes.items():
            if replica_id == sender:
                continue

            node.receive(commit)

    for node in nodes.values():
        rows = node.storage.query(
            """
            SELECT prepared, committed
            FROM pbft_slots
            WHERE view_number = 0 AND sequence_number = 1
            """
        )
        assert rows
        assert rows[0]["prepared"] == 1
        assert rows[0]["committed"] == 1


def test_four_replicas_complete_pbft_normal_case(cluster):
    request = make_valid_request()

    _, _, _, commits = broadcast_prepares(cluster, request)
    complete_commit_broadcast(cluster, commits)

    # Every replica independently verifies and executes the ordered request.
    for node in cluster["nodes"].values():
        assert node.execute_committed(0, 1) == "ACCEPTED"

        state = node.repository.get_state()
        assert state["last_executed"] == 1

    # Re-execution returns the persisted result without executing again.
    for node in cluster["nodes"].values():
        assert node.execute_committed(0, 1) == "ACCEPTED"
        assert node.repository.get_state()["last_executed"] == 1


def test_four_replicas_use_distinct_authentication_algorithms(cluster):
    algorithms = {
        identity.replica_id: identity.algorithm
        for identity in cluster["identities"]
    }

    assert algorithms == {
        "replica-0": ALGORITHMS[0],
        "replica-1": ALGORITHMS[1],
        "replica-2": ALGORITHMS[2],
        "replica-3": ALGORITHMS[3],
    }

    request = make_valid_request()
    _, _, _, commits = broadcast_prepares(cluster, request)
    complete_commit_broadcast(cluster, commits)



@pytest.mark.parametrize("algorithm", ["Falcon-512", "Falcon-1024"])
def test_four_replicas_complete_pbft_with_falcon_authentication(algorithm):
    identities = [
        generate_replica_identity(f"replica-{index}", algorithm)
        for index in range(4)
    ]

    members = [
        ReplicaMember(
            identity=identity.public_identity,
            host="127.0.0.1",
            port=9401 + index,
        )
        for index, identity in enumerate(identities)
    ]

    membership = ReplicaMembership(
        members,
        epoch=1,
        max_byzantine=1,
    )

    nodes = {}
    storages = {}

    try:
        for identity in identities:
            storage = PBFTStorage(":memory:")
            storages[identity.replica_id] = storage

            repository = PBFTRepository(
                storage,
                membership,
                identity.replica_id,
            )

            nodes[identity.replica_id] = PBFTConsensus(
                identity,
                membership,
                repository,
            )

        cluster = {
            "identities": identities,
            "membership": membership,
            "nodes": nodes,
            "storages": storages,
        }

        assert all(identity.algorithm == algorithm for identity in identities)

        request = make_valid_request()
        _, _, _, commits = broadcast_prepares(cluster, request)
        complete_commit_broadcast(cluster, commits)

        for node in nodes.values():
            assert node.execute_committed(0, 1) == "ACCEPTED"
            assert node.repository.get_state()["last_executed"] == 1

    finally:
        for storage in storages.values():
            storage.close()


def test_non_primary_cannot_propose(cluster):
    request = make_valid_request()

    with pytest.raises(PBFTProtocolViolation, match="Only the primary"):
        cluster["nodes"]["replica-1"].propose(request)


def test_duplicate_pre_prepare_does_not_create_another_slot(cluster):
    request = make_valid_request()
    proposal = cluster["nodes"]["replica-0"].propose(request)
    message = proposal.outgoing[0]

    backup = cluster["nodes"]["replica-1"]
    first = backup.receive(message)
    second = backup.receive(message)

    assert first.accepted
    assert second.accepted
    assert second.duplicate is True
    assert len(first.outgoing) == 1
    assert second.outgoing == []

    rows = backup.storage.query(
        """
        SELECT COUNT(*) AS count
        FROM pbft_slots
        WHERE view_number = 0 AND sequence_number = 1
        """
    )
    assert rows[0]["count"] == 1


def test_conflicting_pre_prepare_for_same_slot_is_rejected(cluster):
    request = make_valid_request()
    original_proposal = cluster["nodes"]["replica-0"].propose(request)

    backup = cluster["nodes"]["replica-1"]
    backup.receive(original_proposal.outgoing[0])

    conflicting = request.model_copy(
        update={"tx_id": "different-transaction"}
    )
    digest = transaction_request_digest(conflicting)

    payload = {
        "membership_epoch": 1,
        "view": 0,
        "sequence": 1,
        "request_digest": digest,
        "request": conflicting.model_dump(mode="json"),
    }

    signed_conflict = sign_pbft_message(
        cluster["identities"][0],
        PBFTMessageType.PRE_PREPARE.value,
        payload_for_message(PBFTMessageType.PRE_PREPARE, payload),
    )

    with pytest.raises(PBFTSafetyViolation):
        cluster["nodes"]["replica-1"].receive(signed_conflict)


def test_invalid_replica_signature_is_rejected(cluster):
    request = make_valid_request()
    proposal = cluster["nodes"]["replica-0"].propose(request)
    tampered = copy.deepcopy(proposal.outgoing[0])
    tampered["signature"] = b64e(b"invalid-signature")

    with pytest.raises(PBFTIdentityMismatch):
        cluster["nodes"]["replica-1"].receive(tampered)


def test_non_primary_cannot_send_pre_prepare(cluster):
    request = make_valid_request()
    digest = transaction_request_digest(request)

    payload = {
        "membership_epoch": 1,
        "view": 0,
        "sequence": 1,
        "request_digest": digest,
        "request": request.model_dump(mode="json"),
    }

    forged_primary = sign_pbft_message(
        cluster["identities"][1],
        PBFTMessageType.PRE_PREPARE.value,
        payload_for_message(PBFTMessageType.PRE_PREPARE, payload),
    )

    with pytest.raises(PBFTProtocolViolation, match="not the primary"):
        cluster["nodes"]["replica-2"].receive(forged_primary)


def test_commit_cannot_be_reached_without_prepare_certificate(cluster):
    request = make_valid_request()
    proposal = cluster["nodes"]["replica-0"].propose(request)

    # Deliver PRE-PREPARE to one backup only. It has just one PREPARE.
    backup = cluster["nodes"]["replica-1"]
    transition = backup.receive(proposal.outgoing[0])

    assert len(transition.outgoing) == 1
    assert transition.outgoing[0]["type"] == "PREPARE"

    rows = backup.storage.query(
        """
        SELECT prepared, committed
        FROM pbft_slots
        WHERE view_number = 0 AND sequence_number = 1
        """
    )

    assert rows[0]["prepared"] == 0
    assert rows[0]["committed"] == 0


def test_invalid_transaction_is_ordered_then_rejected(cluster):
    request = make_valid_request().model_copy(
        update={"signature_b64": b64e(b"not-a-valid-transaction-signature")}
    )

    _, _, _, commits = broadcast_prepares(cluster, request)
    complete_commit_broadcast(cluster, commits)

    for node in cluster["nodes"].values():
        assert node.execute_committed(0, 1) == "REJECTED"


def test_commit_messages_are_not_enough_without_local_prepared_state(cluster):
    request = make_valid_request()
    proposal = cluster["nodes"]["replica-0"].propose(request)

    # The primary has not received the backup PREPARE certificate.
    # Construct valid COMMIT messages from three other registered identities.
    payload = {
        "membership_epoch": 1,
        "view": 0,
        "sequence": 1,
        "request_digest": transaction_request_digest(request),
    }

    for identity in cluster["identities"][1:]:
        message = sign_pbft_message(
            identity,
            PBFTMessageType.COMMIT.value,
            payload_for_message(PBFTMessageType.COMMIT, payload),
        )
        cluster["nodes"]["replica-0"].receive(message)

    rows = cluster["nodes"]["replica-0"].storage.query(
        """
        SELECT prepared, committed
        FROM pbft_slots
        WHERE view_number = 0 AND sequence_number = 1
        """
    )

    assert rows[0]["prepared"] == 0
    assert rows[0]["committed"] == 0
def test_pre_prepare_sequence_gap_is_rejected(cluster):
    request_one = make_valid_request()
    primary = cluster["nodes"]["replica-0"]
    backup = cluster["nodes"]["replica-1"]

    first_proposal = primary.propose(request_one)
    backup.receive(first_proposal.outgoing[0])

    # Sequence 2 is expected, so a proposal for sequence 3 must be rejected.
    request_two = request_one.model_copy(
        update={
            "request_id": "request-002",
            "tx_id": "transaction-002",
        }
    )

    digest = transaction_request_digest(request_two)

    payload = {
        "membership_epoch": 1,
        "view": 0,
        "sequence": 3,
        "request_digest": digest,
        "request": request_two.model_dump(mode="json"),
    }

    skipped_proposal = sign_pbft_message(
        cluster["identities"][0],
        PBFTMessageType.PRE_PREPARE.value,
        payload_for_message(PBFTMessageType.PRE_PREPARE, payload),
    )

    with pytest.raises(PBFTProtocolViolation, match="Expected sequence 2"):
        backup.receive(skipped_proposal)
def test_restart_recovers_commit_quorum_from_persisted_messages(
    cluster,
    tmp_path,
):
    identity = cluster["identities"][1]
    membership = cluster["membership"]
    request = make_valid_request()

    database_path = tmp_path / "replica-1.sqlite3"

    storage = PBFTStorage(database_path)
    repository = PBFTRepository(storage, membership, identity.replica_id)
    backup = PBFTConsensus(identity, membership, repository)

    primary = cluster["nodes"]["replica-0"]
    proposal = primary.propose(request)
    pre_prepare = proposal.outgoing[0]

    # The backup receives PRE-PREPARE and persists its own PREPARE.
    first_transition = backup.receive(pre_prepare)
    assert len(first_transition.outgoing) == 1
    assert first_transition.outgoing[0]["type"] == "PREPARE"

    digest = transaction_request_digest(request)
    payload = {
        "membership_epoch": 1,
        "view": 0,
        "sequence": 1,
        "request_digest": digest,
    }

    # Two other backup PREPARE messages are delivered.
    # The certificate completes as soon as two backup PREPAREs
    # (including our own) have been persisted.
    outgoing_messages = []

    for replica_index in (2, 3):
        prepare = sign_pbft_message(
            cluster["identities"][replica_index],
            PBFTMessageType.PREPARE.value,
            payload_for_message(PBFTMessageType.PREPARE, payload),
        )
        transition = backup.receive(prepare)
        outgoing_messages.extend(transition.outgoing)

    assert any(
        message["type"] == "COMMIT"
        for message in outgoing_messages
    )

    # Persist two additional COMMIT messages without running the
    # state-transition handler. This simulates a crash after message
    # persistence but before the local committed flag is updated.
    for replica_index in (0, 2):
        commit = sign_pbft_message(
            cluster["identities"][replica_index],
            PBFTMessageType.COMMIT.value,
            payload_for_message(PBFTMessageType.COMMIT, payload),
        )
        assert repository.append_verified_message(commit) is True

    slot = backup._slot(0, 1)
    assert slot["prepared"] == 1
    assert slot["committed"] == 0

    # Simulate process termination and reopen the same durable database.
    storage.close()

    reopened_storage = PBFTStorage(database_path)

    try:
        reopened_repository = PBFTRepository(
            reopened_storage,
            membership,
            identity.replica_id,
        )
        restarted_backup = PBFTConsensus(
            identity,
            membership,
            reopened_repository,
        )

        # The duplicate proposal triggers recovery from the persisted log.
        recovery = restarted_backup.receive(pre_prepare)

        assert recovery.accepted
        assert recovery.duplicate is True
        assert recovery.outgoing == []

        recovered_slot = restarted_backup._slot(0, 1)
        assert recovered_slot["prepared"] == 1
        assert recovered_slot["committed"] == 1

    finally:
        reopened_storage.close()


def test_no_op_pre_prepare_is_stored_without_client_request(cluster):
    primary = cluster["nodes"]["replica-0"]
    backup = cluster["nodes"]["replica-1"]

    digest = no_op_request_digest(
        membership_epoch=1,
        sequence=1,
    )

    payload = {
        "membership_epoch": 1,
        "view": 0,
        "sequence": 1,
        "request_digest": digest,
        "no_op": True,
    }

    message = sign_pbft_message(
        cluster["identities"][0],
        PBFTMessageType.PRE_PREPARE.value,
        payload_for_message(PBFTMessageType.PRE_PREPARE, payload),
    )

    transition = backup.receive(message)

    assert transition.accepted
    assert len(transition.outgoing) == 1
    assert transition.outgoing[0]["type"] == "PREPARE"

    slot = backup._slot(0, 1)
    assert slot is not None
    assert slot["request_digest"] == digest

    request_rows = backup.storage.query(
        "SELECT COUNT(*) AS count FROM pbft_requests"
    )
    assert request_rows[0]["count"] == 0


def test_committed_no_op_executes_once_without_client_request(cluster):
    backup = cluster["nodes"]["replica-1"]

    digest = no_op_request_digest(
        membership_epoch=1,
        sequence=1,
    )

    payload = {
        "membership_epoch": 1,
        "view": 0,
        "sequence": 1,
        "request_digest": digest,
        "no_op": True,
    }

    message = sign_pbft_message(
        cluster["identities"][0],
        PBFTMessageType.PRE_PREPARE.value,
        payload_for_message(PBFTMessageType.PRE_PREPARE, payload),
    )

    backup.receive(message)

    # Mark the slot committed to isolate execution behavior in this test.
    with backup.storage.transaction() as conn:
        conn.execute(
            """
            UPDATE pbft_slots
            SET prepared = 1, committed = 1
            WHERE view_number = 0 AND sequence_number = 1
            """
        )

    assert backup.execute_committed(0, 1) == "NO-OP"

    state = backup.repository.get_state()
    assert state["last_executed"] == 1

    slot = backup._slot(0, 1)
    assert slot["executed"] == 1

    request_rows = backup.storage.query(
        "SELECT COUNT(*) AS count FROM pbft_requests"
    )
    assert request_rows[0]["count"] == 0

    # Re-execution must return the same result without advancing again.
    assert backup.execute_committed(0, 1) == "NO-OP"
    assert backup.repository.get_state()["last_executed"] == 1

def test_four_replicas_complete_pbft_no_op_consensus(cluster):
    nodes = cluster["nodes"]
    identities = cluster["identities"]

    digest = no_op_request_digest(
        membership_epoch=1,
        sequence=1,
    )

    payload = {
        "membership_epoch": 1,
        "view": 0,
        "sequence": 1,
        "request_digest": digest,
        "no_op": True,
    }

    pre_prepare = sign_pbft_message(
        identities[0],
        PBFTMessageType.PRE_PREPARE.value,
        payload_for_message(PBFTMessageType.PRE_PREPARE, payload),
    )

    prepares = []

    for replica_id, node in nodes.items():
        if replica_id == "replica-0":
            node._store_pre_prepare(pre_prepare, payload)
        else:
            transition = node.receive(pre_prepare)
            prepares.extend(transition.outgoing)

    assert len(prepares) == 3
    assert all(message["type"] == "PREPARE" for message in prepares)

    commits = []

    for prepare in prepares:
        sender = prepare["sender"]

        for replica_id, node in nodes.items():
            if replica_id == sender:
                continue

            transition = node.receive(prepare)
            commits.extend(transition.outgoing)

    assert {message["sender"] for message in commits} == set(nodes)

    for commit in commits:
        sender = commit["sender"]

        for replica_id, node in nodes.items():
            if replica_id != sender:
                node.receive(commit)

    for node in nodes.values():
        slot = node._slot(0, 1)

        assert slot["prepared"] == 1
        assert slot["committed"] == 1

        assert node.execute_committed(0, 1) == "NO-OP"
        assert node.execute_committed(0, 1) == "NO-OP"

        assert node.repository.get_state()["last_executed"] == 1

        request_rows = node.storage.query(
            "SELECT COUNT(*) AS count FROM pbft_requests"
        )
        assert request_rows[0]["count"] == 0


def test_accept_new_view_installs_pre_prepare_and_request(cluster):
    identities = cluster["identities"]
    membership = cluster["membership"]

    primary = next(
        identity
        for identity in identities
        if identity.replica_id
        == membership.primary_for_view(1).replica_id
    )

    request = make_valid_request()
    digest = transaction_request_digest(request)

    # Construct the old view's PRE-PREPARE.
    old_pre_prepare = sign_pbft_message(
        identities[0],
        PBFTMessageType.PRE_PREPARE.value,
        {
            "membership_epoch": membership.epoch,
            "view": 0,
            "sequence": 1,
            "request_digest": digest,
            "request": request.model_dump(mode="json"),
        },
    )

    # Two backup PREPARE messages form the f=1 prepared certificate.
    prepares = [
        sign_pbft_message(
            identities[index],
            PBFTMessageType.PREPARE.value,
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

    # The new primary preserves the previously prepared request.
    new_pre_prepare = sign_pbft_message(
        primary,
        PBFTMessageType.PRE_PREPARE.value,
        {
            "membership_epoch": membership.epoch,
            "view": 1,
            "sequence": 1,
            "request_digest": digest,
            "request": request.model_dump(mode="json"),
        },
    )

    # Construct the VIEW-CHANGE quorum.
    view_changes = []

    for identity in identities[:membership.commit_message_count]:
        view_changes.append(
            sign_pbft_message(
                identity,
                PBFTMessageType.VIEW_CHANGE.value,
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
        )

    # Construct the signed NEW-VIEW certificate.
    new_view = sign_pbft_message(
        primary,
        PBFTMessageType.NEW_VIEW.value,
        {
            "membership_epoch": membership.epoch,
            "view": 1,
            "view_changes": view_changes,
            "pre_prepares": [new_pre_prepare],
        },
    )

    # Install NEW-VIEW on the first backup.
    backup = cluster["nodes"]["replica-2"]
    transition = backup.receive(new_view)

    assert transition.accepted is True
    assert transition.phase == "PREPARE"
    assert transition.duplicate is False
    assert len(transition.outgoing) == 1

    first_prepare = transition.outgoing[0]

    assert first_prepare["type"] == PBFTMessageType.PREPARE.value
    assert first_prepare["sender"] == backup.replica_id
    assert first_prepare["payload"]["view"] == 1
    assert first_prepare["payload"]["sequence"] == 1
    assert first_prepare["payload"]["request_digest"] == digest

    # Keep all three backup PREPARE messages for the next phase.
    new_view_prepares = list(transition.outgoing)

    # Verify that the proposal and request were installed.
    slots = backup.storage.query(
        """
        SELECT view_number, sequence_number, request_digest,
               pre_prepare_json, prepared, committed, executed
        FROM pbft_slots
        WHERE view_number = 1 AND sequence_number = 1
        """
    )

    assert len(slots) == 1
    assert slots[0]["request_digest"] == digest
    assert slots[0]["prepared"] == 0
    assert slots[0]["committed"] == 0
    assert slots[0]["executed"] == 0

    requests = backup.storage.query(
        """
        SELECT client_id, request_id, request_digest,
               request_json, status, sequence_number
        FROM pbft_requests
        WHERE client_id = ? AND request_id = ?
        """,
        (request.client_id, request.request_id),
    )

    assert len(requests) == 1
    assert requests[0]["request_digest"] == digest
    assert requests[0]["status"] == "ORDERED"
    assert requests[0]["sequence_number"] == 1

    state = backup.repository.get_state()
    assert state["current_view"] == 1
    assert state["next_sequence"] == 2

    # Re-delivery must not create another local PREPARE vote.
    duplicate_transition = backup.install_new_view(new_view)

    assert duplicate_transition.accepted is True
    assert duplicate_transition.duplicate is True
    assert duplicate_transition.outgoing == []

    prepare_count = backup.storage.query(
        """
        SELECT COUNT(*) AS count
        FROM pbft_messages
        WHERE message_type = ?
          AND sender = ?
          AND view_number = 1
          AND sequence_number = 1
        """,
        (
            PBFTMessageType.PREPARE.value,
            backup.replica_id,
        ),
    )

    assert prepare_count[0]["count"] == 1

    # Install the same NEW-VIEW independently on the other replicas.
    primary_id = membership.primary_for_view(1).replica_id

    for replica_id, node in cluster["nodes"].items():
        if replica_id == backup.replica_id:
            continue

        replica_transition = node.install_new_view(new_view)

        assert replica_transition.accepted is True
        assert replica_transition.duplicate is False

        new_view_prepares.extend(replica_transition.outgoing)

        if replica_id == primary_id:
            # The new primary installs the proposal but sends no PREPARE.
            assert replica_transition.outgoing == []
        else:
            # Each remaining backup sends one PREPARE.
            assert len(replica_transition.outgoing) == 1

            prepare_message = replica_transition.outgoing[0]

            assert prepare_message["type"] == PBFTMessageType.PREPARE.value
            assert prepare_message["sender"] == replica_id
            assert prepare_message["payload"]["view"] == 1
            assert prepare_message["payload"]["sequence"] == 1

        state = node.repository.get_state()

        assert state["current_view"] == 1
        assert state["next_sequence"] == 2

        slot = node._slot(1, 1)

        assert slot is not None
        assert slot["request_digest"] == digest

    # There must be exactly three backup PREPARE messages.
    assert len(new_view_prepares) == 3

    # Broadcast PREPARE messages to the other replicas.
    commits_by_sender = {}

    for prepare_message in new_view_prepares:
        sender = prepare_message["sender"]

        for replica_id, node in cluster["nodes"].items():
            if replica_id == sender:
                continue

            result = node.receive(prepare_message)

            for commit_message in result.outgoing:
                if commit_message["type"] == PBFTMessageType.COMMIT.value:
                    commits_by_sender[commit_message["sender"]] = commit_message

    # Every replica must independently produce a COMMIT.
    assert set(commits_by_sender) == set(cluster["nodes"])

    # Broadcast COMMIT messages to the other replicas.
    for commit_message in commits_by_sender.values():
        sender = commit_message["sender"]

        for replica_id, node in cluster["nodes"].items():
            if replica_id == sender:
                continue

            node.receive(commit_message)

    # All replicas must commit the same view-1 slot.
    for node in cluster["nodes"].values():
        slot = node._slot(1, 1)

        assert slot is not None
        assert slot["prepared"] == 1
        assert slot["committed"] == 1



def test_execution_rejects_request_record_with_wrong_identity(cluster):
    request = make_valid_request()
    _, _, _, commits = broadcast_prepares(cluster, request)
    complete_commit_broadcast(cluster, commits)

    node = cluster["nodes"]["replica-0"]

    # Tamper with the persisted request identity while retaining
    # the committed slot and its original PRE-PREPARE.
    with node.storage.transaction() as conn:
        cursor = conn.execute(
            """
            UPDATE pbft_requests
            SET request_id = ?
            WHERE client_id = ? AND request_id = ?
            """,
            (
                "different-request",
                request.client_id,
                request.request_id,
            ),
        )
        assert cursor.rowcount == 1

    # Execution must not update a different request record.
    with pytest.raises(
        PBFTConsensusError,
        match="exactly one matching client request",
    ):
        node.execute_committed(0, 1)

    # The failed execution must roll back atomically.
    slot = node._slot(0, 1)
    assert slot["executed"] == 0
    assert node.repository.get_state()["last_executed"] == 0


def test_reexecution_rejects_missing_persisted_result(cluster):
    request = make_valid_request()
    _, _, _, commits = broadcast_prepares(cluster, request)
    complete_commit_broadcast(cluster, commits)

    node = cluster["nodes"]["replica-0"]

    assert node.execute_committed(0, 1) == "ACCEPTED"

    # Simulate corruption or loss of the persisted execution result.
    with node.storage.transaction() as conn:
        cursor = conn.execute(
            """
            UPDATE pbft_requests
            SET result_json = NULL
            WHERE client_id = ?
              AND request_id = ?
              AND request_digest = ?
              AND sequence_number = ?
            """,
            (
                request.client_id,
                request.request_id,
                transaction_request_digest(request),
                1,
            ),
        )
        assert cursor.rowcount == 1

    # Re-execution must not silently recompute or return an
    # unrelated result when the persisted result is missing.
    with pytest.raises(
        PBFTConsensusError,
        match="missing its persisted request result",
    ):
        node.execute_committed(0, 1)

    assert node.repository.get_state()["last_executed"] == 1


def test_backup_cannot_prepare_without_own_prepare_message(cluster):
    request = make_valid_request()

    primary = cluster["nodes"]["replica-0"]
    backup = cluster["nodes"]["replica-1"]

    proposal = primary.propose(request)
    pre_prepare = proposal.outgoing[0]
    payload = pre_prepare["payload"]

    # Install the PRE-PREPARE without generating the backup's own PREPARE.
    backup._store_pre_prepare(pre_prepare, payload)

    digest = transaction_request_digest(request)

    prepare_payload = {
        "membership_epoch": 1,
        "view": 0,
        "sequence": 1,
        "request_digest": digest,
    }

    # Deliver PREPARE messages from the other two backups.
    # The local backup's own PREPARE is deliberately missing.
    for replica_index in (2, 3):
        prepare = sign_pbft_message(
            cluster["identities"][replica_index],
            PBFTMessageType.PREPARE.value,
            payload_for_message(
                PBFTMessageType.PREPARE,
                prepare_payload,
            ),
        )

        transition = backup.receive(prepare)

        assert transition.outgoing == []

    slot = backup._slot(0, 1)

    assert slot is not None
    assert slot["prepared"] == 0
    assert slot["committed"] == 0

    own_prepares = backup._matching_senders(
        PBFTMessageType.PREPARE,
        0,
        1,
        digest,
    )

    assert backup.replica_id not in own_prepares

def test_replica_cannot_commit_without_own_commit_message(cluster):
    request = make_valid_request()

    primary = cluster["nodes"]["replica-0"]
    backup = cluster["nodes"]["replica-1"]

    proposal = primary.propose(request)
    pre_prepare = proposal.outgoing[0]

    # Install the proposal on the backup.
    backup._store_pre_prepare(
        pre_prepare,
        pre_prepare["payload"],
    )

    digest = transaction_request_digest(request)

    # Mark prepared to isolate the COMMIT certificate condition.
    with backup.storage.transaction() as conn:
        conn.execute(
            """
            UPDATE pbft_slots
            SET prepared = 1
            WHERE view_number = 0 AND sequence_number = 1
            """
        )

    commit_payload = {
        "membership_epoch": 1,
        "view": 0,
        "sequence": 1,
        "request_digest": digest,
    }

    # Persist three valid COMMIT messages from the other replicas.
    # The local backup has not issued its own COMMIT.
    for replica_index in (0, 2, 3):
        commit = sign_pbft_message(
            cluster["identities"][replica_index],
            PBFTMessageType.COMMIT.value,
            payload_for_message(
                PBFTMessageType.COMMIT,
                commit_payload,
            ),
        )

        assert backup.repository.append_verified_message(commit) is True

    commit_senders = backup._matching_senders(
        PBFTMessageType.COMMIT,
        0,
        1,
        digest,
    )

    assert len(commit_senders) == 3
    assert backup.replica_id not in commit_senders

    # Three other replicas are insufficient without our own COMMIT.
    committed = backup._mark_committed_if_quorum(
        0,
        1,
        digest,
    )

    assert committed is False

    slot = backup._slot(0, 1)

    assert slot["prepared"] == 1
    assert slot["committed"] == 0

def test_duplicate_client_request_does_not_persist_orphaned_vote(cluster):
    primary = cluster["nodes"]["replica-0"]
    request = make_valid_request()

    first = primary.propose(request)

    assert first.accepted is True
    assert primary.repository.get_state()["next_sequence"] == 2

    with pytest.raises(
        PBFTProtocolViolation,
        match="already been ordered",
    ):
        primary.propose(request)

    votes = primary.storage.query(
        """
        SELECT COUNT(*) AS count
        FROM pbft_local_votes
        WHERE replica_id = 'replica-0'
          AND view_number = 0
          AND sequence_number = 2
          AND message_type = 'PRE-PREPARE'
        """
    )

    messages = primary.storage.query(
        """
        SELECT COUNT(*) AS count
        FROM pbft_messages
        WHERE sender = 'replica-0'
          AND view_number = 0
          AND sequence_number = 2
          AND message_type = 'PRE-PREPARE'
        """
    )

    slots = primary.storage.query(
        """
        SELECT COUNT(*) AS count
        FROM pbft_slots
        WHERE view_number = 0
          AND sequence_number = 2
        """
    )

    assert votes[0]["count"] == 0
    assert messages[0]["count"] == 0
    assert slots[0]["count"] == 0
    assert primary.repository.get_state()["next_sequence"] == 2

    second_request = request.model_copy(
        update={
            "request_id": "request-002",
            "tx_id": "transaction-002",
        }
    )

    second = primary.propose(second_request)

    assert second.accepted is True
    assert second.outgoing[0]["payload"]["sequence"] == 2
    assert primary.repository.get_state()["next_sequence"] == 3


def test_pre_prepare_database_failure_rolls_back_all_proposal_writes(cluster):
    primary = cluster["nodes"]["replica-0"]
    request = make_valid_request()

    with primary.storage.transaction() as conn:
        conn.execute(
            """
            CREATE TRIGGER reject_pbft_slot_insert
            BEFORE INSERT ON pbft_slots
            BEGIN
                SELECT RAISE(ABORT, 'simulated slot storage failure');
            END;
            """
        )

    with pytest.raises(
        sqlite3.IntegrityError,
        match="simulated slot storage failure",
    ):
        primary.propose(request)

    for table in (
        "pbft_local_votes",
        "pbft_messages",
        "pbft_requests",
        "pbft_slots",
    ):
        rows = primary.storage.query(
            f"SELECT COUNT(*) AS count FROM {table}"
        )
        assert rows[0]["count"] == 0, table

    assert primary.repository.get_state()["next_sequence"] == 1

    with primary.storage.transaction() as conn:
        conn.execute("DROP TRIGGER reject_pbft_slot_insert")

    proposal = primary.propose(request)

    assert proposal.accepted is True
    assert proposal.outgoing[0]["payload"]["sequence"] == 1
    assert primary.repository.get_state()["next_sequence"] == 2


def test_three_matching_checkpoint_votes_stabilize_checkpoint(cluster):
    nodes = cluster["nodes"]

    request = make_valid_request()
    _, _, _, commits = broadcast_prepares(cluster, request)
    complete_commit_broadcast(cluster, commits)

    for node in nodes.values():
        assert node.execute_committed(0, 1) == "ACCEPTED"

    checkpoint_messages = {}

    for replica_id in ("replica-0", "replica-1", "replica-2"):
        transition = nodes[replica_id].create_checkpoint(1)

        assert transition.accepted is True
        assert transition.phase == "CHECKPOINT"
        assert len(transition.outgoing) == 1

        message = transition.outgoing[0]
        assert message["type"] == PBFTMessageType.CHECKPOINT.value
        assert message["sender"] == replica_id

        checkpoint_messages[replica_id] = message

    target = nodes["replica-2"]

    # The target already has its own checkpoint vote.
    # Two distinct remote votes complete the 2f+1 certificate.
    first = target.receive(checkpoint_messages["replica-0"])
    assert first.accepted is True
    assert first.duplicate is False

    second = target.receive(checkpoint_messages["replica-1"])
    assert second.accepted is True
    assert second.duplicate is False

    rows = target.storage.query(
        """
        SELECT sequence_number, state_digest, stable, certificate_json
        FROM pbft_checkpoints
        WHERE sequence_number = 1
        """
    )

    assert len(rows) == 1
    assert rows[0]["stable"] == 1
    assert rows[0]["state_digest"] == checkpoint_messages[
        "replica-0"
    ]["payload"]["state_digest"]
    assert rows[0]["certificate_json"]

    state = target.repository.get_state()
    assert state["low_watermark"] == 1


def test_duplicate_checkpoint_delivery_does_not_create_another_vote(cluster):
    nodes = cluster["nodes"]

    request = make_valid_request()
    _, _, _, commits = broadcast_prepares(cluster, request)
    complete_commit_broadcast(cluster, commits)

    for node in nodes.values():
        node.execute_committed(0, 1)

    messages = {}

    for replica_id in ("replica-0", "replica-1", "replica-2"):
        messages[replica_id] = nodes[replica_id].create_checkpoint(
            1
        ).outgoing[0]

    target = nodes["replica-2"]

    first = target.receive(messages["replica-0"])
    assert first.duplicate is False

    duplicate = target.receive(messages["replica-0"])
    assert duplicate.accepted is True
    assert duplicate.duplicate is True

    votes = target.storage.query(
        """
        SELECT COUNT(*) AS count
        FROM pbft_checkpoint_votes
        WHERE replica_id = 'replica-0'
          AND membership_epoch = 1
          AND sequence_number = 1
        """
    )
    assert votes[0]["count"] == 1

    completed = target.receive(messages["replica-1"])
    assert completed.accepted is True

    checkpoint = target.storage.query(
        """
        SELECT stable
        FROM pbft_checkpoints
        WHERE sequence_number = 1
        """
    )
    assert checkpoint[0]["stable"] == 1


def test_checkpoint_equivocation_from_same_replica_is_rejected(cluster):
    nodes = cluster["nodes"]
    identities = cluster["identities"]

    request = make_valid_request()
    _, _, _, commits = broadcast_prepares(cluster, request)
    complete_commit_broadcast(cluster, commits)

    for node in nodes.values():
        node.execute_committed(0, 1)

    target = nodes["replica-2"]
    original = nodes["replica-0"].create_checkpoint(1).outgoing[0]

    target.receive(original)

    conflicting_payload = payload_for_message(
        PBFTMessageType.CHECKPOINT,
        {
            "membership_epoch": 1,
            "sequence": 1,
            "state_digest": "b" * 64,
        },
    )

    conflicting_message = sign_pbft_message(
        identities[0],
        PBFTMessageType.CHECKPOINT.value,
        conflicting_payload,
    )

    with pytest.raises(PBFTCheckpointConflict):
        target.receive(conflicting_message)

    votes = target.storage.query(
        """
        SELECT COUNT(*) AS count
        FROM pbft_checkpoint_votes
        WHERE replica_id = 'replica-0'
          AND membership_epoch = 1
          AND sequence_number = 1
        """
    )
    assert votes[0]["count"] == 1


def test_checkpoint_cannot_stabilize_with_mismatching_local_snapshot(cluster):
    nodes = cluster["nodes"]

    request = make_valid_request()
    _, _, _, commits = broadcast_prepares(cluster, request)
    complete_commit_broadcast(cluster, commits)

    for node in nodes.values():
        node.execute_committed(0, 1)

    target = nodes["replica-3"]

    # Corrupt the locally persisted execution result.
    with target.storage.transaction() as conn:
        cursor = conn.execute(
            """
            UPDATE pbft_requests
            SET result_json = 'null'
            WHERE client_id = ?
              AND request_id = ?
              AND request_digest = ?
              AND sequence_number = 1
            """,
            (
                request.client_id,
                request.request_id,
                transaction_request_digest(request),
            ),
        )
        assert cursor.rowcount == 1

    remote_checkpoint = nodes["replica-0"].create_checkpoint(
        1
    ).outgoing[0]

    with pytest.raises(PBFTRepositoryError):
        target.receive(remote_checkpoint)

    checkpoint_rows = target.storage.query(
        """
        SELECT COUNT(*) AS count
        FROM pbft_checkpoints
        WHERE sequence_number = 1
        """
    )
    assert checkpoint_rows[0]["count"] == 0

def test_initiate_view_change_uses_genesis_checkpoint_and_persists_vote(cluster):
    node = cluster["nodes"]["replica-1"]

    transition = node.initiate_view_change(1)

    assert transition.accepted is True
    assert transition.phase == "VIEW-CHANGE"
    assert transition.duplicate is False
    assert len(transition.outgoing) == 1

    message = transition.outgoing[0]
    payload = message["payload"]

    assert message["type"] == "VIEW-CHANGE"
    assert message["sender"] == node.replica_id
    assert payload["membership_epoch"] == cluster["membership"].epoch
    assert payload["new_view"] == 1
    assert payload["stable_checkpoint"]["sequence"] == 0
    assert payload["stable_checkpoint"]["state_digest"] == (
        cluster["membership"].genesis_digest
    )
    assert payload["prepared_certificates"] == []

    persisted = node.repository.get_view_change_messages(1)

    assert len(persisted) == 1
    assert persisted[0]["sender"] == node.replica_id


def test_repeated_view_change_returns_original_persisted_vote(cluster):
    node = cluster["nodes"]["replica-1"]

    first = node.initiate_view_change(1)
    second = node.initiate_view_change(1)

    assert first.accepted is True
    assert second.accepted is True
    assert first.duplicate is False
    assert second.duplicate is True
    assert second.outgoing == first.outgoing

    persisted = node.repository.get_view_change_messages(1)

    assert len(persisted) == 1


def test_view_change_includes_verified_prepared_certificate(cluster):
    request = make_valid_request()

    broadcast_prepares(cluster, request)

    node = cluster["nodes"]["replica-1"]
    transition = node.initiate_view_change(1)

    assert transition.accepted is True

    message = transition.outgoing[0]
    certificates = message["payload"]["prepared_certificates"]

    assert len(certificates) == 1

    certificate = certificates[0]

    assert certificate["membership_epoch"] == cluster["membership"].epoch
    assert certificate["view"] == 0
    assert certificate["sequence"] == 1
    assert certificate["request_digest"] == transaction_request_digest(request)
    assert certificate["pre_prepare"]["type"] == "PRE-PREPARE"

    prepare_senders = {
        prepare["sender"]
        for prepare in certificate["prepares"]
    }

    assert "replica-0" not in prepare_senders
    assert len(prepare_senders) >= cluster["membership"].prepare_message_count


@pytest.mark.parametrize("target_view", [True, False, 0, -1, "1"])
def test_view_change_rejects_invalid_target_view(cluster, target_view):
    node = cluster["nodes"]["replica-1"]

    with pytest.raises(ValueError, match="positive integer"):
        node.initiate_view_change(target_view)


def test_view_change_rejects_target_not_above_current_view(cluster):
    node = cluster["nodes"]["replica-1"]

    with node.storage.transaction() as conn:
        conn.execute(
            """
            UPDATE pbft_state
            SET current_view = 1
            WHERE singleton = 1
            """
        )

    with pytest.raises(PBFTProtocolViolation, match="greater than"):
        node.initiate_view_change(1)


def test_view_change_does_not_fall_back_to_genesis_after_execution(cluster):
    request = make_valid_request()
    _, _, _, commits = broadcast_prepares(cluster, request)
    complete_commit_broadcast(cluster, commits)

    node = cluster["nodes"]["replica-1"]
    assert node.execute_committed(0, 1) == "ACCEPTED"

    with pytest.raises(
        PBFTRepositoryError,
        match="no locally stable checkpoint",
    ):
        node.initiate_view_change(1)


def test_new_view_builder_installs_deterministic_quorum(cluster):
    nodes = cluster["nodes"]
    primary_id = cluster["membership"].primary_for_view(1).replica_id
    primary = nodes[primary_id]

    # Each replica creates and persists its own VIEW-CHANGE.
    for replica_id in ("replica-0", "replica-1", "replica-2"):
        node = nodes[replica_id]
        transition = node.initiate_view_change(1)

        assert len(transition.outgoing) == 1
        assert transition.outgoing[0]["type"] == "VIEW-CHANGE"

        # Deliver remote VIEW-CHANGE messages to the new primary.
        if replica_id != primary_id:
            primary.repository.append_verified_message(
                transition.outgoing[0]
            )

    result = primary._maybe_create_new_view(1)

    assert result is not None
    assert result.accepted is True
    assert result.phase == "NEW-VIEW"
    assert result.outgoing[0]["type"] == "NEW-VIEW"

    new_view = result.outgoing[0]

    assert new_view["sender"] == primary_id
    assert new_view["payload"]["view"] == 1

    selected_senders = [
        message["sender"]
        for message in new_view["payload"]["view_changes"]
    ]

    assert selected_senders == [
        primary_id,
        *sorted(
            sender
            for sender in selected_senders
            if sender != primary_id
        ),
    ]

    assert len(selected_senders) == cluster["membership"].commit_message_count

    from dpqc.pbft.certificates import verify_new_view_message

    assert verify_new_view_message(
        new_view,
        cluster["membership"],
    ) is True

    assert primary.repository.get_state()["current_view"] == 1


def test_new_view_builder_waits_for_view_change_quorum(cluster):
    nodes = cluster["nodes"]
    primary_id = cluster["membership"].primary_for_view(1).replica_id
    primary = nodes[primary_id]

    # Only the primary and one backup have changed views.
    for replica_id in (primary_id, "replica-0"):
        transition = nodes[replica_id].initiate_view_change(1)

        if replica_id != primary_id:
            primary.repository.append_verified_message(
                transition.outgoing[0]
            )

    result = primary._maybe_create_new_view(1)

    assert result is None
    assert primary.repository.get_state()["current_view"] == 0


def test_new_view_builder_requires_primary_view_change(cluster):
    nodes = cluster["nodes"]
    primary_id = cluster["membership"].primary_for_view(1).replica_id
    primary = nodes[primary_id]

    # Three other replicas send VIEW-CHANGE messages, but the
    # designated new primary has not sent its own message.
    for replica_id in ("replica-0", "replica-2", "replica-3"):
        transition = nodes[replica_id].initiate_view_change(1)

        primary.repository.append_verified_message(
            transition.outgoing[0]
        )

    result = primary._maybe_create_new_view(1)

    assert result is None
    assert primary.repository.get_state()["current_view"] == 0


def test_new_view_builder_preserves_prepared_transaction(cluster):
    request = make_valid_request()

    # Establish genuine prepared-certificate evidence in view 0.
    broadcast_prepares(cluster, request)

    nodes = cluster["nodes"]
    membership = cluster["membership"]
    primary_id = membership.primary_for_view(1).replica_id
    primary = nodes[primary_id]

    # Collect a deterministic VIEW-CHANGE quorum.
    for replica_id in ("replica-0", "replica-1", "replica-2"):
        transition = nodes[replica_id].initiate_view_change(1)

        assert transition.outgoing[0]["type"] == "VIEW-CHANGE"

        if replica_id != primary_id:
            primary.repository.append_verified_message(
                transition.outgoing[0]
            )

    result = primary._maybe_create_new_view(1)

    assert result is not None
    assert result.accepted is True

    new_view = result.outgoing[0]
    assert new_view["type"] == "NEW-VIEW"

    pre_prepares = new_view["payload"]["pre_prepares"]

    assert len(pre_prepares) == 1

    new_pre_prepare = pre_prepares[0]
    payload = new_pre_prepare["payload"]

    assert new_pre_prepare["type"] == "PRE-PREPARE"
    assert new_pre_prepare["sender"] == primary_id
    assert payload["view"] == 1
    assert payload["sequence"] == 1
    assert payload["request_digest"] == transaction_request_digest(request)
    assert payload["request"] == request.model_dump(mode="json")
    assert payload.get("no_op") is None

    from dpqc.pbft.certificates import verify_new_view_message

    assert verify_new_view_message(new_view, membership) is True


def test_new_view_builder_fills_gap_with_deterministic_no_op(cluster):
    identities = cluster["identities"]
    membership = cluster["membership"]
    nodes = cluster["nodes"]

    request = make_valid_request()
    digest = transaction_request_digest(request)

    # Create a valid prepared certificate for sequence 2.
    # Sequence 1 is deliberately absent.
    old_pre_prepare = sign_pbft_message(
        identities[0],
        PBFTMessageType.PRE_PREPARE.value,
        {
            "membership_epoch": membership.epoch,
            "view": 0,
            "sequence": 2,
            "request_digest": digest,
            "request": request.model_dump(mode="json"),
        },
    )

    prepares = [
        sign_pbft_message(
            identities[index],
            PBFTMessageType.PREPARE.value,
            {
                "membership_epoch": membership.epoch,
                "view": 0,
                "sequence": 2,
                "request_digest": digest,
            },
        )
        for index in (1, 2)
    ]

    prepared_certificate = {
        "membership_epoch": membership.epoch,
        "view": 0,
        "sequence": 2,
        "request_digest": digest,
        "pre_prepare": old_pre_prepare,
        "prepares": prepares,
    }

    primary_id = membership.primary_for_view(1).replica_id
    primary = nodes[primary_id]

    # The new primary contributes its own VIEW-CHANGE.
    own_transition = primary.initiate_view_change(1)
    assert own_transition.outgoing[0]["type"] == "VIEW-CHANGE"

    # Two other replicas report the valid prepared certificate.
    for index in (0, 2):
        remote_view_change = sign_pbft_message(
            identities[index],
            PBFTMessageType.VIEW_CHANGE.value,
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

        primary.repository.append_verified_message(remote_view_change)

    result = primary._maybe_create_new_view(1)

    assert result is not None
    assert result.accepted is True

    new_view = result.outgoing[0]
    assert new_view["type"] == "NEW-VIEW"

    pre_prepares = new_view["payload"]["pre_prepares"]
    assert len(pre_prepares) == 2

    # Sequence 1 must be filled with the deterministic no-op.
    first_payload = pre_prepares[0]["payload"]

    assert first_payload["sequence"] == 1
    assert first_payload["no_op"] is True
    assert first_payload.get("request") is None
    assert first_payload["request_digest"] == no_op_request_digest(
        membership.epoch,
        1,
    )

    # Sequence 2 must preserve the prepared transaction.
    second_payload = pre_prepares[1]["payload"]

    assert second_payload["sequence"] == 2
    assert second_payload["request_digest"] == digest
    assert second_payload["request"] == request.model_dump(mode="json")
    assert second_payload.get("no_op") is None

    from dpqc.pbft.certificates import verify_new_view_message

    assert verify_new_view_message(new_view, membership) is True

    # The new primary must have installed both consecutive slots.
    state = primary.repository.get_state()
    assert state["current_view"] == 1
    assert state["next_sequence"] == 3

    slots = primary.storage.query(
        """
        SELECT sequence_number, request_digest, pre_prepare_json
        FROM pbft_slots
        WHERE view_number = 1
        ORDER BY sequence_number
        """
    )

    assert [row["sequence_number"] for row in slots] == [1, 2]


def test_new_view_builder_rejects_conflicting_highest_checkpoints(cluster):
    identities = cluster["identities"]
    membership = cluster["membership"]
    nodes = cluster["nodes"]

    primary_id = membership.primary_for_view(1).replica_id
    primary = nodes[primary_id]

    # The new primary contributes its own genesis VIEW-CHANGE.
    primary.initiate_view_change(1)

    # Two independently valid checkpoint certificates at sequence 1,
    # but with conflicting state digests.
    for index, digest in ((0, "a" * 64), (2, "b" * 64)):
        checkpoint_messages = [
            sign_pbft_message(
                identity,
                PBFTMessageType.CHECKPOINT.value,
                {
                    "membership_epoch": membership.epoch,
                    "sequence": 1,
                    "state_digest": digest,
                },
            )
            for identity in identities[:3]
        ]

        remote_view_change = sign_pbft_message(
            identities[index],
            PBFTMessageType.VIEW_CHANGE.value,
            {
                "membership_epoch": membership.epoch,
                "new_view": 1,
                "stable_checkpoint": {
                    "membership_epoch": membership.epoch,
                    "sequence": 1,
                    "state_digest": digest,
                    "checkpoint_messages": checkpoint_messages,
                },
                "prepared_certificates": [],
            },
        )

        primary.repository.append_verified_message(remote_view_change)

    with pytest.raises(
        PBFTSafetyViolation,
        match="Conflicting stable checkpoint digests",
    ):
        primary._maybe_create_new_view(1)

    # The builder must not install a view based on conflicting checkpoints.
    assert primary.repository.get_state()["current_view"] == 0


@pytest.mark.parametrize(
    "target_view",
    [True, False, 0, -1, 1.5, "1", None],
)
def test_new_view_builder_rejects_invalid_target_view(
    cluster,
    target_view,
):
    node = cluster["nodes"][cluster["identities"][0].replica_id]

    with pytest.raises(
        PBFTProtocolViolation,
        match="Target view must be a positive integer",
    ):
        node._maybe_create_new_view(target_view)


def test_new_view_builder_rejects_already_installed_view(cluster):
    nodes = cluster["nodes"]
    membership = cluster["membership"]

    primary_id = membership.primary_for_view(1).replica_id
    primary = nodes[primary_id]

    # Establish a valid VIEW-CHANGE quorum and install view 1.
    for replica_id in ("replica-0", "replica-1", "replica-2"):
        transition = nodes[replica_id].initiate_view_change(1)

        if replica_id != primary_id:
            primary.repository.append_verified_message(
                transition.outgoing[0]
            )

    result = primary._maybe_create_new_view(1)

    assert result is not None
    assert result.accepted is True
    assert primary.repository.get_state()["current_view"] == 1

    # The already-installed view must not be built again.
    with pytest.raises(
        PBFTProtocolViolation,
        match="Target view must be greater than the current view",
    ):
        primary._maybe_create_new_view(1)

    assert primary.repository.get_state()["current_view"] == 1


def test_receive_view_change_builds_new_view_at_quorum(cluster):
    nodes = cluster["nodes"]
    membership = cluster["membership"]

    primary_id = membership.primary_for_view(1).replica_id
    primary = nodes[primary_id]

    own = primary.initiate_view_change(1)
    assert own.outgoing[0]["type"] == "VIEW-CHANGE"

    remote_ids = sorted(
        replica_id
        for replica_id in nodes
        if replica_id != primary_id
    )

    first_message = nodes[remote_ids[0]].initiate_view_change(
        1
    ).outgoing[0]

    first = primary.receive(first_message)

    assert first.accepted is True
    assert first.phase == "VIEW-CHANGE"
    assert first.outgoing == []

    # Exact retransmission must not create another vote.
    duplicate = primary.receive(first_message)

    assert duplicate.accepted is True
    assert duplicate.duplicate is True
    assert duplicate.outgoing == []

    second_message = nodes[remote_ids[1]].initiate_view_change(
        1
    ).outgoing[0]

    completed = primary.receive(second_message)

    assert completed.accepted is True
    assert completed.phase == "NEW-VIEW"
    assert completed.outgoing[0]["type"] == "NEW-VIEW"
    assert primary.repository.get_state()["current_view"] == 1

    # A late duplicate after installation must not rebuild NEW-VIEW.
    late_duplicate = primary.receive(second_message)

    assert late_duplicate.accepted is True
    assert late_duplicate.duplicate is True
    assert late_duplicate.outgoing == []
    assert primary.repository.get_state()["current_view"] == 1


def test_non_primary_receive_does_not_build_new_view(cluster):
    nodes = cluster["nodes"]
    membership = cluster["membership"]

    primary_id = membership.primary_for_view(1).replica_id
    non_primary_id = next(
        replica_id
        for replica_id in sorted(nodes)
        if replica_id != primary_id
    )
    non_primary = nodes[non_primary_id]

    remote_ids = [
        replica_id
        for replica_id in sorted(nodes)
        if replica_id != non_primary_id
    ]

    for replica_id in remote_ids[:2]:
        message = nodes[replica_id].initiate_view_change(
            1
        ).outgoing[0]

        transition = non_primary.receive(message)

        assert transition.accepted is True
        assert transition.phase == "VIEW-CHANGE"
        assert transition.outgoing == []

    assert non_primary.repository.get_state()["current_view"] == 0



def test_equivocating_prepare_sender_is_not_counted_for_either_digest(cluster):
    identities = cluster["identities"]
    nodes = cluster["nodes"]

    equivocator = identities[1]

    first = sign_pbft_message(
        equivocator,
        "PREPARE",
        {
            "membership_epoch": 1,
            "view": 0,
            "sequence": 1,
            "request_digest": "a" * 64,
        },
    )

    second = sign_pbft_message(
        equivocator,
        "PREPARE",
        {
            "membership_epoch": 1,
            "view": 0,
            "sequence": 1,
            "request_digest": "b" * 64,
        },
    )

    repository = nodes["replica-0"].repository

    assert repository.append_verified_message(first) is True
    assert repository.append_verified_message(second) is True

    messages = repository.get_messages(
        view=0,
        sequence=1,
        message_type="PREPARE",
    )

    # Preserve both signed messages as equivocation evidence.
    assert len(messages) == 2

    # The equivocator must not count toward either quorum.
    for digest in ("a" * 64, "b" * 64):
        senders = nodes["replica-0"]._matching_senders(
            PBFTMessageType.PREPARE,
            0,
            1,
            digest,
        )
        assert "replica-1" not in senders

def test_equivocating_commit_sender_is_not_counted_for_either_digest(cluster):
    identities = cluster["identities"]
    nodes = cluster["nodes"]

    equivocator = identities[1]

    first = sign_pbft_message(
        equivocator,
        "COMMIT",
        {
            "membership_epoch": 1,
            "view": 0,
            "sequence": 1,
            "request_digest": "a" * 64,
        },
    )

    second = sign_pbft_message(
        equivocator,
        "COMMIT",
        {
            "membership_epoch": 1,
            "view": 0,
            "sequence": 1,
            "request_digest": "b" * 64,
        },
    )

    repository = nodes["replica-0"].repository

    assert repository.append_verified_message(first) is True
    assert repository.append_verified_message(second) is True

    messages = repository.get_messages(
        view=0,
        sequence=1,
        message_type="COMMIT",
    )

    # Preserve both signed messages as equivocation evidence.
    assert len(messages) == 2

    # The equivocator must not count toward either quorum.
    for digest in ("a" * 64, "b" * 64):
        senders = nodes["replica-0"]._matching_senders(
            PBFTMessageType.COMMIT,
            0,
            1,
            digest,
        )
        assert "replica-1" not in senders

def test_view_change_certificate_excludes_known_equivocator(cluster):
    request = make_valid_request()
    broadcast_prepares(cluster, request)

    node = cluster["nodes"]["replica-1"]
    conflicting_prepare = sign_pbft_message(
        cluster["identities"][2],
        "PREPARE",
        {
            "membership_epoch": 1,
            "view": 0,
            "sequence": 1,
            "request_digest": "f" * 64,
        },
    )

    assert node.repository.append_verified_message(conflicting_prepare) is True

    transition = node.initiate_view_change(1)
    assert transition.accepted is True

    certificate = transition.outgoing[0]["payload"]["prepared_certificates"][0]
    prepare_senders = {
        prepare["sender"] for prepare in certificate["prepares"]
    }

    assert "replica-2" not in prepare_senders
    assert len(prepare_senders) >= cluster["membership"].prepare_message_count


def test_view_change_fails_when_equivocators_leave_insufficient_prepares(cluster):
    request = make_valid_request()
    broadcast_prepares(cluster, request)

    node = cluster["nodes"]["replica-1"]

    for index in (2, 3):
        conflicting_prepare = sign_pbft_message(
            cluster["identities"][index],
            "PREPARE",
            {
                "membership_epoch": 1,
                "view": 0,
                "sequence": 1,
                "request_digest": "f" * 64,
            },
        )
        assert node.repository.append_verified_message(conflicting_prepare) is True

    with pytest.raises(
        PBFTSafetyViolation,
        match="incomplete or invalid certificate evidence",
    ):
        node.initiate_view_change(1)


def test_primary_does_not_prepare_when_equivocators_leave_insufficient_votes(cluster):
    request = make_valid_request()
    primary = cluster["nodes"]["replica-0"]

    proposal = primary.propose(request)
    digest = transaction_request_digest(request)
    conflicting_digest = "f" * 64

    prepare_payload = {
        "membership_epoch": 1,
        "view": 0,
        "sequence": 1,
        "request_digest": digest,
    }
    conflicting_payload = {
        **prepare_payload,
        "request_digest": conflicting_digest,
    }

    # Two backups equivocate; only replica-3 remains eligible.
    for replica_index in (1, 2):
        for payload in (prepare_payload, conflicting_payload):
            message = sign_pbft_message(
                cluster["identities"][replica_index],
                PBFTMessageType.PREPARE.value,
                payload_for_message(PBFTMessageType.PREPARE, payload),
            )
            assert primary.repository.append_verified_message(message) is True

    honest_prepare = sign_pbft_message(
        cluster["identities"][3],
        PBFTMessageType.PREPARE.value,
        payload_for_message(PBFTMessageType.PREPARE, prepare_payload),
    )
    assert primary.repository.append_verified_message(honest_prepare) is True

    eligible = primary._matching_senders(
        PBFTMessageType.PREPARE,
        0,
        1,
        digest,
    )
    assert eligible == {"replica-3"}

    outgoing = primary._maybe_commit(0, 1, digest)

    slot = primary._slot(0, 1)
    assert outgoing == []
    assert slot is not None
    assert slot["prepared"] == 0
    assert slot["committed"] == 0


def test_equivocating_commit_senders_cannot_reach_commit_quorum(cluster):
    request, _, _, _ = broadcast_prepares(cluster, make_valid_request())
    primary = cluster["nodes"]["replica-0"]
    digest = transaction_request_digest(request)
    conflicting_digest = "e" * 64

    commit_payload = {
        "membership_epoch": 1,
        "view": 0,
        "sequence": 1,
        "request_digest": digest,
    }
    conflicting_payload = {
        **commit_payload,
        "request_digest": conflicting_digest,
    }

    # The local replica and replica-1 provide valid matching COMMITs.
    for replica_index in (0, 1):
        identity = cluster["identities"][replica_index]
        existing_senders = primary._matching_senders(
            PBFTMessageType.COMMIT,
            0,
            1,
            digest,
        )

        if identity.replica_id in existing_senders:
            continue

        message = sign_pbft_message(
            identity,
            PBFTMessageType.COMMIT.value,
            payload_for_message(PBFTMessageType.COMMIT, commit_payload),
        )
        assert primary.repository.append_verified_message(message) is True

    # Replicas 2 and 3 each sign two different digests for the same slot.
    for replica_index in (2, 3):
        for payload in (commit_payload, conflicting_payload):
            message = sign_pbft_message(
                cluster["identities"][replica_index],
                PBFTMessageType.COMMIT.value,
                payload_for_message(PBFTMessageType.COMMIT, payload),
            )
            assert primary.repository.append_verified_message(message) is True

    eligible = primary._matching_senders(
        PBFTMessageType.COMMIT,
        0,
        1,
        digest,
    )
    assert eligible == {"replica-0", "replica-1"}

    committed = primary._mark_committed_if_quorum(0, 1, digest)

    slot = primary._slot(0, 1)
    assert committed is False
    assert slot is not None
    assert slot["prepared"] == 1
    assert slot["committed"] == 0

def test_matching_senders_rejects_malformed_persisted_message(cluster):
    node = cluster["nodes"]["replica-0"]
    storage = cluster["storages"]["replica-0"]

    with storage.transaction() as connection:
        connection.execute(
            """
            INSERT INTO pbft_messages (
                message_hash,
                message_type,
                sender,
                membership_epoch,
                view_number,
                sequence_number,
                request_digest,
                message_json,
                received_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "malformed-consensus-test-row",
                "PREPARE",
                "replica-1",
                1,
                0,
                1,
                "a" * 64,
                "{invalid-json",
                0.0,
            ),
        )

    with pytest.raises(
        PBFTRepositoryError,
        match="Malformed persisted PREPARE message",
    ):
        node._matching_senders(
            PBFTMessageType.PREPARE,
            0,
            1,
            "a" * 64,
        )
