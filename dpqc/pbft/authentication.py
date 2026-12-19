"""Cryptographic authentication for PBFT replica messages.

Each replica has an independent identity keypair. PBFT message signatures
are domain-separated from transaction signatures and use the existing
six-algorithm CryptoProvider registry.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from dpqc.crypto import ALGORITHMS, get_provider
from dpqc.distributed.serialization import b64d, b64e, canonical_json


PROTOCOL_NAME = "DPQC-PBFT"
PROTOCOL_VERSION = 1
SIGNING_DOMAIN = "DPQC-PBFT-REPLICA-MESSAGE-V1"


class PBFTAuthenticationError(ValueError):
    """Invalid PBFT identity or message-authentication input."""


@dataclass(frozen=True)
class ReplicaPublicIdentity:
    replica_id: str
    algorithm: str
    public_key: bytes


@dataclass(frozen=True)
class ReplicaIdentity:
    """Local replica identity. Never transmit or log secret_key."""

    replica_id: str
    algorithm: str
    public_key: bytes
    secret_key: bytes

    @property
    def public_identity(self) -> ReplicaPublicIdentity:
        return ReplicaPublicIdentity(
            replica_id=self.replica_id,
            algorithm=self.algorithm,
            public_key=self.public_key,
        )


def generate_replica_identity(
    replica_id: str,
    algorithm: str,
) -> ReplicaIdentity:
    """Generate a new, independent PBFT identity keypair."""
    if not isinstance(replica_id, str) or not replica_id.strip():
        raise PBFTAuthenticationError("replica_id must be a non-empty string")

    if algorithm not in ALGORITHMS:
        raise PBFTAuthenticationError(
            f"unsupported PBFT authentication algorithm: {algorithm!r}"
        )

    provider = get_provider(algorithm)
    public_key, secret_key = provider.generate_keypair()

    return ReplicaIdentity(
        replica_id=replica_id,
        algorithm=algorithm,
        public_key=public_key,
        secret_key=secret_key,
    )


def _unsigned_message(
    replica_id: str,
    algorithm: str,
    message_type: str,
    payload: Mapping[str, Any],
) -> dict[str, Any]:
    if not isinstance(replica_id, str) or not replica_id.strip():
        raise PBFTAuthenticationError("invalid replica ID")

    if algorithm not in ALGORITHMS:
        raise PBFTAuthenticationError("unsupported authentication algorithm")

    if not isinstance(message_type, str) or not message_type.strip():
        raise PBFTAuthenticationError("message_type must be non-empty")

    if not isinstance(payload, Mapping):
        raise PBFTAuthenticationError("payload must be a mapping")

    return {
        "protocol": PROTOCOL_NAME,
        "version": PROTOCOL_VERSION,
        "domain": SIGNING_DOMAIN,
        "type": message_type,
        "sender": replica_id,
        "algorithm": algorithm,
        "payload": dict(payload),
    }


def sign_pbft_message(
    identity: ReplicaIdentity,
    message_type: str,
    payload: Mapping[str, Any],
) -> dict[str, Any]:
    """Create a signed, JSON-compatible PBFT message."""
    if not isinstance(identity, ReplicaIdentity):
        raise PBFTAuthenticationError("a local ReplicaIdentity is required")

    unsigned = _unsigned_message(
        identity.replica_id,
        identity.algorithm,
        message_type,
        payload,
    )

    try:
        signature = get_provider(identity.algorithm).sign(
            canonical_json(unsigned),
            identity.secret_key,
        )
    except Exception as exc:
        raise PBFTAuthenticationError(
            f"could not sign PBFT message: {exc}"
        ) from exc

    return {
        **unsigned,
        "signature": b64e(signature),
    }


def verify_pbft_message(
    message: Mapping[str, Any],
    expected_identity: ReplicaPublicIdentity,
) -> bool:
    """Verify message structure, claimed sender, algorithm and signature."""
    if not isinstance(message, Mapping):
        return False

    if not isinstance(expected_identity, ReplicaPublicIdentity):
        return False

    required_fields = {
        "protocol",
        "version",
        "domain",
        "type",
        "sender",
        "algorithm",
        "payload",
        "signature",
    }

    if set(message.keys()) != required_fields:
        return False

    if message.get("protocol") != PROTOCOL_NAME:
        return False

    if message.get("version") != PROTOCOL_VERSION:
        return False

    if message.get("domain") != SIGNING_DOMAIN:
        return False

    if message.get("sender") != expected_identity.replica_id:
        return False

    if message.get("algorithm") != expected_identity.algorithm:
        return False

    if expected_identity.algorithm not in ALGORITHMS:
        return False

    if not isinstance(message.get("type"), str):
        return False

    if not isinstance(message.get("payload"), dict):
        return False

    try:
        signature = b64d(message["signature"])

        unsigned = {
            key: message[key]
            for key in (
                "protocol",
                "version",
                "domain",
                "type",
                "sender",
                "algorithm",
                "payload",
            )
        }

        return get_provider(expected_identity.algorithm).verify(
            canonical_json(unsigned),
            signature,
            expected_identity.public_key,
        )
    except Exception:
        return False
