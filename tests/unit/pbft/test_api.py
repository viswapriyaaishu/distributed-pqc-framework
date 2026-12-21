
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from dpqc.crypto import ALGORITHMS, get_provider
from dpqc.distributed.serialization import b64e
from dpqc.pbft.api import create_app
from dpqc.pbft.authentication import generate_replica_identity
from dpqc.pbft.consensus import PBFTConsensus
from dpqc.pbft.messages import TransactionRequest
from dpqc.pbft.membership import ReplicaMember, ReplicaMembership
from dpqc.pbft.repository import PBFTRepository
from dpqc.pbft.storage import PBFTStorage

pytestmark = pytest.mark.unit

TOKEN = "pbft-api-test-token"


@pytest.fixture
def api_cluster():
    identities = [
        generate_replica_identity(f"replica-{i}", algorithm)
        for i, algorithm in enumerate(ALGORITHMS[:4])
    ]

    members = [
        ReplicaMember(
            identity=identity.public_identity,
            host="127.0.0.1",
            port=9201 + index,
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

    yield nodes, storages

    for storage in storages.values():
        storage.close()


def make_request() -> TransactionRequest:
    provider = get_provider("Ed25519")
    public_key, secret_key = provider.generate_keypair()

    message = b"PBFT API test transaction"
    signature = provider.sign(message, secret_key)

    return TransactionRequest(
        request_id="api-request-001",
        client_id="api-client-001",
        client_timestamp=1,
        tx_id="api-transaction-001",
        algorithm="Ed25519",
        public_key_b64=b64e(public_key),
        message_b64=b64e(message),
        signature_b64=b64e(signature),
    )


def make_client(consensus):
    app = create_app(
        consensus,
        auth_token=TOKEN,
        broadcast_enabled=False,
    )
    return TestClient(app)


def test_health_endpoint(api_cluster):
    nodes, _ = api_cluster
    client = make_client(nodes["replica-0"])

    response = client.get("/health")

    assert response.status_code == 200

    data = response.json()

    assert data["status"] == "healthy"
    assert data["protocol"] == "DPQC-PBFT"
    assert data["replica_id"] == "replica-0"
    assert data["membership_epoch"] == 1
    assert data["replica_count"] == 4


def test_state_requires_transport_token(api_cluster):
    nodes, _ = api_cluster
    client = make_client(nodes["replica-0"])

    response = client.get("/state")

    assert response.status_code == 401


def test_state_returns_replica_state(api_cluster):
    nodes, _ = api_cluster
    client = make_client(nodes["replica-0"])

    response = client.get(
        "/state",
        headers={"X-DPQC-PBFT-Token": TOKEN},
    )

    assert response.status_code == 200

    data = response.json()

    assert data["replica_id"] == "replica-0"
    assert data["membership_epoch"] == 1
    assert data["current_view"] == 0
    assert data["last_executed"] == 0


def test_primary_can_submit_proposal_without_network_broadcast(api_cluster):
    nodes, _ = api_cluster
    client = make_client(nodes["replica-0"])

    response = client.post(
        "/proposals",
        headers={"X-DPQC-PBFT-Token": TOKEN},
        json=make_request().model_dump(mode="json"),
    )

    assert response.status_code == 200

    data = response.json()

    assert data["accepted"] is True
    assert data["phase"] == "PRE-PREPARE"
    assert data["replica_id"] == "replica-0"
    assert data["outgoing_count"] == 1
    assert data["deliveries"] == []


def test_backup_proposal_is_rejected_by_api(api_cluster):
    nodes, _ = api_cluster
    client = make_client(nodes["replica-1"])

    response = client.post(
        "/proposals",
        headers={"X-DPQC-PBFT-Token": TOKEN},
        json=make_request().model_dump(mode="json"),
    )

    assert response.status_code == 400
    assert "Only the primary" in response.json()["detail"]


def test_missing_transport_token_is_rejected(api_cluster):
    nodes, _ = api_cluster
    client = make_client(nodes["replica-0"])

    response = client.post(
        "/proposals",
        json=make_request().model_dump(mode="json"),
    )

    assert response.status_code == 401


def test_checkpoint_endpoint_requires_transport_token(api_cluster):
    nodes, _ = api_cluster
    client = make_client(nodes["replica-0"])

    response = client.post("/checkpoints/1")

    assert response.status_code == 401


def test_checkpoint_endpoint_rejects_non_positive_sequence(api_cluster):
    nodes, _ = api_cluster
    client = make_client(nodes["replica-0"])

    response = client.post(
        "/checkpoints/0",
        headers={"X-DPQC-PBFT-Token": TOKEN},
    )

    assert response.status_code == 422
    assert response.json()["detail"] == "Checkpoint sequence must be positive."


def test_checkpoint_endpoint_rejects_negative_sequence(api_cluster):
    nodes, _ = api_cluster
    client = make_client(nodes["replica-0"])

    response = client.post(
        "/checkpoints/-1",
        headers={"X-DPQC-PBFT-Token": TOKEN},
    )

    assert response.status_code == 422

def test_view_change_endpoint_requires_transport_token(api_cluster):
    nodes, _ = api_cluster
    client = make_client(nodes["replica-0"])

    response = client.post("/view-changes/1")

    assert response.status_code == 401


def test_view_change_endpoint_rejects_non_positive_target(api_cluster):
    nodes, _ = api_cluster
    client = make_client(nodes["replica-0"])

    response = client.post(
        "/view-changes/0",
        headers={"X-DPQC-PBFT-Token": TOKEN},
    )

    assert response.status_code == 422
    assert response.json()["detail"] == (
        "Target view must be a positive integer."
    )


def test_view_change_endpoint_creates_signed_vote(api_cluster):
    nodes, _ = api_cluster
    client = make_client(nodes["replica-0"])

    response = client.post(
        "/view-changes/1",
        headers={"X-DPQC-PBFT-Token": TOKEN},
    )

    assert response.status_code == 200

    data = response.json()
    assert data["accepted"] is True
    assert data["phase"] == "VIEW-CHANGE"
    assert data["duplicate"] is False
    assert data["replica_id"] == "replica-0"
    assert data["target_view"] == 1
    assert data["outgoing_count"] == 1
    assert data["deliveries"] == []

    messages = nodes["replica-0"].repository.get_view_change_messages(1)
    assert len(messages) == 1
    assert messages[0]["sender"] == "replica-0"
