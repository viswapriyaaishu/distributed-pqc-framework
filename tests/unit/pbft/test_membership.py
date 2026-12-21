from dataclasses import replace

import pytest

from dpqc.crypto import ALGORITHMS
from dpqc.pbft.authentication import generate_replica_identity
from dpqc.pbft.membership import (
    PBFTMembershipError,
    ReplicaMember,
    ReplicaMembership,
)

pytestmark = pytest.mark.unit


def make_members():
    members = []

    for index, algorithm in enumerate(ALGORITHMS[:4]):
        identity = generate_replica_identity(
            f"replica-{index}",
            algorithm,
        )

        members.append(
            ReplicaMember(
                identity=identity.public_identity,
                host="127.0.0.1",
                port=9001 + index,
            )
        )

    return members


def test_four_replica_membership():
    membership = ReplicaMembership(make_members(), epoch=1, max_byzantine=1)

    assert len(membership.replicas) == 4
    assert membership.max_byzantine == 1
    assert membership.epoch == 1


def test_pbft_thresholds_for_four_replicas():
    membership = ReplicaMembership(make_members(), max_byzantine=1)

    assert membership.prepare_message_count == 2
    assert membership.commit_message_count == 3
    assert membership.quorum_size == 2


def test_primary_selection_is_deterministic():
    membership = ReplicaMembership(make_members())

    assert membership.primary_for_view(0).replica_id == "replica-0"
    assert membership.primary_for_view(1).replica_id == "replica-1"
    assert membership.primary_for_view(4).replica_id == "replica-0"


def test_membership_round_trip():
    membership = ReplicaMembership(make_members(), epoch=3)

    restored = ReplicaMembership.from_dict(membership.to_dict())

    assert restored.epoch == membership.epoch
    assert restored.replica_ids == membership.replica_ids
    assert restored.genesis_digest == membership.genesis_digest

    for replica_id in membership.replica_ids:
        assert (
            restored.get(replica_id).identity.public_key
            == membership.get(replica_id).identity.public_key
        )


def test_insufficient_replicas_rejected():
    with pytest.raises(PBFTMembershipError):
        ReplicaMembership(make_members()[:3], max_byzantine=1)


def test_duplicate_replica_id_rejected():
    members = make_members()
    duplicate = ReplicaMember(
        identity=members[0].identity,
        host="127.0.0.1",
        port=9999,
    )

    with pytest.raises(PBFTMembershipError):
        ReplicaMembership([*members[:3], duplicate])


def test_invalid_view_rejected():
    membership = ReplicaMembership(make_members())

    with pytest.raises(PBFTMembershipError):
        membership.primary_for_view(-1)


def test_unknown_replica_rejected():
    membership = ReplicaMembership(make_members())

    with pytest.raises(PBFTMembershipError):
        membership.get("unknown")


def test_tampered_membership_algorithm_rejected():
    membership = ReplicaMembership(make_members())
    document = membership.to_dict()
    document["replicas"][0]["algorithm"] = "UNKNOWN"

    with pytest.raises(PBFTMembershipError):
        ReplicaMembership.from_dict(document)


def test_membership_does_not_export_secret_keys():
    membership = ReplicaMembership(make_members())
    document = membership.to_dict()

    for replica in document["replicas"]:
        assert "secret_key" not in replica
        assert "private_key" not in replica



def test_genesis_digest_is_order_independent():
    members = make_members()

    first = ReplicaMembership(members, epoch=1, max_byzantine=1)
    reversed_members = ReplicaMembership(
        list(reversed(members)),
        epoch=1,
        max_byzantine=1,
    )

    assert first.genesis_digest == reversed_members.genesis_digest


def test_genesis_digest_changes_with_epoch():
    members = make_members()

    epoch_one = ReplicaMembership(members, epoch=1, max_byzantine=1)
    epoch_two = ReplicaMembership(members, epoch=2, max_byzantine=1)

    assert epoch_one.genesis_digest != epoch_two.genesis_digest


def test_genesis_digest_changes_with_fault_threshold():
    members = make_members()

    f_zero = ReplicaMembership(members, epoch=1, max_byzantine=0)
    f_one = ReplicaMembership(members, epoch=1, max_byzantine=1)

    assert f_zero.genesis_digest != f_one.genesis_digest


def test_genesis_digest_excludes_transport_endpoints():
    members = make_members()

    original = ReplicaMembership(members, epoch=1, max_byzantine=1)
    changed_endpoints = [
        replace(members[0], host="localhost", port=19001),
        *members[1:],
    ]
    updated = ReplicaMembership(
        changed_endpoints,
        epoch=1,
        max_byzantine=1,
    )

    assert original.genesis_digest == updated.genesis_digest

def test_membership_configuration_is_immutable():
    membership = ReplicaMembership(
        make_members(),
        epoch=1,
        max_byzantine=1,
    )

    with pytest.raises(AttributeError):
        membership.epoch = 2

    with pytest.raises(AttributeError):
        membership.max_byzantine = 2

    with pytest.raises(AttributeError):
        membership.genesis_digest = "0" * 64

    with pytest.raises(AttributeError):
        membership._members = ()

    with pytest.raises(AttributeError):
        membership._epoch = 2

    with pytest.raises(AttributeError):
        del membership._epoch

    with pytest.raises(AttributeError):
        membership.unexpected_attribute = True


def test_membership_lookup_mapping_is_immutable():
    membership = ReplicaMembership(make_members())

    with pytest.raises(TypeError):
        membership._by_id["fake-replica"] = membership.replicas[0]

    assert len(membership.replica_ids) == 4
