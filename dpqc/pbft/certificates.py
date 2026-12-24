"""Semantic verification of PBFT quorum certificates."""
from __future__ import annotations

from typing import Any, Mapping

from pydantic import ValidationError

from .authentication import verify_pbft_message
from .membership import PBFTMembershipError, ReplicaMembership
from .messages import (
    CheckpointCertificate,
    CommitPayload,
    NewViewPayload,
    PBFTMessageType,
    PrePreparePayload,
    PreparedCertificate,
    ViewChangePayload,
    no_op_request_digest,
    validate_pbft_message,
)


class PBFTCertificateError(ValueError):
    """Invalid or insufficient PBFT certificate evidence."""


def verify_checkpoint_certificate(
    certificate: CheckpointCertificate | Mapping[str, Any],
    membership: ReplicaMembership,
) -> bool:
    """Verify a stable checkpoint against the configured membership.

    Genesis checkpoints are trusted only when their digest equals the
    deterministic membership genesis digest.

    Non-genesis checkpoints require 2f+1 distinct registered replicas
    to sign identical CHECKPOINT payloads. Every signature is verified.
    """
    if not isinstance(membership, ReplicaMembership):
        raise PBFTCertificateError("a valid PBFT membership is required")

    try:
        cert = CheckpointCertificate.model_validate(certificate)
    except (ValidationError, TypeError, ValueError) as exc:
        raise PBFTCertificateError("invalid checkpoint certificate structure") from exc

    if cert.membership_epoch != membership.epoch:
        raise PBFTCertificateError("checkpoint membership epoch mismatch")

    if cert.sequence == 0:
        if cert.checkpoint_messages:
            raise PBFTCertificateError(
                "genesis checkpoint must not contain checkpoint messages"
            )

        if cert.state_digest != membership.genesis_digest:
            raise PBFTCertificateError("genesis checkpoint digest mismatch")

        return True

    required = membership.commit_message_count

    if len(cert.checkpoint_messages) < required:
        raise PBFTCertificateError(
            f"checkpoint requires at least {required} distinct signatures"
        )

    seen_senders: set[str] = set()

    for raw_message in cert.checkpoint_messages:
        try:
            message = validate_pbft_message(raw_message)
        except (ValidationError, TypeError, ValueError) as exc:
            raise PBFTCertificateError(
                "checkpoint contains a structurally invalid message"
            ) from exc

        if message.type != PBFTMessageType.CHECKPOINT.value:
            raise PBFTCertificateError(
                "checkpoint certificate contains a non-CHECKPOINT message"
            )

        if message.sender in seen_senders:
            raise PBFTCertificateError(
                "checkpoint certificate contains duplicate replica senders"
            )

        seen_senders.add(message.sender)

        try:
            member = membership.get(message.sender)
        except PBFTMembershipError as exc:
            raise PBFTCertificateError(
                "checkpoint message sender is not in membership"
            ) from exc

        if not verify_pbft_message(raw_message, member.identity):
            raise PBFTCertificateError(
                f"invalid checkpoint signature from {message.sender}"
            )

        payload = message.payload

        if payload["membership_epoch"] != cert.membership_epoch:
            raise PBFTCertificateError("checkpoint message epoch mismatch")

        if payload["sequence"] != cert.sequence:
            raise PBFTCertificateError("checkpoint message sequence mismatch")

        if payload["state_digest"] != cert.state_digest:
            raise PBFTCertificateError("checkpoint message digest mismatch")

    return True


def verify_prepared_certificate(
    certificate: PreparedCertificate | Mapping[str, Any],
    membership: ReplicaMembership,
) -> bool:
    """Verify the signed PRE-PREPARE and backup PREPARE quorum.

    The PRE-PREPARE must be signed by the deterministic primary for
    the certificate's view. At least 2f distinct backup replicas must
    sign matching PREPARE messages. The primary is not a backup voter.
    """
    if not isinstance(membership, ReplicaMembership):
        raise PBFTCertificateError("a valid PBFT membership is required")

    try:
        cert = PreparedCertificate.model_validate(certificate)
    except (ValidationError, TypeError, ValueError) as exc:
        raise PBFTCertificateError(
            "invalid prepared certificate structure"
        ) from exc

    if cert.membership_epoch != membership.epoch:
        raise PBFTCertificateError("prepared certificate epoch mismatch")

    try:
        pre_prepare = validate_pbft_message(cert.pre_prepare)
    except (ValidationError, TypeError, ValueError) as exc:
        raise PBFTCertificateError(
            "invalid PRE-PREPARE message structure"
        ) from exc

    if pre_prepare.type != PBFTMessageType.PRE_PREPARE.value:
        raise PBFTCertificateError("prepared certificate requires a PRE-PREPARE")

    primary = membership.primary_for_view(cert.view)
    primary_id = primary.identity.replica_id

    if pre_prepare.sender != primary_id:
        raise PBFTCertificateError(
            "PRE-PREPARE was not signed by the deterministic primary"
        )

    if not verify_pbft_message(cert.pre_prepare, primary.identity):
        raise PBFTCertificateError("invalid PRE-PREPARE signature")

    pp_payload = pre_prepare.payload

    expected_fields = {
        "membership_epoch": cert.membership_epoch,
        "view": cert.view,
        "sequence": cert.sequence,
        "request_digest": cert.request_digest,
    }

    for field, expected in expected_fields.items():
        if pp_payload[field] != expected:
            raise PBFTCertificateError(
                f"PRE-PREPARE {field} does not match prepared certificate"
            )

    required = membership.prepare_message_count

    if len(cert.prepares) < required:
        raise PBFTCertificateError(
            f"prepared certificate requires at least {required} backup PREPARE messages"
        )

    seen_senders: set[str] = set()

    for raw_message in cert.prepares:
        try:
            prepare = validate_pbft_message(raw_message)
        except (ValidationError, TypeError, ValueError) as exc:
            raise PBFTCertificateError(
                "invalid PREPARE message structure"
            ) from exc

        if prepare.type != PBFTMessageType.PREPARE.value:
            raise PBFTCertificateError(
                "prepared certificate contains a non-PREPARE message"
            )

        if prepare.sender == primary_id:
            raise PBFTCertificateError(
                "primary cannot count as a backup PREPARE sender"
            )

        if prepare.sender in seen_senders:
            raise PBFTCertificateError(
                "prepared certificate contains duplicate PREPARE senders"
            )

        seen_senders.add(prepare.sender)

        try:
            member = membership.get(prepare.sender)
        except PBFTMembershipError as exc:
            raise PBFTCertificateError(
                "PREPARE sender is not in membership"
            ) from exc

        if not verify_pbft_message(raw_message, member.identity):
            raise PBFTCertificateError(
                f"invalid PREPARE signature from {prepare.sender}"
            )

        payload = prepare.payload

        for field, expected in expected_fields.items():
            if payload[field] != expected:
                raise PBFTCertificateError(
                    f"PREPARE {field} does not match prepared certificate"
                )

    return True



def verify_view_change_message(
    message: Mapping[str, Any],
    membership: ReplicaMembership,
    *,
    expected_new_view: int | None = None,
) -> bool:
    """Verify a complete signed VIEW-CHANGE and all its embedded evidence.

    This validates one replica's VIEW-CHANGE message. It does not establish
    the 2f+1 VIEW-CHANGE quorum required to accept a NEW-VIEW.
    """
    if not isinstance(membership, ReplicaMembership):
        raise PBFTCertificateError("a valid PBFT membership is required")

    try:
        envelope = validate_pbft_message(dict(message))
    except (ValidationError, TypeError, ValueError) as exc:
        raise PBFTCertificateError(
            "invalid VIEW-CHANGE message structure"
        ) from exc

    if envelope.type != PBFTMessageType.VIEW_CHANGE.value:
        raise PBFTCertificateError("message is not a VIEW-CHANGE")

    try:
        member = membership.get(envelope.sender)
    except PBFTMembershipError as exc:
        raise PBFTCertificateError(
            "VIEW-CHANGE sender is not in membership"
        ) from exc

    if not verify_pbft_message(dict(message), member.identity):
        raise PBFTCertificateError("invalid VIEW-CHANGE signature")

    try:
        from .messages import ViewChangePayload

        payload = ViewChangePayload.model_validate(envelope.payload)
    except (ValidationError, TypeError, ValueError) as exc:
        raise PBFTCertificateError(
            "invalid VIEW-CHANGE payload"
        ) from exc

    if payload.membership_epoch != membership.epoch:
        raise PBFTCertificateError("VIEW-CHANGE membership epoch mismatch")

    if expected_new_view is not None:
        if (
            isinstance(expected_new_view, bool)
            or not isinstance(expected_new_view, int)
            or expected_new_view < 1
        ):
            raise PBFTCertificateError("expected target view must be positive")

        if payload.new_view != expected_new_view:
            raise PBFTCertificateError("VIEW-CHANGE target view mismatch")

    try:
        verify_checkpoint_certificate(
            payload.stable_checkpoint,
            membership,
        )
    except PBFTCertificateError as exc:
        raise PBFTCertificateError(
            "VIEW-CHANGE contains an invalid stable checkpoint"
        ) from exc

    for certificate in payload.prepared_certificates:
        try:
            verify_prepared_certificate(certificate, membership)
        except PBFTCertificateError as exc:
            raise PBFTCertificateError(
                "VIEW-CHANGE contains an invalid prepared certificate"
            ) from exc

    return True


def verify_new_view_message(
    message: Mapping[str, Any],
    membership: ReplicaMembership,
) -> bool:
    """Verify a NEW-VIEW and independently reconstruct its safe proposals."""
    if not isinstance(membership, ReplicaMembership):
        raise PBFTCertificateError("a valid PBFT membership is required")

    try:
        raw = dict(message)
        envelope = validate_pbft_message(raw)
    except (ValidationError, TypeError, ValueError) as exc:
        raise PBFTCertificateError(
            "invalid NEW-VIEW message structure"
        ) from exc

    if envelope.type != PBFTMessageType.NEW_VIEW.value:
        raise PBFTCertificateError("message is not a NEW-VIEW")

    try:
        payload = NewViewPayload.model_validate(envelope.payload)
    except (ValidationError, TypeError, ValueError) as exc:
        raise PBFTCertificateError("invalid NEW-VIEW payload") from exc

    if payload.membership_epoch != membership.epoch:
        raise PBFTCertificateError("NEW-VIEW membership epoch mismatch")

    primary = membership.primary_for_view(payload.view)

    if envelope.sender != primary.identity.replica_id:
        raise PBFTCertificateError(
            "NEW-VIEW was not signed by the deterministic primary"
        )

    if not verify_pbft_message(raw, primary.identity):
        raise PBFTCertificateError("invalid NEW-VIEW primary signature")

    required = membership.commit_message_count

    if len(payload.view_changes) != required:
        raise PBFTCertificateError(
            f"NEW-VIEW requires exactly {required} VIEW-CHANGE messages"
        )

    seen_senders: set[str] = set()
    verified_view_changes = []

    for raw_vc in payload.view_changes:
        try:
            vc_envelope = validate_pbft_message(raw_vc)
        except (ValidationError, TypeError, ValueError) as exc:
            raise PBFTCertificateError(
                "invalid VIEW-CHANGE envelope"
            ) from exc

        if vc_envelope.sender in seen_senders:
            raise PBFTCertificateError(
                "duplicate VIEW-CHANGE sender"
            )

        seen_senders.add(vc_envelope.sender)

        verify_view_change_message(
            raw_vc,
            membership,
            expected_new_view=payload.view,
        )

        verified_view_changes.append(
            ViewChangePayload.model_validate(vc_envelope.payload)
        )

    if primary.identity.replica_id not in seen_senders:
        raise PBFTCertificateError(
            "NEW-VIEW quorum does not contain the new primary's VIEW-CHANGE"
        )

    # Select the highest stable checkpoint in the VIEW-CHANGE quorum.
    checkpoint_sequence = max(
        vc.stable_checkpoint.sequence
        for vc in verified_view_changes
    )

    checkpoint_digests = {
        vc.stable_checkpoint.state_digest
        for vc in verified_view_changes
        if vc.stable_checkpoint.sequence == checkpoint_sequence
    }

    if len(checkpoint_digests) != 1:
        raise PBFTCertificateError(
            "conflicting highest stable checkpoint digests"
        )

    # Gather prepared certificates above the selected checkpoint.
    candidates: dict[int, list[PreparedCertificate]] = {}

    for vc in verified_view_changes:
        for cert in vc.prepared_certificates:
            if cert.sequence > checkpoint_sequence:
                candidates.setdefault(cert.sequence, []).append(cert)

    selected: dict[int, PreparedCertificate] = {}

    for sequence, certificates in candidates.items():
        highest_view = max(cert.view for cert in certificates)

        highest = [
            cert for cert in certificates
            if cert.view == highest_view
        ]

        if len({cert.request_digest for cert in highest}) != 1:
            raise PBFTCertificateError(
                f"conflicting prepared digests at sequence {sequence}"
            )

        descriptions = []

        for cert in highest:
            old_envelope = validate_pbft_message(cert.pre_prepare)
            old_payload = PrePreparePayload.model_validate(
                old_envelope.payload
            )

            descriptions.append((
                old_payload.request_digest,
                old_payload.no_op,
                (
                    old_payload.request.model_dump(mode="json")
                    if old_payload.request is not None
                    else None
                ),
            ))

        if any(item != descriptions[0] for item in descriptions[1:]):
            raise PBFTCertificateError(
                f"conflicting prepared contents at sequence {sequence}"
            )

        selected[sequence] = highest[0]

    maximum_sequence = (
        max(selected) if selected else checkpoint_sequence
    )

    expected_count = maximum_sequence - checkpoint_sequence

    if len(payload.pre_prepares) != expected_count:
        raise PBFTCertificateError(
            "NEW-VIEW does not contain the complete contiguous safe sequence"
        )

    # Verify each new-view proposal in sequence order.
    for offset, raw_pp in enumerate(payload.pre_prepares, start=1):
        sequence = checkpoint_sequence + offset

        try:
            pp_envelope = validate_pbft_message(raw_pp)
        except (ValidationError, TypeError, ValueError) as exc:
            raise PBFTCertificateError(
                "invalid new-view PRE-PREPARE envelope"
            ) from exc

        if pp_envelope.type != PBFTMessageType.PRE_PREPARE.value:
            raise PBFTCertificateError(
                "NEW-VIEW contains a non-PRE-PREPARE message"
            )

        if pp_envelope.sender != primary.identity.replica_id:
            raise PBFTCertificateError(
                "PRE-PREPARE was not signed by the new primary"
            )

        if not verify_pbft_message(raw_pp, primary.identity):
            raise PBFTCertificateError(
                "invalid new-view PRE-PREPARE signature"
            )

        try:
            proposed = PrePreparePayload.model_validate(
                pp_envelope.payload
            )
        except (ValidationError, TypeError, ValueError) as exc:
            raise PBFTCertificateError(
                "invalid new-view PRE-PREPARE payload"
            ) from exc

        if (
            proposed.membership_epoch != membership.epoch
            or proposed.view != payload.view
            or proposed.sequence != sequence
        ):
            raise PBFTCertificateError(
                "new-view PRE-PREPARE has incorrect epoch, view or sequence"
            )

        previous = selected.get(sequence)

        if previous is None:
            if (
                proposed.no_op is not True
                or proposed.request is not None
                or proposed.request_digest
                != no_op_request_digest(membership.epoch, sequence)
            ):
                raise PBFTCertificateError(
                    f"sequence {sequence} must contain the correct no-op"
                )

        else:
            old_envelope = validate_pbft_message(previous.pre_prepare)
            old_payload = PrePreparePayload.model_validate(
                old_envelope.payload
            )

            if (
                proposed.request_digest != old_payload.request_digest
                or proposed.no_op != old_payload.no_op
            ):
                raise PBFTCertificateError(
                    f"prepared request changed at sequence {sequence}"
                )

            old_request = (
                old_payload.request.model_dump(mode="json")
                if old_payload.request is not None
                else None
            )
            new_request = (
                proposed.request.model_dump(mode="json")
                if proposed.request is not None
                else None
            )

            if new_request != old_request:
                raise PBFTCertificateError(
                    f"prepared request content changed at sequence {sequence}"
                )

    return True


def select_new_view_stable_checkpoint(
    message: Mapping[str, Any],
    membership: ReplicaMembership,
) -> dict:
    """Return the highest stable checkpoint from a verified NEW-VIEW."""
    verify_new_view_message(message, membership)

    envelope = validate_pbft_message(dict(message))
    payload = NewViewPayload.model_validate(envelope.payload)

    verified_view_changes = [
        ViewChangePayload.model_validate(
            validate_pbft_message(raw_vc).payload
        )
        for raw_vc in payload.view_changes
    ]

    highest_sequence = max(
        vc.stable_checkpoint.sequence
        for vc in verified_view_changes
    )

    selected = [
        vc.stable_checkpoint
        for vc in verified_view_changes
        if vc.stable_checkpoint.sequence == highest_sequence
    ]

    digests = {checkpoint.state_digest for checkpoint in selected}
    if len(digests) != 1:
        raise PBFTCertificateError(
            "conflicting highest stable checkpoint digests"
        )

    return selected[0].model_dump(mode="json")


def verify_commit_certificate(
    commit_messages: list[Mapping[str, Any]],
    membership: ReplicaMembership,
    *,
    membership_epoch: int,
    view: int,
    sequence: int,
    request_digest: str,
) -> bool:
    """Verify signed COMMIT evidence for one historical PBFT slot.

    Every signer must be a distinct registered replica with a valid
    signature. The primary is eligible to count toward the COMMIT quorum.
    The recovering replica is not required to have signed.
    """
    if not isinstance(membership, ReplicaMembership):
        raise PBFTCertificateError("a valid PBFT membership is required")

    if membership_epoch != membership.epoch:
        raise PBFTCertificateError("commit certificate membership epoch mismatch")

    if not isinstance(commit_messages, list):
        raise PBFTCertificateError("commit messages must be a list")

    required = membership.commit_message_count

    if len(commit_messages) < required:
        raise PBFTCertificateError(
            f"commit certificate requires at least {required} distinct signatures"
        )

    seen_senders: set[str] = set()

    for raw_message in commit_messages:
        try:
            message = validate_pbft_message(raw_message)
        except (ValidationError, TypeError, ValueError) as exc:
            raise PBFTCertificateError(
                "commit certificate contains a structurally invalid message"
            ) from exc

        if message.type != PBFTMessageType.COMMIT.value:
            raise PBFTCertificateError(
                "commit certificate contains a non-COMMIT message"
            )

        if message.sender in seen_senders:
            raise PBFTCertificateError(
                "commit certificate contains duplicate replica senders"
            )

        seen_senders.add(message.sender)

        try:
            member = membership.get(message.sender)
        except PBFTMembershipError as exc:
            raise PBFTCertificateError(
                "commit message sender is not in membership"
            ) from exc

        try:
            payload = CommitPayload.model_validate(message.payload)
        except (ValidationError, TypeError, ValueError) as exc:
            raise PBFTCertificateError(
                "commit certificate contains an invalid COMMIT payload"
            ) from exc

        if (
            payload.membership_epoch != membership_epoch
            or payload.view != view
            or payload.sequence != sequence
            or payload.request_digest != request_digest
        ):
            raise PBFTCertificateError(
                f"COMMIT from {message.sender} does not match the expected slot"
            )

        if not verify_pbft_message(raw_message, member.identity):
            raise PBFTCertificateError(
                f"invalid COMMIT signature from {message.sender}"
            )

    if len(seen_senders) < required:
        raise PBFTCertificateError(
            f"commit certificate requires {required} distinct replica signatures"
        )

    return True
