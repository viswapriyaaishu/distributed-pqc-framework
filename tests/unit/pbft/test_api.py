
from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from dpqc.crypto import ALGORITHMS, get_provider
from dpqc.distributed.serialization import b64e
from dpqc.pbft.api import create_app
from dpqc.pbft.authentication import generate_replica_identity
from dpqc.pbft.consensus import PBFTConsensus
from dpqc.pbft.messages import TransactionRequest
from dpqc.pbft.membership import ReplicaMember, ReplicaMembership
from dpqc.pbft.recovery import build_recovery_bundle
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



def prepare_api_recovery_history(nodes):
    primary = nodes["replica-0"]
    proposal = primary.propose(make_request())
    pre_prepare = proposal.outgoing[0]

    prepares = []
    for replica_id, node in nodes.items():
        if replica_id != "replica-0":
            prepares.extend(node.receive(pre_prepare).outgoing)

    unique_prepares = {
        message["sender"]: message for message in prepares
    }

    commits = []
    for prepare in prepares:
        sender = prepare["sender"]
        for replica_id, node in nodes.items():
            if replica_id != sender:
                commits.extend(node.receive(prepare).outgoing)

    unique_commits = {
        message["sender"]: message for message in commits
    }

    for replica_id, node in nodes.items():
        for sender, commit in unique_commits.items():
            if sender != replica_id:
                node.receive(commit)

    return primary


def test_recovery_bundle_endpoint_requires_transport_token(api_cluster):
    nodes, _ = api_cluster
    client = make_client(nodes["replica-0"])

    response = client.get("/recovery/bundle")

    assert response.status_code == 401


def test_recovery_bundle_endpoint_rejects_unexecuted_history(api_cluster):
    nodes, _ = api_cluster
    prepare_api_recovery_history(nodes)
    client = make_client(nodes["replica-0"])

    response = client.get(
        "/recovery/bundle",
        headers={"X-DPQC-PBFT-Token": TOKEN},
    )

    assert response.status_code == 409
    assert "executed history" in response.json()["detail"]


def test_recovery_bundle_endpoint_exports_and_installs_history(api_cluster):
    nodes, _ = api_cluster
    source = prepare_api_recovery_history(nodes)

    assert source.execute_committed(0, 1) == "ACCEPTED"

    source_client = make_client(source)
    export_response = source_client.get(
        "/recovery/bundle",
        headers={"X-DPQC-PBFT-Token": TOKEN},
    )

    assert export_response.status_code == 200
    bundle = export_response.json()
    assert bundle["source_replica_id"] == "replica-0"

    destination_identity = nodes["replica-3"].identity
    destination_storage = PBFTStorage(":memory:")
    try:
        destination_repository = PBFTRepository(
            destination_storage,
            source.membership,
            "replica-3",
        )
        destination = PBFTConsensus(
            destination_identity,
            source.membership,
            destination_repository,
        )
        destination_client = make_client(destination)

        install_response = destination_client.post(
            "/recovery/install",
            headers={"X-DPQC-PBFT-Token": TOKEN},
            json=bundle,
        )

        assert install_response.status_code == 200
        assert install_response.json()["accepted"] is True
        assert destination.repository.get_state()["last_executed"] == 1
    finally:
        destination_storage.close()


def test_recovery_install_rejects_invalid_bundle_without_state_change(
    api_cluster,
):
    nodes, _ = api_cluster
    destination = nodes["replica-3"]
    client = make_client(destination)

    response = client.post(
        "/recovery/install",
        headers={"X-DPQC-PBFT-Token": TOKEN},
        json={"protocol": "INVALID"},
    )

    assert response.status_code == 409
    assert destination.repository.get_state()["last_executed"] == 0

def test_background_recovery_catches_up_empty_replica(
    api_cluster,
    monkeypatch,
):
    nodes, _ = api_cluster
    source = prepare_api_recovery_history(nodes)

    assert source.execute_committed(0, 1) == "ACCEPTED"
    bundle = build_recovery_bundle(
        source.repository,
        source.replica_id,
    )

    class FakeResponse:
        def __init__(self, status_code, payload=None):
            self.status_code = status_code
            self._payload = payload

        def json(self):
            return self._payload

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            self.args = args
            self.kwargs = kwargs

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, traceback):
            return False

        async def get(self, url, headers=None):
            if "127.0.0.1:9201/" in url:
                return FakeResponse(200, bundle)
            return FakeResponse(503)

    monkeypatch.setattr(
        "dpqc.pbft.api.httpx.AsyncClient",
        FakeAsyncClient,
    )

    destination_storage = PBFTStorage(":memory:")
    try:
        destination_identity = nodes["replica-3"].identity
        destination_repository = PBFTRepository(
            destination_storage,
            source.membership,
            "replica-3",
        )
        destination = PBFTConsensus(
            destination_identity,
            source.membership,
            destination_repository,
        )

        app = create_app(
            destination,
            auth_token=TOKEN,
            broadcast_enabled=False,
            recovery_enabled=True,
            recovery_interval=0.01,
            recovery_max_interval=0.05,
        )

        with TestClient(app) as client:
            deadline = time.monotonic() + 5.0
            health = None

            while time.monotonic() < deadline:
                health = client.get("/health").json()
                if health["ready"]:
                    break
                time.sleep(0.01)

            assert health is not None
            assert health["ready"] is True, health
            assert health["recovery_enabled"] is True
            assert destination.repository.get_state()["last_executed"] == 1
            assert health["recovery_last_success"] is not None

    finally:
        destination_storage.close()

def test_background_recovery_retries_after_peer_outage(
    api_cluster,
    monkeypatch,
):
    nodes, _ = api_cluster
    source = prepare_api_recovery_history(nodes)

    assert source.execute_committed(0, 1) == "ACCEPTED"
    bundle = build_recovery_bundle(
        source.repository,
        source.replica_id,
    )

    class FakeResponse:
        def __init__(self, status_code, payload=None):
            self.status_code = status_code
            self._payload = payload

        def json(self):
            return self._payload

    class FakeAsyncClient:
        source_attempts = 0

        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, traceback):
            return False

        async def get(self, url, headers=None):
            if "127.0.0.1:9201/" in url:
                type(self).source_attempts += 1
                if type(self).source_attempts <= 3:
                    return FakeResponse(503)
                return FakeResponse(200, bundle)

            return FakeResponse(503)

    monkeypatch.setattr(
        "dpqc.pbft.api.httpx.AsyncClient",
        FakeAsyncClient,
    )

    destination_storage = PBFTStorage(":memory:")
    try:
        destination = PBFTConsensus(
            nodes["replica-3"].identity,
            source.membership,
            PBFTRepository(
                destination_storage,
                source.membership,
                "replica-3",
            ),
        )

        app = create_app(
            destination,
            auth_token=TOKEN,
            broadcast_enabled=False,
            recovery_enabled=True,
            recovery_interval=0.01,
            recovery_max_interval=0.05,
        )

        with TestClient(app) as client:
            deadline = time.monotonic() + 5.0
            health = None

            while time.monotonic() < deadline:
                health = client.get("/health").json()
                if health["ready"]:
                    break
                time.sleep(0.01)

            assert health is not None
            assert health["ready"] is True, health
            assert FakeAsyncClient.source_attempts >= 4
            assert destination.repository.get_state()["last_executed"] == 1
            assert health["recovery_last_success"] is not None

    finally:
        destination_storage.close()


def test_background_recovery_rejects_orphan_state_at_equal_sequence(
    api_cluster,
    monkeypatch,
):
    nodes, _ = api_cluster
    source = nodes["replica-0"]
    bundle = build_recovery_bundle(
        source.repository,
        source.replica_id,
    )
    assert len(bundle["slots"]) == 0

    class FakeResponse:
        def __init__(self, status_code, payload=None):
            self.status_code = status_code
            self._payload = payload

        def json(self):
            return self._payload

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, traceback):
            return False

        async def get(self, url, headers=None):
            if "127.0.0.1:9201/" in url:
                return FakeResponse(200, bundle)
            return FakeResponse(503)

    monkeypatch.setattr(
        "dpqc.pbft.api.httpx.AsyncClient",
        FakeAsyncClient,
    )

    destination_storage = PBFTStorage(":memory:")
    try:
        destination = PBFTConsensus(
            nodes["replica-3"].identity,
            source.membership,
            PBFTRepository(
                destination_storage,
                source.membership,
                "replica-3",
            ),
        )

        with destination_storage.transaction() as conn:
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
                    1,
                    1.0,
                ),
            )

        app = create_app(
            destination,
            auth_token=TOKEN,
            broadcast_enabled=False,
            recovery_enabled=True,
            recovery_interval=0.01,
            recovery_max_interval=0.05,
        )

        with TestClient(app) as client:
            deadline = time.monotonic() + 5.0
            health = None

            while time.monotonic() < deadline:
                health = client.get("/health").json()
                if health["recovery_last_error"]:
                    break
                time.sleep(0.01)

            assert health is not None
            assert health["ready"] is False, health
            assert health["recovery_enabled"] is True
            assert "unverified local request" in health["recovery_last_error"]
            assert destination.repository.get_state()["last_executed"] == 0

            orphan = destination_storage.query(
                "SELECT request_id FROM pbft_requests"
            )
            assert orphan == [{"request_id": "orphan-request"}]

    finally:
        destination_storage.close()
