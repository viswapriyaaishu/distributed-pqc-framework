import pytest
from pydantic import ValidationError

from dpqc.crypto import ALGORITHMS
from dpqc.distributed.serialization import b64e
from dpqc.pbft.authentication import (
    generate_replica_identity,
    sign_pbft_message,
)
from dpqc.pbft.messages import (
    PBFTMessageType,
    PrePreparePayload,
    PreparePayload,
    CommitPayload,
    ReplyPayload,
    CheckpointPayload,
    PBFTResult,
    TransactionRequest,
    SignedPBFTMessage,
    payload_for_message,
    transaction_request_digest,
    validate_pbft_message,
)

pytestmark = pytest.mark.unit


@pytest.fixture
def transaction_request():
    identity = generate_replica_identity("client-key", "Ed25519")

    message = b"PBFT transaction test"
    signature = __import__(
        "dpqc.crypto", fromlist=["get_provider"]
    ).get_provider("Ed25519").sign(message, identity.secret_key)

    return TransactionRequest(
        request_id="request-001",
        client_id="client-001",
        client_timestamp=1,
        tx_id="transaction-001",
        algorithm="Ed25519",
        public_key_b64=b64e(identity.public_key),
        message_b64=b64e(message),
        signature_b64=b64e(signature),
    )


def test_transaction_request_digest_is_deterministic(transaction_request):
    first = transaction_request_digest(transaction_request)
    second = transaction_request_digest(transaction_request)

    assert first == second
    assert len(first) == 64


def test_empty_transaction_message_is_allowed():
    identity = generate_replica_identity("client-key", "Ed25519")
    signature = __import__(
        "dpqc.crypto", fromlist=["get_provider"]
    ).get_provider("Ed25519").sign(b"", identity.secret_key)

    request = TransactionRequest(
        request_id="request-empty",
        client_id="client-001",
        client_timestamp=1,
        tx_id="transaction-empty",
        algorithm="Ed25519",
        public_key_b64=b64e(identity.public_key),
        message_b64="",
        signature_b64=b64e(signature),
    )

    assert request.message_b64 == ""


def test_pre_prepare_requires_matching_request_digest(transaction_request):
    digest = transaction_request_digest(transaction_request)

    payload = PrePreparePayload(
        membership_epoch=1,
        view=0,
        sequence=1,
        request_digest=digest,
        request=transaction_request,
    )

    assert payload.request_digest == digest

    with pytest.raises(ValidationError):
        PrePreparePayload(
            membership_epoch=1,
            view=0,
            sequence=1,
            request_digest="0" * 64,
            request=transaction_request,
        )


@pytest.mark.parametrize(
    "message_type,payload_model",
    [
        (
            PBFTMessageType.PRE_PREPARE,
            PrePreparePayload,
        ),
        (
            PBFTMessageType.PREPARE,
            PreparePayload,
        ),
        (
            PBFTMessageType.COMMIT,
            CommitPayload,
        ),
        (
            PBFTMessageType.REPLY,
            ReplyPayload,
        ),
        (
            PBFTMessageType.CHECKPOINT,
            CheckpointPayload,
        ),
    ],
)
def test_each_message_payload_has_a_strict_schema(
    message_type,
    payload_model,
    transaction_request,
):
    digest = transaction_request_digest(transaction_request)

    common = {
        "membership_epoch": 1,
        "view": 0,
        "sequence": 1,
        "request_digest": digest,
    }

    if message_type == PBFTMessageType.PRE_PREPARE:
        common["request"] = transaction_request.model_dump(mode="json")
    elif message_type == PBFTMessageType.REPLY:
        common["request_id"] = transaction_request.request_id
        common["result"] = PBFTResult.ACCEPTED.value
    elif message_type == PBFTMessageType.CHECKPOINT:
        common = {
            "membership_epoch": 1,
            "sequence": 1,
            "state_digest": digest,
        }

    validated = payload_model.model_validate(common)
    assert validated is not None


def test_signed_pre_prepare_message_validates(transaction_request):
    identity = generate_replica_identity("replica-0", "ML-DSA-65")
    digest = transaction_request_digest(transaction_request)

    payload = payload_for_message(
        PBFTMessageType.PRE_PREPARE,
        {
            "membership_epoch": 1,
            "view": 0,
            "sequence": 1,
            "request_digest": digest,
            "request": transaction_request.model_dump(mode="json"),
        },
    )

    signed = sign_pbft_message(identity, "PRE-PREPARE", payload)
    validated = validate_pbft_message(signed)

    assert validated.sender == "replica-0"
    assert validated.algorithm == "ML-DSA-65"
    assert validated.type == "PRE-PREPARE"


def test_signed_prepare_message_validates():
    identity = generate_replica_identity("replica-1", "Falcon-512")

    payload = payload_for_message(
        PBFTMessageType.PREPARE,
        {
            "membership_epoch": 1,
            "view": 0,
            "sequence": 7,
            "request_digest": "a" * 64,
        },
    )

    signed = sign_pbft_message(identity, "PREPARE", payload)

    assert validate_pbft_message(signed).type == "PREPARE"


def test_extra_envelope_field_is_rejected():
    identity = generate_replica_identity("replica-0", "Ed25519")
    payload = payload_for_message(
        PBFTMessageType.COMMIT,
        {
            "membership_epoch": 1,
            "view": 0,
            "sequence": 1,
            "request_digest": "b" * 64,
        },
    )

    signed = sign_pbft_message(identity, "COMMIT", payload)
    signed["unexpected"] = True

    with pytest.raises(ValidationError):
        validate_pbft_message(signed)


def test_invalid_message_type_is_rejected():
    message = {
        "protocol": "DPQC-PBFT",
        "version": 1,
        "domain": "DPQC-PBFT-REPLICA-MESSAGE-V1",
        "type": "MAJORITY-VOTE",
        "sender": "replica-0",
        "algorithm": "Ed25519",
        "payload": {},
        "signature": b64e(b"fake-signature"),
    }

    with pytest.raises(ValidationError):
        SignedPBFTMessage.model_validate(message)


def test_invalid_algorithm_is_rejected():
    message = {
        "protocol": "DPQC-PBFT",
        "version": 1,
        "domain": "DPQC-PBFT-REPLICA-MESSAGE-V1",
        "type": "COMMIT",
        "sender": "replica-0",
        "algorithm": "UNKNOWN",
        "payload": {},
        "signature": b64e(b"fake-signature"),
    }

    with pytest.raises(ValidationError):
        SignedPBFTMessage.model_validate(message)


def test_string_sequence_number_is_rejected():
    with pytest.raises(ValidationError):
        PreparePayload(
            membership_epoch=1,
            view=0,
            sequence="1",
            request_digest="c" * 64,
        )


def test_boolean_sequence_number_is_rejected():
    with pytest.raises(ValidationError):
        PreparePayload(
            membership_epoch=1,
            view=0,
            sequence=True,
            request_digest="c" * 64,
        )


def test_transaction_request_rejects_unknown_algorithm():
    identity = generate_replica_identity("client-key", "Ed25519")

    with pytest.raises(ValidationError):
        TransactionRequest(
            request_id="request-001",
            client_id="client-001",
            client_timestamp=1,
            tx_id="transaction-001",
            algorithm="UNKNOWN",
            public_key_b64=b64e(identity.public_key),
            message_b64=b64e(b"hello"),
            signature_b64=b64e(b"signature"),
        )


def test_transaction_request_rejects_invalid_base64():
    with pytest.raises(ValidationError):
        TransactionRequest(
            request_id="request-001",
            client_id="client-001",
            client_timestamp=1,
            tx_id="transaction-001",
            algorithm="Ed25519",
            public_key_b64="%%%invalid%%%",
            message_b64=b64e(b"hello"),
            signature_b64=b64e(b"signature"),
        )


def test_all_six_algorithms_are_supported_for_replica_messages():
    for algorithm in ALGORITHMS:
        identity = generate_replica_identity("replica-test", algorithm)

        payload = payload_for_message(
            PBFTMessageType.COMMIT,
            {
                "membership_epoch": 1,
                "view": 0,
                "sequence": 1,
                "request_digest": "d" * 64,
            },
        )

        signed = sign_pbft_message(identity, "COMMIT", payload)
        validated = validate_pbft_message(signed)

        assert validated.algorithm == algorithm
