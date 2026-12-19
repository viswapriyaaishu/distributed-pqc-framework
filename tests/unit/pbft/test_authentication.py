import copy

import pytest

from dpqc.crypto import ALGORITHMS
from dpqc.pbft.authentication import (
    ReplicaPublicIdentity,
    generate_replica_identity,
    sign_pbft_message,
    verify_pbft_message,
)

pytestmark = pytest.mark.unit


@pytest.fixture(params=ALGORITHMS)
def signed_message(request):
    identity = generate_replica_identity("replica-1", request.param)

    message = sign_pbft_message(
        identity,
        "PREPARE",
        {
            "view": 0,
            "sequence": 1,
            "request_digest": "test-digest",
            "membership_epoch": 1,
        },
    )

    return identity, message


def test_valid_message_is_authenticated(signed_message):
    identity, message = signed_message

    assert verify_pbft_message(message, identity.public_identity) is True


def test_tampered_payload_is_rejected(signed_message):
    identity, message = signed_message
    tampered = copy.deepcopy(message)
    tampered["payload"]["sequence"] = 99

    assert verify_pbft_message(tampered, identity.public_identity) is False


def test_wrong_replica_identity_is_rejected(signed_message):
    identity, message = signed_message

    wrong_identity = ReplicaPublicIdentity(
        replica_id="replica-2",
        algorithm=identity.algorithm,
        public_key=identity.public_key,
    )

    assert verify_pbft_message(message, wrong_identity) is False


def test_wrong_algorithm_is_rejected(signed_message):
    identity, message = signed_message

    other_algorithm = next(
        algorithm
        for algorithm in ALGORITHMS
        if algorithm != identity.algorithm
    )

    wrong_identity = ReplicaPublicIdentity(
        replica_id=identity.replica_id,
        algorithm=other_algorithm,
        public_key=identity.public_key,
    )

    assert verify_pbft_message(message, wrong_identity) is False


def test_unexpected_field_is_rejected(signed_message):
    identity, message = signed_message
    altered = dict(message)
    altered["admin"] = True

    assert verify_pbft_message(altered, identity.public_identity) is False


def test_invalid_base64_signature_is_rejected(signed_message):
    identity, message = signed_message
    altered = dict(message)
    altered["signature"] = "%%%invalid-base64%%%"

    assert verify_pbft_message(altered, identity.public_identity) is False


def test_signature_from_another_replica_is_rejected(signed_message):
    identity, message = signed_message

    other = generate_replica_identity(
        "replica-2",
        identity.algorithm,
    )

    assert verify_pbft_message(message, other.public_identity) is False


def test_modified_message_type_is_rejected(signed_message):
    identity, message = signed_message
    altered = dict(message)
    altered["type"] = "COMMIT"

    assert verify_pbft_message(altered, identity.public_identity) is False


def test_modified_protocol_domain_is_rejected(signed_message):
    identity, message = signed_message
    altered = dict(message)
    altered["domain"] = "OTHER-PROTOCOL"

    assert verify_pbft_message(altered, identity.public_identity) is False
