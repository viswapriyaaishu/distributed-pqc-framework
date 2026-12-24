import pytest

from dpqc.crypto import ALGORITHMS
from dpqc.pbft.authentication import generate_replica_identity, sign_pbft_message
from dpqc.pbft.certificates import (
    PBFTCertificateError,
    verify_checkpoint_certificate,
    verify_new_view_message,
    verify_view_change_message,
)
from dpqc.pbft.membership import ReplicaMember, ReplicaMembership
from dpqc.pbft.messages import CheckpointCertificate


pytestmark = pytest.mark.unit


def make_members():
    members = []
    identities = []

    for index, algorithm in enumerate(ALGORITHMS[:4]):
        identity = generate_replica_identity(f"replica-{index}", algorithm)
        identities.append(identity)
        members.append(
            ReplicaMember(
                identity=identity.public_identity,
                host="127.0.0.1",
                port=9001 + index,
            )
        )

    return ReplicaMembership(members, epoch=1, max_byzantine=1), identities


def make_checkpoint_message(identity, sequence=10, digest="a" * 64, epoch=1):
    return sign_pbft_message(
        identity,
        "CHECKPOINT",
        {
            "membership_epoch": epoch,
            "sequence": sequence,
            "state_digest": digest,
        },
    )


def make_certificate(identities, sequence=10, digest="a" * 64):
    return CheckpointCertificate(
        membership_epoch=1,
        sequence=sequence,
        state_digest=digest,
        checkpoint_messages=[
            make_checkpoint_message(identity, sequence, digest)
            for identity in identities[:3]
        ],
    )


def test_valid_genesis_checkpoint_uses_membership_digest():
    membership, _ = make_members()

    certificate = CheckpointCertificate(
        membership_epoch=1,
        sequence=0,
        state_digest=membership.genesis_digest,
        checkpoint_messages=[],
    )

    assert verify_checkpoint_certificate(certificate, membership) is True


def test_genesis_checkpoint_rejects_arbitrary_digest():
    membership, _ = make_members()

    certificate = CheckpointCertificate(
        membership_epoch=1,
        sequence=0,
        state_digest="0" * 64,
        checkpoint_messages=[],
    )

    with pytest.raises(PBFTCertificateError, match="genesis checkpoint digest"):
        verify_checkpoint_certificate(certificate, membership)


def test_valid_non_genesis_checkpoint_requires_three_signatures():
    membership, identities = make_members()
    certificate = make_certificate(identities)

    assert verify_checkpoint_certificate(certificate, membership) is True


def test_checkpoint_rejects_insufficient_signatures():
    membership, identities = make_members()

    certificate = CheckpointCertificate(
        membership_epoch=1,
        sequence=10,
        state_digest="a" * 64,
        checkpoint_messages=[
            make_checkpoint_message(identity)
            for identity in identities[:2]
        ],
    )

    with pytest.raises(PBFTCertificateError, match="at least 3"):
        verify_checkpoint_certificate(certificate, membership)


def test_checkpoint_rejects_duplicate_senders():
    membership, identities = make_members()

    certificate = CheckpointCertificate(
        membership_epoch=1,
        sequence=10,
        state_digest="a" * 64,
        checkpoint_messages=[
            make_checkpoint_message(identities[0]),
            make_checkpoint_message(identities[0]),
            make_checkpoint_message(identities[1]),
        ],
    )

    with pytest.raises(PBFTCertificateError, match="duplicate"):
        verify_checkpoint_certificate(certificate, membership)


def test_checkpoint_rejects_invalid_signature():
    membership, identities = make_members()
    messages = [
        make_checkpoint_message(identity)
        for identity in identities[:3]
    ]
    messages[0]["signature"] = "ZmFrZQ=="

    certificate = CheckpointCertificate(
        membership_epoch=1,
        sequence=10,
        state_digest="a" * 64,
        checkpoint_messages=messages,
    )

    with pytest.raises(PBFTCertificateError, match="invalid checkpoint signature"):
        verify_checkpoint_certificate(certificate, membership)


def test_checkpoint_rejects_mismatched_digest():
    membership, identities = make_members()

    messages = [
        make_checkpoint_message(identities[0], digest="a" * 64),
        make_checkpoint_message(identities[1], digest="b" * 64),
        make_checkpoint_message(identities[2], digest="a" * 64),
    ]

    certificate = CheckpointCertificate(
        membership_epoch=1,
        sequence=10,
        state_digest="a" * 64,
        checkpoint_messages=messages,
    )

    with pytest.raises(PBFTCertificateError, match="digest mismatch"):
        verify_checkpoint_certificate(certificate, membership)


def test_checkpoint_rejects_wrong_epoch():
    membership, identities = make_members()
    certificate = CheckpointCertificate(
        membership_epoch=2,
        sequence=10,
        state_digest="a" * 64,
        checkpoint_messages=[
            make_checkpoint_message(identity, epoch=2)
            for identity in identities[:3]
        ],
    )

    with pytest.raises(PBFTCertificateError, match="epoch mismatch"):
        verify_checkpoint_certificate(certificate, membership)


def test_checkpoint_rejects_unregistered_sender():
    membership, identities = make_members()
    outsider = generate_replica_identity("outsider", "Ed25519")

    messages = [
        make_checkpoint_message(identities[0]),
        make_checkpoint_message(identities[1]),
        make_checkpoint_message(outsider),
    ]

    certificate = CheckpointCertificate(
        membership_epoch=1,
        sequence=10,
        state_digest="a" * 64,
        checkpoint_messages=messages,
    )

    with pytest.raises(PBFTCertificateError, match="not in membership"):
        verify_checkpoint_certificate(certificate, membership)


def test_checkpoint_rejects_wrong_sequence():
    membership, identities = make_members()

    messages = [
        make_checkpoint_message(identities[0], sequence=10),
        make_checkpoint_message(identities[1], sequence=11),
        make_checkpoint_message(identities[2], sequence=10),
    ]

    certificate = CheckpointCertificate(
        membership_epoch=1,
        sequence=10,
        state_digest="a" * 64,
        checkpoint_messages=messages,
    )

    with pytest.raises(PBFTCertificateError, match="sequence mismatch"):
        verify_checkpoint_certificate(certificate, membership)


from dpqc.distributed.serialization import canonical_json
from dpqc.pbft.certificates import verify_prepared_certificate
from dpqc.pbft.messages import (
    PreparedCertificate,
    TransactionRequest,
    transaction_request_digest,
    no_op_request_digest,
)


def make_transaction_request():
    import base64

    encoded = base64.b64encode(b"test-data").decode("ascii")

    return TransactionRequest(
        request_id="request-1",
        client_id="client-1",
        client_timestamp=1,
        tx_id="transaction-1",
        algorithm="Ed25519",
        public_key_b64=encoded,
        message_b64=encoded,
        signature_b64=encoded,
    )


def make_prepared_certificate(identities, membership):
    request = make_transaction_request()
    digest = transaction_request_digest(request)
    view = 0
    sequence = 1

    primary = membership.primary_for_view(view).identity.replica_id
    primary_identity = next(
        identity for identity in identities
        if identity.replica_id == primary
    )

    pre_prepare_payload = {
        "membership_epoch": membership.epoch,
        "view": view,
        "sequence": sequence,
        "request_digest": digest,
        "request": request.model_dump(mode="json"),
    }

    pre_prepare = sign_pbft_message(
        primary_identity,
        "PRE-PREPARE",
        pre_prepare_payload,
    )

    backup_identities = [
        identity for identity in identities
        if identity.replica_id != primary
    ]

    prepares = [
        sign_pbft_message(
            identity,
            "PREPARE",
            {
                "membership_epoch": membership.epoch,
                "view": view,
                "sequence": sequence,
                "request_digest": digest,
            },
        )
        for identity in backup_identities[:membership.prepare_message_count]
    ]

    certificate = PreparedCertificate(
        membership_epoch=membership.epoch,
        view=view,
        sequence=sequence,
        request_digest=digest,
        pre_prepare=pre_prepare,
        prepares=prepares,
    )

    return certificate, primary_identity, backup_identities


def make_prepared_membership(max_byzantine=1):
    identities = [
        generate_replica_identity(f"replica-{index}", "Ed25519")
        for index in range(1, 5)
    ]

    members = [
        ReplicaMember(
            identity=identity.public_identity,
            host="127.0.0.1",
            port=9000 + index,
        )
        for index, identity in enumerate(identities, start=1)
    ]

    membership = ReplicaMembership(
        members,
        epoch=1,
        max_byzantine=max_byzantine,
    )

    return membership, identities


def test_valid_prepared_certificate():
    membership, identities = make_prepared_membership()
    certificate, _, _ = make_prepared_certificate(identities, membership)

    assert verify_prepared_certificate(certificate, membership) is True


def test_prepared_certificate_rejects_wrong_primary():
    membership, identities = make_prepared_membership()
    certificate, primary, backups = make_prepared_certificate(
        identities, membership
    )

    wrong_primary = backups[0]
    request = make_transaction_request()
    digest = certificate.request_digest

    certificate = certificate.model_copy(
        update={
            "pre_prepare": sign_pbft_message(
                wrong_primary,
                "PRE-PREPARE",
                {
                    "membership_epoch": 1,
                    "view": 0,
                    "sequence": 1,
                    "request_digest": digest,
                    "request": request.model_dump(mode="json"),
                },
            )
        }
    )

    with pytest.raises(PBFTCertificateError, match="deterministic primary"):
        verify_prepared_certificate(certificate, membership)


def test_prepared_certificate_rejects_insufficient_prepares():
    membership, identities = make_prepared_membership()
    certificate, _, _ = make_prepared_certificate(identities, membership)

    certificate = certificate.model_copy(update={"prepares": []})

    with pytest.raises(PBFTCertificateError, match="at least 2"):
        verify_prepared_certificate(certificate, membership)


def test_prepared_certificate_rejects_duplicate_prepare_senders():
    membership, identities = make_prepared_membership()
    certificate, _, _ = make_prepared_certificate(identities, membership)

    certificate = certificate.model_copy(
        update={
            "prepares": [
                certificate.prepares[0],
                certificate.prepares[0],
            ]
        }
    )

    with pytest.raises(PBFTCertificateError, match="duplicate PREPARE"):
        verify_prepared_certificate(certificate, membership)


def test_prepared_certificate_rejects_invalid_prepare_signature():
    membership, identities = make_prepared_membership()
    certificate, _, _ = make_prepared_certificate(identities, membership)

    messages = list(certificate.prepares)
    messages[0]["signature"] = "ZmFrZQ=="

    certificate = certificate.model_copy(update={"prepares": messages})

    with pytest.raises(PBFTCertificateError, match="invalid PREPARE signature"):
        verify_prepared_certificate(certificate, membership)


def test_prepared_certificate_rejects_mismatched_prepare_digest():
    membership, identities = make_prepared_membership()
    certificate, _, backups = make_prepared_certificate(identities, membership)

    messages = list(certificate.prepares)
    messages[0] = sign_pbft_message(
        backups[0],
        "PREPARE",
        {
            "membership_epoch": 1,
            "view": 0,
            "sequence": 1,
            "request_digest": "f" * 64,
        },
    )

    certificate = certificate.model_copy(update={"prepares": messages})

    with pytest.raises(PBFTCertificateError, match="request_digest"):
        verify_prepared_certificate(certificate, membership)


def test_prepared_certificate_rejects_wrong_epoch():
    membership, identities = make_prepared_membership()
    certificate, _, _ = make_prepared_certificate(identities, membership)

    certificate = certificate.model_copy(
        update={"membership_epoch": 2}
    )

    with pytest.raises(PBFTCertificateError, match="epoch mismatch"):
        verify_prepared_certificate(certificate, membership)


def test_zero_fault_membership_allows_zero_prepare_messages():
    membership, identities = make_prepared_membership(max_byzantine=0)
    certificate, _, _ = make_prepared_certificate(identities, membership)

    certificate = certificate.model_copy(update={"prepares": []})

    assert verify_prepared_certificate(certificate, membership) is True



def make_view_change_message(
    identity,
    membership,
    *,
    epoch=None,
    new_view=1,
    checkpoint_digest=None,
    prepared_certificates=None,
):
    if epoch is None:
        epoch = membership.epoch

    if checkpoint_digest is None:
        checkpoint_digest = membership.genesis_digest

    payload = {
        "membership_epoch": epoch,
        "new_view": new_view,
        "stable_checkpoint": {
            "membership_epoch": epoch,
            "sequence": 0,
            "state_digest": checkpoint_digest,
            "checkpoint_messages": [],
        },
        "prepared_certificates": prepared_certificates or [],
    }

    return sign_pbft_message(identity, "VIEW-CHANGE", payload)


def test_valid_signed_view_change_message():
    membership, identities = make_members()

    message = make_view_change_message(identities[0], membership)

    assert verify_view_change_message(message, membership) is True


def test_view_change_rejects_invalid_outer_signature():
    membership, identities = make_members()

    message = make_view_change_message(identities[0], membership)
    message["signature"] = "ZmFrZQ=="

    with pytest.raises(PBFTCertificateError, match="invalid VIEW-CHANGE signature"):
        verify_view_change_message(message, membership)


def test_view_change_rejects_unregistered_sender():
    membership, _ = make_members()
    outsider = generate_replica_identity("outsider", "Ed25519")

    message = make_view_change_message(outsider, membership)

    with pytest.raises(PBFTCertificateError, match="not in membership"):
        verify_view_change_message(message, membership)


def test_view_change_rejects_wrong_membership_epoch():
    membership, identities = make_members()

    message = make_view_change_message(
        identities[0],
        membership,
        epoch=2,
    )

    with pytest.raises(PBFTCertificateError, match="membership epoch mismatch"):
        verify_view_change_message(message, membership)


def test_view_change_rejects_wrong_expected_target_view():
    membership, identities = make_members()

    message = make_view_change_message(
        identities[0],
        membership,
        new_view=1,
    )

    with pytest.raises(PBFTCertificateError, match="target view mismatch"):
        verify_view_change_message(
            message,
            membership,
            expected_new_view=2,
        )


def test_view_change_rejects_invalid_genesis_checkpoint():
    membership, identities = make_members()

    message = make_view_change_message(
        identities[0],
        membership,
        checkpoint_digest="0" * 64,
    )

    with pytest.raises(
        PBFTCertificateError,
        match="invalid stable checkpoint",
    ):
        verify_view_change_message(message, membership)


def test_view_change_rejects_invalid_embedded_prepared_certificate():
    membership, identities = make_prepared_membership()

    certificate, _, _ = make_prepared_certificate(identities, membership)
    prepared_data = certificate.model_dump(mode="json")

    prepared_data["prepares"][0]["signature"] = "ZmFrZQ=="

    message = make_view_change_message(
        identities[0],
        membership,
        prepared_certificates=[prepared_data],
    )

    with pytest.raises(
        PBFTCertificateError,
        match="invalid prepared certificate",
    ):
        verify_view_change_message(message, membership)

def make_new_view_message(
    identities,
    membership,
    *,
    view=1,
    view_changes=None,
    signer=None,
    pre_prepares=None,
):
    if view_changes is None:
        view_changes = [
            make_view_change_message(
                identity,
                membership,
                new_view=view,
            )
            for identity in identities[:3]
        ]

    if signer is None:
        primary_id = membership.primary_for_view(view).identity.replica_id
        signer = next(
            identity for identity in identities
            if identity.replica_id == primary_id
        )

    return sign_pbft_message(
        signer,
        "NEW-VIEW",
        {
            "membership_epoch": membership.epoch,
            "view": view,
            "view_changes": view_changes,
            "pre_prepares": pre_prepares or [],
        },
    )


def test_valid_new_view_message():
    membership, identities = make_members()

    message = make_new_view_message(identities, membership)

    assert verify_new_view_message(message, membership) is True


def test_new_view_rejects_insufficient_view_change_quorum():
    membership, identities = make_members()

    view_changes = [
        make_view_change_message(identity, membership)
        for identity in identities[:2]
    ]

    message = make_new_view_message(
        identities,
        membership,
        view_changes=view_changes,
    )

    with pytest.raises(PBFTCertificateError):
        verify_new_view_message(message, membership)


def test_new_view_rejects_duplicate_view_change_senders():
    membership, identities = make_members()

    view_changes = [
        make_view_change_message(identities[0], membership),
        make_view_change_message(identities[0], membership),
        make_view_change_message(identities[1], membership),
    ]

    message = make_new_view_message(
        identities,
        membership,
        view_changes=view_changes,
    )

    with pytest.raises(PBFTCertificateError):
        verify_new_view_message(message, membership)


def test_new_view_rejects_wrong_primary_signature():
    membership, identities = make_members()

    wrong_primary = next(
        identity for identity in identities
        if identity.replica_id != membership.primary_for_view(1).identity.replica_id
    )

    message = make_new_view_message(
        identities,
        membership,
        signer=wrong_primary,
    )

    with pytest.raises(PBFTCertificateError):
        verify_new_view_message(message, membership)


def test_new_view_rejects_invalid_embedded_view_change_signature():
    membership, identities = make_members()

    view_changes = [
        make_view_change_message(identity, membership)
        for identity in identities[:3]
    ]

    view_changes[0]["signature"] = "ZmFrZQ=="

    message = make_new_view_message(
        identities,
        membership,
        view_changes=view_changes,
    )

    with pytest.raises(PBFTCertificateError):
        verify_new_view_message(message, membership)


def test_new_view_preserves_highest_prepared_request():
    membership, identities = make_prepared_membership()

    certificate, _, _ = make_prepared_certificate(
        identities,
        membership,
    )

    new_primary_id = membership.primary_for_view(1).identity.replica_id
    new_primary = next(
        identity for identity in identities
        if identity.replica_id == new_primary_id
    )

    view_changes = [
        make_view_change_message(
            identity,
            membership,
            new_view=1,
            prepared_certificates=(
                [certificate.model_dump(mode="json")]
                if identity.replica_id == identities[0].replica_id
                else []
            ),
        )
        for identity in identities[:3]
    ]

    request = make_transaction_request()

    pre_prepare = sign_pbft_message(
        new_primary,
        "PRE-PREPARE",
        {
            "membership_epoch": membership.epoch,
            "view": 1,
            "sequence": 1,
            "request_digest": transaction_request_digest(request),
            "request": request.model_dump(mode="json"),
        },
    )

    message = make_new_view_message(
        identities,
        membership,
        view=1,
        view_changes=view_changes,
        pre_prepares=[pre_prepare],
    )

    assert verify_new_view_message(message, membership) is True


def test_new_view_rejects_changed_prepared_request():
    membership, identities = make_prepared_membership()

    certificate, _, _ = make_prepared_certificate(
        identities,
        membership,
    )

    new_primary_id = membership.primary_for_view(1).identity.replica_id
    new_primary = next(
        identity for identity in identities
        if identity.replica_id == new_primary_id
    )

    view_changes = [
        make_view_change_message(
            identity,
            membership,
            new_view=1,
            prepared_certificates=(
                [certificate.model_dump(mode="json")]
                if identity.replica_id == identities[0].replica_id
                else []
            ),
        )
        for identity in identities[:3]
    ]

    altered_request = make_transaction_request().model_copy(
        update={"tx_id": "altered-transaction"}
    )

    pre_prepare = sign_pbft_message(
        new_primary,
        "PRE-PREPARE",
        {
            "membership_epoch": membership.epoch,
            "view": 1,
            "sequence": 1,
            "request_digest": transaction_request_digest(altered_request),
            "request": altered_request.model_dump(mode="json"),
        },
    )

    message = make_new_view_message(
        identities,
        membership,
        view=1,
        view_changes=view_changes,
        pre_prepares=[pre_prepare],
    )

    with pytest.raises(PBFTCertificateError):
        verify_new_view_message(message, membership)


def test_new_view_rejects_quorum_without_new_primary_view_change():
    membership, identities = make_members()

    new_primary_id = membership.primary_for_view(1).identity.replica_id

    non_primary_identities = [
        identity for identity in identities
        if identity.replica_id != new_primary_id
    ]

    view_changes = [
        make_view_change_message(identity, membership)
        for identity in non_primary_identities[:3]
    ]

    message = make_new_view_message(
        identities,
        membership,
        view_changes=view_changes,
    )

    with pytest.raises(PBFTCertificateError):
        verify_new_view_message(message, membership)


def test_new_view_fills_sequence_gaps_with_deterministic_no_ops():
    membership, identities = make_prepared_membership()

    original_certificate, _, _ = make_prepared_certificate(
        identities,
        membership,
    )

    # Re-create the prepared request at sequence 3.
    original_payload = original_certificate.pre_prepare["payload"].copy()
    original_payload["sequence"] = 3

    request = make_transaction_request()
    digest = transaction_request_digest(request)
    original_payload["request_digest"] = digest
    original_payload["request"] = request.model_dump(mode="json")

    old_primary_id = membership.primary_for_view(0).identity.replica_id
    old_primary = next(
        identity for identity in identities
        if identity.replica_id == old_primary_id
    )

    old_pre_prepare = sign_pbft_message(
        old_primary,
        "PRE-PREPARE",
        original_payload,
    )

    prepares = [
        sign_pbft_message(
            identity,
            "PREPARE",
            {
                "membership_epoch": membership.epoch,
                "view": 0,
                "sequence": 3,
                "request_digest": digest,
            },
        )
        for identity in identities
        if identity.replica_id != old_primary_id
    ][:membership.prepare_message_count]

    certificate = PreparedCertificate(
        membership_epoch=membership.epoch,
        view=0,
        sequence=3,
        request_digest=digest,
        pre_prepare=old_pre_prepare,
        prepares=prepares,
    )

    new_primary_id = membership.primary_for_view(1).identity.replica_id
    new_primary = next(
        identity for identity in identities
        if identity.replica_id == new_primary_id
    )

    view_changes = [
        make_view_change_message(
            identity,
            membership,
            new_view=1,
            prepared_certificates=(
                [certificate.model_dump(mode="json")]
                if identity.replica_id == identities[0].replica_id
                else []
            ),
        )
        for identity in identities
        if identity.replica_id in {
            member.identity.replica_id
            for member in membership.replicas
        }
    ][:membership.commit_message_count]

    no_op_messages = [
        sign_pbft_message(
            new_primary,
            "PRE-PREPARE",
            {
                "membership_epoch": membership.epoch,
                "view": 1,
                "sequence": sequence,
                "request_digest": no_op_request_digest(
                    membership.epoch,
                    sequence,
                ),
                "no_op": True,
            },
        )
        for sequence in (1, 2)
    ]

    preserved_request = sign_pbft_message(
        new_primary,
        "PRE-PREPARE",
        {
            "membership_epoch": membership.epoch,
            "view": 1,
            "sequence": 3,
            "request_digest": digest,
            "request": request.model_dump(mode="json"),
        },
    )

    message = make_new_view_message(
        identities,
        membership,
        view=1,
        view_changes=view_changes,
        pre_prepares=no_op_messages + [preserved_request],
    )

    assert verify_new_view_message(message, membership) is True


def test_new_view_rejects_incorrect_no_op_digest():
    membership, identities = make_prepared_membership()

    original_certificate, _, _ = make_prepared_certificate(
        identities,
        membership,
    )

    request = make_transaction_request()
    digest = transaction_request_digest(request)

    old_primary_id = membership.primary_for_view(0).identity.replica_id
    old_primary = next(
        identity for identity in identities
        if identity.replica_id == old_primary_id
    )

    old_pre_prepare = sign_pbft_message(
        old_primary,
        "PRE-PREPARE",
        {
            "membership_epoch": membership.epoch,
            "view": 0,
            "sequence": 3,
            "request_digest": digest,
            "request": request.model_dump(mode="json"),
        },
    )

    prepares = [
        sign_pbft_message(
            identity,
            "PREPARE",
            {
                "membership_epoch": membership.epoch,
                "view": 0,
                "sequence": 3,
                "request_digest": digest,
            },
        )
        for identity in identities
        if identity.replica_id != old_primary_id
    ][:membership.prepare_message_count]

    certificate = PreparedCertificate(
        membership_epoch=membership.epoch,
        view=0,
        sequence=3,
        request_digest=digest,
        pre_prepare=old_pre_prepare,
        prepares=prepares,
    )

    new_primary_id = membership.primary_for_view(1).identity.replica_id
    new_primary = next(
        identity for identity in identities
        if identity.replica_id == new_primary_id
    )

    view_changes = [
        make_view_change_message(
            identity,
            membership,
            new_view=1,
            prepared_certificates=(
                [certificate.model_dump(mode="json")]
                if identity.replica_id == identities[0].replica_id
                else []
            ),
        )
        for identity in identities[:membership.commit_message_count]
    ]

    invalid_no_op = sign_pbft_message(
        new_primary,
        "PRE-PREPARE",
        {
            "membership_epoch": membership.epoch,
            "view": 1,
            "sequence": 1,
            "request_digest": "f" * 64,
            "no_op": True,
        },
    )

    valid_no_op = sign_pbft_message(
        new_primary,
        "PRE-PREPARE",
        {
            "membership_epoch": membership.epoch,
            "view": 1,
            "sequence": 2,
            "request_digest": no_op_request_digest(
                membership.epoch,
                2,
            ),
            "no_op": True,
        },
    )

    preserved_request = sign_pbft_message(
        new_primary,
        "PRE-PREPARE",
        {
            "membership_epoch": membership.epoch,
            "view": 1,
            "sequence": 3,
            "request_digest": digest,
            "request": request.model_dump(mode="json"),
        },
    )

    message = make_new_view_message(
        identities,
        membership,
        view=1,
        view_changes=view_changes,
        pre_prepares=[
            invalid_no_op,
            valid_no_op,
            preserved_request,
        ],
    )

    with pytest.raises(PBFTCertificateError):
        verify_new_view_message(message, membership)


def make_prepared_certificate_at_view(
    identities,
    membership,
    *,
    view,
    sequence,
    request,
):
    digest = transaction_request_digest(request)

    primary_id = membership.primary_for_view(view).identity.replica_id
    primary = next(
        identity for identity in identities
        if identity.replica_id == primary_id
    )

    pre_prepare = sign_pbft_message(
        primary,
        "PRE-PREPARE",
        {
            "membership_epoch": membership.epoch,
            "view": view,
            "sequence": sequence,
            "request_digest": digest,
            "request": request.model_dump(mode="json"),
        },
    )

    prepares = [
        sign_pbft_message(
            identity,
            "PREPARE",
            {
                "membership_epoch": membership.epoch,
                "view": view,
                "sequence": sequence,
                "request_digest": digest,
            },
        )
        for identity in identities
        if identity.replica_id != primary_id
    ][:membership.prepare_message_count]

    return PreparedCertificate(
        membership_epoch=membership.epoch,
        view=view,
        sequence=sequence,
        request_digest=digest,
        pre_prepare=pre_prepare,
        prepares=prepares,
    )



def test_new_view_selects_highest_prepared_view_for_sequence():
    membership, identities = make_prepared_membership()

    lower_request = make_transaction_request()
    higher_request = lower_request.model_copy(
        update={"tx_id": "higher-view-transaction"}
    )

    lower_certificate = make_prepared_certificate_at_view(
        identities,
        membership,
        view=0,
        sequence=1,
        request=lower_request,
    )

    higher_certificate = make_prepared_certificate_at_view(
        identities,
        membership,
        view=1,
        sequence=1,
        request=higher_request,
    )

    view_changes = [
        make_view_change_message(
            identity,
            membership,
            new_view=2,
            prepared_certificates=(
                [lower_certificate.model_dump(mode="json")]
                if identity.replica_id == identities[0].replica_id
                else (
                    [higher_certificate.model_dump(mode="json")]
                    if identity.replica_id == identities[1].replica_id
                    else []
                )
            ),
        )
        for identity in identities[:membership.commit_message_count]
    ]

    new_primary_id = membership.primary_for_view(2).identity.replica_id
    new_primary = next(
        identity for identity in identities
        if identity.replica_id == new_primary_id
    )

    selected_pre_prepare = sign_pbft_message(
        new_primary,
        "PRE-PREPARE",
        {
            "membership_epoch": membership.epoch,
            "view": 2,
            "sequence": 1,
            "request_digest": transaction_request_digest(higher_request),
            "request": higher_request.model_dump(mode="json"),
        },
    )

    message = make_new_view_message(
        identities,
        membership,
        view=2,
        view_changes=view_changes,
        pre_prepares=[selected_pre_prepare],
    )

    assert verify_new_view_message(message, membership) is True



def test_new_view_rejects_conflicting_prepared_certificates_at_same_view():
    membership, identities = make_prepared_membership()

    request_a = make_transaction_request()
    request_b = request_a.model_copy(
        update={"tx_id": "conflicting-transaction"}
    )

    certificate_a = make_prepared_certificate_at_view(
        identities,
        membership,
        view=1,
        sequence=1,
        request=request_a,
    )

    certificate_b = make_prepared_certificate_at_view(
        identities,
        membership,
        view=1,
        sequence=1,
        request=request_b,
    )

    view_changes = [
        make_view_change_message(
            identity,
            membership,
            new_view=2,
            prepared_certificates=(
                [certificate_a.model_dump(mode="json")]
                if identity.replica_id == identities[0].replica_id
                else (
                    [certificate_b.model_dump(mode="json")]
                    if identity.replica_id == identities[1].replica_id
                    else []
                )
            ),
        )
        for identity in identities[:membership.commit_message_count]
    ]

    new_primary_id = membership.primary_for_view(2).identity.replica_id
    new_primary = next(
        identity for identity in identities
        if identity.replica_id == new_primary_id
    )

    proposal = sign_pbft_message(
        new_primary,
        "PRE-PREPARE",
        {
            "membership_epoch": membership.epoch,
            "view": 2,
            "sequence": 1,
            "request_digest": transaction_request_digest(request_a),
            "request": request_a.model_dump(mode="json"),
        },
    )

    message = make_new_view_message(
        identities,
        membership,
        view=2,
        view_changes=view_changes,
        pre_prepares=[proposal],
    )

    with pytest.raises(
        PBFTCertificateError,
        match="conflicting prepared digests",
    ):
        verify_new_view_message(message, membership)


def test_new_view_rejects_conflicting_highest_checkpoint_digests():
    membership, identities = make_members()

    certificate_a = make_certificate(
        identities,
        sequence=10,
        digest="a" * 64,
    )

    certificate_b = make_certificate(
        identities,
        sequence=10,
        digest="b" * 64,
    )

    view_changes = []

    for index, identity in enumerate(
        identities[:membership.commit_message_count]
    ):
        checkpoint = (
            certificate_a
            if index < 2
            else certificate_b
        )

        payload = {
            "membership_epoch": membership.epoch,
            "new_view": 1,
            "stable_checkpoint": checkpoint.model_dump(mode="json"),
            "prepared_certificates": [],
        }

        view_changes.append(
            sign_pbft_message(
                identity,
                "VIEW-CHANGE",
                payload,
            )
        )

    message = make_new_view_message(
        identities,
        membership,
        view=1,
        view_changes=view_changes,
    )

    with pytest.raises(
        PBFTCertificateError,
        match="conflicting highest stable checkpoint digests",
    ):
        verify_new_view_message(message, membership)


def test_new_view_rejects_prepared_certificate_at_or_below_stable_checkpoint():
    membership, identities = make_prepared_membership()

    old_prepared = make_prepared_certificate_at_view(
        identities,
        membership,
        view=0,
        sequence=1,
        request=make_transaction_request(),
    )

    stable_checkpoint = CheckpointCertificate(
        membership_epoch=membership.epoch,
        sequence=10,
        state_digest="c" * 64,
        checkpoint_messages=[
            make_checkpoint_message(
                identity,
                sequence=10,
                digest="c" * 64,
            )
            for identity in identities[:membership.commit_message_count]
        ],
    )

    view_changes = [
        sign_pbft_message(
            identity,
            "VIEW-CHANGE",
            {
                "membership_epoch": membership.epoch,
                "new_view": 1,
                "stable_checkpoint": stable_checkpoint.model_dump(
                    mode="json"
                ),
                "prepared_certificates": (
                    [old_prepared.model_dump(mode="json")]
                    if identity.replica_id == identities[0].replica_id
                    else []
                ),
            },
        )
        for identity in identities[:membership.commit_message_count]
    ]

    message = make_new_view_message(
        identities,
        membership,
        view=1,
        view_changes=view_changes,
        pre_prepares=[],
    )

    with pytest.raises(
        PBFTCertificateError,
        match="invalid VIEW-CHANGE envelope",
    ):
        verify_new_view_message(message, membership)


from dpqc.pbft.certificates import verify_commit_certificate


def make_commit_messages(identities, membership, *, view=0, sequence=7,
                         digest="a" * 64):
    return [
        sign_pbft_message(
            identity,
            "COMMIT",
            {
                "membership_epoch": membership.epoch,
                "view": view,
                "sequence": sequence,
                "request_digest": digest,
            },
        )
        for identity in identities[:membership.commit_message_count]
    ]


def test_valid_commit_certificate():
    membership, identities = make_members()
    messages = make_commit_messages(identities, membership)

    assert verify_commit_certificate(
        messages,
        membership,
        membership_epoch=1,
        view=0,
        sequence=7,
        request_digest="a" * 64,
    ) is True


def test_commit_certificate_rejects_insufficient_signatures():
    membership, identities = make_members()
    messages = make_commit_messages(identities, membership)[:2]

    with pytest.raises(PBFTCertificateError, match="at least 3"):
        verify_commit_certificate(
            messages,
            membership,
            membership_epoch=1,
            view=0,
            sequence=7,
            request_digest="a" * 64,
        )


def test_commit_certificate_rejects_duplicate_senders():
    membership, identities = make_members()
    messages = make_commit_messages(identities, membership)
    messages[1] = messages[0]

    with pytest.raises(PBFTCertificateError, match="duplicate"):
        verify_commit_certificate(
            messages,
            membership,
            membership_epoch=1,
            view=0,
            sequence=7,
            request_digest="a" * 64,
        )


def test_commit_certificate_rejects_invalid_signature():
    membership, identities = make_members()
    messages = make_commit_messages(identities, membership)
    messages[0]["signature"] = "ZmFrZQ=="

    with pytest.raises(PBFTCertificateError, match="invalid COMMIT signature"):
        verify_commit_certificate(
            messages,
            membership,
            membership_epoch=1,
            view=0,
            sequence=7,
            request_digest="a" * 64,
        )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("membership_epoch", 2),
        ("view", 1),
        ("sequence", 8),
        ("request_digest", "b" * 64),
    ],
)
def test_commit_certificate_rejects_mismatched_slot(field, value):
    membership, identities = make_members()
    messages = make_commit_messages(identities, membership)
    messages[0]["payload"][field] = value

    with pytest.raises(PBFTCertificateError, match="does not match"):
        verify_commit_certificate(
            messages,
            membership,
            membership_epoch=1,
            view=0,
            sequence=7,
            request_digest="a" * 64,
        )


def test_commit_certificate_rejects_unregistered_sender():
    membership, identities = make_members()
    outsider = generate_replica_identity("outsider", "Ed25519")
    messages = make_commit_messages(identities, membership)
    messages[0] = sign_pbft_message(
        outsider,
        "COMMIT",
        {
            "membership_epoch": 1,
            "view": 0,
            "sequence": 7,
            "request_digest": "a" * 64,
        },
    )

    with pytest.raises(PBFTCertificateError, match="not in membership"):
        verify_commit_certificate(
            messages,
            membership,
            membership_epoch=1,
            view=0,
            sequence=7,
            request_digest="a" * 64,
        )
