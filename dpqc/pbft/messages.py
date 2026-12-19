
"""Strict wire schemas for the PBFT normal-case and view-change protocols."""
from __future__ import annotations

import hashlib
from enum import Enum
from typing import Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)
from typing_extensions import Annotated

from dpqc.crypto import ALGORITHMS
from dpqc.distributed.serialization import b64d, canonical_json


PROTOCOL_NAME = "DPQC-PBFT"
PROTOCOL_VERSION = 1
SIGNING_DOMAIN = "DPQC-PBFT-REPLICA-MESSAGE-V1"


Digest = Annotated[
    str,
    StringConstraints(pattern=r"^[0-9a-f]{64}$", min_length=64, max_length=64),
]

Identifier = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=128),
]

Base64Value = Annotated[
    str,
    StringConstraints(min_length=4, max_length=16_000_000),
]


class PBFTMessageType(str, Enum):
    PRE_PREPARE = "PRE-PREPARE"
    PREPARE = "PREPARE"
    COMMIT = "COMMIT"
    REPLY = "REPLY"
    CHECKPOINT = "CHECKPOINT"
    VIEW_CHANGE = "VIEW-CHANGE"
    NEW_VIEW = "NEW-VIEW"


class PBFTResult(str, Enum):
    ACCEPTED = "ACCEPTED"
    REJECTED = "REJECTED"


class StrictModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        strict=True,
    )


class TransactionRequest(StrictModel):
    """Client request that replicas independently verify after ordering."""

    request_id: Identifier
    client_id: Identifier
    client_timestamp: int = Field(ge=1)

    tx_id: Identifier
    algorithm: str
    public_key_b64: Base64Value
    message_b64: Annotated[str, StringConstraints(max_length=16_000_000)]
    signature_b64: Base64Value

    @field_validator("algorithm")
    @classmethod
    def validate_algorithm(cls, value: str) -> str:
        if value not in ALGORITHMS:
            raise ValueError("unsupported transaction signature algorithm")
        return value

    @field_validator("public_key_b64", "signature_b64")
    @classmethod
    def validate_nonempty_base64(cls, value: str) -> str:
        try:
            decoded = b64d(value)
        except Exception as exc:
            raise ValueError("invalid Base64 field") from exc

        if not decoded:
            raise ValueError("field must not decode to empty bytes")

        return value

    @field_validator("message_b64")
    @classmethod
    def validate_message_base64(cls, value: str) -> str:
        try:
            b64d(value)
        except Exception as exc:
            raise ValueError("invalid message Base64") from exc
        return value


def transaction_request_digest(request: TransactionRequest) -> str:
    """SHA-256 digest of the canonical complete client request."""
    encoded = canonical_json(request.model_dump(mode="json"))
    return hashlib.sha256(encoded).hexdigest()


def no_op_request_digest(
    membership_epoch: int,
    sequence: int,
) -> str:
    """Stable, domain-separated digest for a logical PBFT no-op slot.

    The digest is independent of the view so a no-op can be
    safely preserved across view changes.
    """
    encoded = canonical_json(
        {
            "protocol": PROTOCOL_NAME,
            "kind": "NO-OP",
            "membership_epoch": membership_epoch,
            "sequence": sequence,
        }
    )
    return hashlib.sha256(encoded).hexdigest()

class PrePreparePayload(StrictModel):
    membership_epoch: int = Field(ge=1)
    view: int = Field(ge=0)
    sequence: int = Field(ge=1)
    request_digest: Digest

    request: TransactionRequest | None = None
    no_op: Literal[True] | None = None

    @model_validator(mode="after")
    def validate_request_or_no_op(self) -> "PrePreparePayload":
        if self.request is not None:
            if self.no_op is not None:
                raise ValueError(
                    "PRE-PREPARE cannot contain both a request and a no-op"
                )
            actual = transaction_request_digest(self.request)

        elif self.no_op is True:
            actual = no_op_request_digest(
                self.membership_epoch,
                self.sequence,
            )

        else:
            raise ValueError(
                "PRE-PREPARE must contain either a request or no_op=True"
            )

        if actual != self.request_digest:
            raise ValueError(
                "request digest does not match the request or no-op slot"
            )

        return self

class PreparePayload(StrictModel):
    membership_epoch: int = Field(ge=1)
    view: int = Field(ge=0)
    sequence: int = Field(ge=1)
    request_digest: Digest


class CommitPayload(StrictModel):
    membership_epoch: int = Field(ge=1)
    view: int = Field(ge=0)
    sequence: int = Field(ge=1)
    request_digest: Digest


class ReplyPayload(StrictModel):
    membership_epoch: int = Field(ge=1)
    view: int = Field(ge=0)
    sequence: int = Field(ge=1)
    request_digest: Digest
    request_id: Identifier
    result: Literal["ACCEPTED", "REJECTED"]


class CheckpointPayload(StrictModel):
    membership_epoch: int = Field(ge=1)
    sequence: int = Field(ge=1)
    state_digest: Digest


class PreparedCertificate(StrictModel):
    """Evidence that a request was prepared in an earlier view."""

    membership_epoch: int = Field(ge=1)
    view: int = Field(ge=0)
    sequence: int = Field(ge=1)
    request_digest: Digest

    # The full signed PRE-PREPARE and PREPARE envelopes.
    # Their signatures and certificate quorum are checked by the
    # repository and consensus protocol layers.
    pre_prepare: dict[str, Any]
    prepares: list[dict[str, Any]] = Field(default_factory=list)


class CheckpointCertificate(StrictModel):
    """Evidence accompanying a stable checkpoint."""

    membership_epoch: int = Field(ge=1)
    sequence: int = Field(ge=0)
    state_digest: Digest

    # A genesis checkpoint has no signed CHECKPOINT messages.
    # Non-genesis checkpoint evidence must include signed messages.
    checkpoint_messages: list[dict[str, Any]] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_checkpoint_evidence(self) -> "CheckpointCertificate":
        if self.sequence == 0 and self.checkpoint_messages:
            raise ValueError(
                "genesis checkpoint must not contain checkpoint messages"
            )

        if self.sequence > 0 and not self.checkpoint_messages:
            raise ValueError(
                "non-genesis checkpoint requires checkpoint messages"
            )

        return self


class ViewChangePayload(StrictModel):
    """A replica's authenticated request to enter a later view."""

    membership_epoch: int = Field(ge=1)
    new_view: int = Field(ge=1)
    stable_checkpoint: CheckpointCertificate
    prepared_certificates: list[PreparedCertificate] = Field(
        default_factory=list
    )

    @model_validator(mode="after")
    def validate_prepared_certificates(self) -> "ViewChangePayload":
        checkpoint_sequence = self.stable_checkpoint.sequence

        seen_sequences: set[int] = set()

        for certificate in self.prepared_certificates:
            if certificate.membership_epoch != self.membership_epoch:
                raise ValueError(
                    "prepared certificate membership epoch mismatch"
                )

            if certificate.view >= self.new_view:
                raise ValueError(
                    "prepared certificate view must precede the new view"
                )

            if certificate.sequence <= checkpoint_sequence:
                raise ValueError(
                    "prepared certificate must be above the stable checkpoint"
                )

            if certificate.sequence in seen_sequences:
                raise ValueError(
                    "duplicate prepared certificate sequence"
                )

            seen_sequences.add(certificate.sequence)

        if self.stable_checkpoint.membership_epoch != self.membership_epoch:
            raise ValueError("checkpoint membership epoch mismatch")

        return self


class NewViewPayload(StrictModel):
    """A new primary's proposed safe request sequence."""

    membership_epoch: int = Field(ge=1)
    view: int = Field(ge=1)

    # Collected, signed VIEW-CHANGE envelopes.
    view_changes: list[dict[str, Any]] = Field(min_length=1)

    # Signed PRE-PREPARE envelopes selected for the new view.
    pre_prepares: list[dict[str, Any]] = Field(default_factory=list)


class SignedPBFTMessage(StrictModel):
    """The exact authenticated envelope produced by sign_pbft_message."""

    protocol: Literal["DPQC-PBFT"]
    version: Literal[1]
    domain: Literal["DPQC-PBFT-REPLICA-MESSAGE-V1"]
    type: Literal[
        "PRE-PREPARE",
        "PREPARE",
        "COMMIT",
        "REPLY",
        "CHECKPOINT",
        "VIEW-CHANGE",
        "NEW-VIEW",
    ]
    sender: Identifier
    algorithm: str
    payload: dict[str, Any]
    signature: Base64Value

    @field_validator("algorithm")
    @classmethod
    def validate_algorithm(cls, value: str) -> str:
        if value not in ALGORITHMS:
            raise ValueError("unsupported PBFT authentication algorithm")
        return value

    @field_validator("signature")
    @classmethod
    def validate_signature_encoding(cls, value: str) -> str:
        try:
            decoded = b64d(value)
        except Exception as exc:
            raise ValueError("invalid signature Base64") from exc

        if not decoded:
            raise ValueError("signature must not be empty")

        return value


_PAYLOAD_MODELS = {
    PBFTMessageType.PRE_PREPARE: PrePreparePayload,
    PBFTMessageType.PREPARE: PreparePayload,
    PBFTMessageType.COMMIT: CommitPayload,
    PBFTMessageType.REPLY: ReplyPayload,
    PBFTMessageType.CHECKPOINT: CheckpointPayload,
    PBFTMessageType.VIEW_CHANGE: ViewChangePayload,
    PBFTMessageType.NEW_VIEW: NewViewPayload,
}


def validate_pbft_message(message: dict[str, Any]) -> SignedPBFTMessage:
    """Validate the envelope and its message-type-specific payload."""
    envelope = SignedPBFTMessage.model_validate(message)
    payload_model = _PAYLOAD_MODELS[PBFTMessageType(envelope.type)]
    payload_model.model_validate(envelope.payload)
    return envelope


def payload_for_message(
    message_type: PBFTMessageType,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """Validate a payload before it is signed or transmitted."""
    model = _PAYLOAD_MODELS[message_type]
    validated = model.model_validate(payload)
    return validated.model_dump(mode="json")
