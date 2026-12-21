"""Static, authenticated PBFT replica membership.

Membership is provisioned out of band. Public keys are trusted only when
they appear in the configured membership for the active epoch.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Mapping

from dpqc.crypto import ALGORITHMS, get_provider
from dpqc.distributed.serialization import b64d, b64e, canonical_json

from .authentication import (
    PROTOCOL_NAME,
    PROTOCOL_VERSION,
    ReplicaPublicIdentity,
)


class PBFTMembershipError(ValueError):
    """Invalid or inconsistent PBFT membership configuration."""


@dataclass(frozen=True)
class ReplicaMember:
    identity: ReplicaPublicIdentity
    host: str
    port: int

    @property
    def replica_id(self) -> str:
        return self.identity.replica_id

    @property
    def algorithm(self) -> str:
        return self.identity.algorithm


class ReplicaMembership:
    """Immutable membership snapshot for one PBFT configuration epoch."""

    __slots__ = (
        "_epoch",
        "_max_byzantine",
        "_members",
        "_by_id",
        "_genesis_digest",
        "_sealed",
    )

    def __setattr__(self, name: str, value: Any) -> None:
        if getattr(self, "_sealed", False):
            raise AttributeError("ReplicaMembership is immutable")
        object.__setattr__(self, name, value)

    def __delattr__(self, name: str) -> None:
        if getattr(self, "_sealed", False):
            raise AttributeError("ReplicaMembership is immutable")
        object.__delattr__(self, name)

    @property
    def epoch(self) -> int:
        return self._epoch

    @property
    def max_byzantine(self) -> int:
        return self._max_byzantine

    def __init__(
        self,
        replicas: list[ReplicaMember] | tuple[ReplicaMember, ...],
        *,
        epoch: int = 1,
        max_byzantine: int = 1,
    ) -> None:
        if isinstance(epoch, bool) or not isinstance(epoch, int) or epoch < 1:
            raise PBFTMembershipError("membership epoch must be a positive integer")

        if (
            isinstance(max_byzantine, bool)
            or not isinstance(max_byzantine, int)
            or max_byzantine < 0
        ):
            raise PBFTMembershipError("max_byzantine must be a non-negative integer")

        members = tuple(replicas)

        if len(members) < (3 * max_byzantine + 1):
            raise PBFTMembershipError(
                "PBFT membership requires at least 3f+1 replicas"
            )

        if not members:
            raise PBFTMembershipError("membership cannot be empty")

        ids: set[str] = set()
        public_keys: set[tuple[str, bytes]] = set()

        for member in members:
            if not isinstance(member, ReplicaMember):
                raise PBFTMembershipError("every member must be a ReplicaMember")

            identity = member.identity

            if not isinstance(identity.replica_id, str) or not identity.replica_id.strip():
                raise PBFTMembershipError("replica ID must be non-empty")

            if identity.replica_id in ids:
                raise PBFTMembershipError(
                    f"duplicate replica ID: {identity.replica_id}"
                )

            ids.add(identity.replica_id)

            if identity.algorithm not in ALGORITHMS:
                raise PBFTMembershipError(
                    f"unsupported algorithm for {identity.replica_id}"
                )

            if not isinstance(identity.public_key, bytes):
                raise PBFTMembershipError("replica public key must be bytes")

            provider = get_provider(identity.algorithm)

            if len(identity.public_key) != provider.get_public_key_size():
                raise PBFTMembershipError(
                    f"invalid public key size for {identity.replica_id}"
                )

            key_fingerprint = (identity.algorithm, identity.public_key)

            if key_fingerprint in public_keys:
                raise PBFTMembershipError("replicas must have distinct public keys")

            public_keys.add(key_fingerprint)

            if not isinstance(member.host, str) or not member.host.strip():
                raise PBFTMembershipError(
                    f"invalid host for {identity.replica_id}"
                )

            if (
                isinstance(member.port, bool)
                or not isinstance(member.port, int)
                or not 1 <= member.port <= 65535
            ):
                raise PBFTMembershipError(
                    f"invalid port for {identity.replica_id}"
                )

        self._epoch = epoch
        self._max_byzantine = max_byzantine

        # Stable ordering is essential for deterministic primary selection.
        self._members = tuple(sorted(members, key=lambda item: item.replica_id))
        self._by_id = MappingProxyType(
            {member.replica_id: member for member in self._members}
        )

        # The genesis digest binds this epoch to its cryptographic replica
        # identities. Network endpoints are intentionally excluded.
        genesis_document = {
            "protocol": PROTOCOL_NAME,
            "protocol_version": PROTOCOL_VERSION,
            "membership_epoch": self.epoch,
            "max_byzantine": self.max_byzantine,
            "replicas": [
                {
                    "replica_id": member.replica_id,
                    "algorithm": member.algorithm,
                    "public_key": b64e(member.identity.public_key),
                }
                for member in self._members
            ],
        }
        self._genesis_digest = hashlib.sha256(
            canonical_json(genesis_document)
        ).hexdigest()

        # Seal only after every validated field has been initialized.
        self._sealed = True

    @property
    def genesis_digest(self) -> str:
        return self._genesis_digest

    @property
    def replicas(self) -> tuple[ReplicaMember, ...]:
        return self._members

    @property
    def replica_ids(self) -> tuple[str, ...]:
        return tuple(member.replica_id for member in self._members)

    @property
    def quorum_size(self) -> int:
        """Number of matching client replies required: f+1."""
        return self.max_byzantine + 1

    @property
    def prepare_message_count(self) -> int:
        """Number of matching backup PREPARE messages: 2f."""
        return 2 * self.max_byzantine

    @property
    def commit_message_count(self) -> int:
        """Number of matching COMMIT messages, including the local replica."""
        return 2 * self.max_byzantine + 1

    def get(self, replica_id: str) -> ReplicaMember:
        try:
            return self._by_id[replica_id]
        except KeyError as exc:
            raise PBFTMembershipError(
                f"unknown replica ID: {replica_id}"
            ) from exc

    def primary_for_view(self, view: int) -> ReplicaMember:
        if isinstance(view, bool) or not isinstance(view, int) or view < 0:
            raise PBFTMembershipError("view must be a non-negative integer")

        return self._members[view % len(self._members)]

    def to_dict(self) -> dict[str, Any]:
        """Export public membership only. Never exports private keys."""
        return {
            "protocol": "DPQC-PBFT",
            "membership_epoch": self.epoch,
            "max_byzantine": self.max_byzantine,
            "replicas": [
                {
                    "replica_id": member.replica_id,
                    "algorithm": member.algorithm,
                    "public_key": b64e(member.identity.public_key),
                    "host": member.host,
                    "port": member.port,
                }
                for member in self._members
            ],
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "ReplicaMembership":
        if not isinstance(data, Mapping):
            raise PBFTMembershipError("membership document must be an object")

        if set(data) != {
            "protocol",
            "membership_epoch",
            "max_byzantine",
            "replicas",
        }:
            raise PBFTMembershipError("unexpected membership document fields")

        if data["protocol"] != "DPQC-PBFT":
            raise PBFTMembershipError("unsupported membership protocol")

        raw_replicas = data["replicas"]

        if not isinstance(raw_replicas, list):
            raise PBFTMembershipError("replicas must be a list")

        members: list[ReplicaMember] = []

        for item in raw_replicas:
            if not isinstance(item, Mapping):
                raise PBFTMembershipError("replica entry must be an object")

            if set(item) != {
                "replica_id",
                "algorithm",
                "public_key",
                "host",
                "port",
            }:
                raise PBFTMembershipError("unexpected replica entry fields")

            algorithm = item["algorithm"]

            if algorithm not in ALGORITHMS:
                raise PBFTMembershipError("unsupported replica algorithm")

            try:
                public_key = b64d(item["public_key"])
            except Exception as exc:
                raise PBFTMembershipError("invalid replica public key encoding") from exc

            identity = ReplicaPublicIdentity(
                replica_id=item["replica_id"],
                algorithm=algorithm,
                public_key=public_key,
            )

            members.append(
                ReplicaMember(
                    identity=identity,
                    host=item["host"],
                    port=item["port"],
                )
            )

        return cls(
            members,
            epoch=data["membership_epoch"],
            max_byzantine=data["max_byzantine"],
        )
