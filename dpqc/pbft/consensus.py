"""Normal-case PBFT consensus state machine.

This module implements authenticated PRE-PREPARE, PREPARE and COMMIT
processing for one replica. Network transport and view-change are separate.

The caller is responsible for broadcasting the returned outgoing messages.
Messages are persisted before they are returned for broadcast.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from dpqc.crypto import get_provider
from dpqc.distributed.serialization import b64d, canonical_json

from .authentication import (
    ReplicaIdentity,
    sign_pbft_message,
)
from .messages import (
    PBFTMessageType,
    TransactionRequest,
    payload_for_message,
    no_op_request_digest,
    transaction_request_digest,
    validate_pbft_message,
)
from .certificates import (
    verify_new_view_message,
    verify_prepared_certificate,
)
from .membership import ReplicaMembership
from .repository import (
    PBFTDuplicateClientRequest,
    PBFTIdentityMismatch,
    PBFTLocalVoteConflict,
    PBFTRepository,
    PBFTRepositoryError,
)


class PBFTConsensusError(RuntimeError):
    """Base exception for normal-case PBFT protocol errors."""


class PBFTProtocolViolation(PBFTConsensusError):
    """Raised when an authenticated message violates protocol rules."""


class PBFTSafetyViolation(PBFTConsensusError):
    """Raised when conflicting proposals occupy the same PBFT slot."""


@dataclass
class PBFTTransition:
    """Result of one local protocol action.

    outgoing contains signed messages ready for the transport layer.
    No message is sent over the network by this class.
    """

    accepted: bool
    phase: str
    outgoing: list[dict[str, Any]] = field(default_factory=list)
    duplicate: bool = False
    reason: str | None = None


class PBFTConsensus:
    """Normal-case PBFT engine for one independently identified replica."""

    def __init__(
        self,
        identity: ReplicaIdentity,
        membership: ReplicaMembership,
        repository: PBFTRepository,
    ) -> None:
        if not isinstance(identity, ReplicaIdentity):
            raise TypeError("identity must be a local ReplicaIdentity")

        if not isinstance(membership, ReplicaMembership):
            raise TypeError("membership must be a trusted ReplicaMembership")

        if not isinstance(repository, PBFTRepository):
            raise TypeError("repository must be a PBFTRepository")

        if repository.membership_epoch != membership.epoch:
            raise PBFTIdentityMismatch(
                "Repository and consensus membership epochs differ."
            )

        if repository.replica_id != identity.replica_id:
            raise PBFTIdentityMismatch(
                "Local identity does not match the repository replica ID."
            )

        registered = membership.get(identity.replica_id).identity

        if registered.algorithm != identity.algorithm:
            raise PBFTIdentityMismatch(
                "Local authentication algorithm differs from membership."
            )

        if registered.public_key != identity.public_key:
            raise PBFTIdentityMismatch(
                "Local public key differs from trusted membership."
            )

        # Prove that the configured private key corresponds to the registered
        # public key. This challenge is local and is never transmitted.
        try:
            challenge = (
                b"DPQC-PBFT-LOCAL-KEY-CHECK-V1:"
                + identity.replica_id.encode("utf-8")
            )
            provider = get_provider(identity.algorithm)
            proof = provider.sign(challenge, identity.secret_key)

            if not provider.verify(challenge, proof, registered.public_key):
                raise PBFTIdentityMismatch(
                    "Local private key does not match the registered public key."
                )
        except PBFTIdentityMismatch:
            raise
        except Exception as exc:
            raise PBFTIdentityMismatch(
                f"Could not validate local replica keypair: {exc}"
            ) from exc

        self.identity = identity
        self.membership = membership
        self.repository = repository
        self.storage = repository.storage

    @property
    def replica_id(self) -> str:
        return self.identity.replica_id

    def _state(self) -> dict[str, Any]:
        return self.repository.get_state()

    def _check_slot_window(self, sequence: int) -> None:
        state = self._state()

        if sequence <= state["low_watermark"]:
            raise PBFTProtocolViolation(
                f"Sequence {sequence} is at or below the low watermark."
            )

        if sequence > state["high_watermark"]:
            raise PBFTProtocolViolation(
                f"Sequence {sequence} exceeds the high watermark."
            )

    def _signed_message(
        self,
        message_type: PBFTMessageType,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        validated_payload = payload_for_message(message_type, payload)

        message = sign_pbft_message(
            self.identity,
            message_type.value,
            validated_payload,
        )

        # Persist the local vote decision before returning a message
        # for broadcast. Conflicting local votes are safety violations.
        try:
            return self.repository.record_local_vote(message)
        except PBFTRepositoryError as exc:
            from .repository import PBFTLocalVoteConflict

            if isinstance(exc, PBFTLocalVoteConflict):
                raise PBFTSafetyViolation(str(exc)) from exc
            raise

    def _slot(
        self,
        view: int,
        sequence: int,
    ) -> dict[str, Any] | None:
        rows = self.storage.query(
            """
            SELECT *
            FROM pbft_slots
            WHERE view_number = ? AND sequence_number = ?
            """,
            (view, sequence),
        )
        return rows[0] if rows else None

    def _store_pre_prepare(
        self,
        message: dict[str, Any],
        payload: dict[str, Any],
    ) -> None:
        view = payload["view"]
        sequence = payload["sequence"]
        digest = payload["request_digest"]
        request = payload.get("request")
        is_no_op = payload.get("no_op") is True

        if (request is None) == (not is_no_op):
            raise PBFTProtocolViolation(
                "PRE-PREPARE must contain exactly one request or no-op."
            )

        existing = self._slot(view, sequence)

        if existing is not None:
            if existing["request_digest"] != digest:
                raise PBFTSafetyViolation(
                    "Conflicting PRE-PREPARE requests occupy the same view/sequence."
                )
            return

        state = self._state()
        expected_sequence = state["next_sequence"]

        if sequence != expected_sequence:
            raise PBFTProtocolViolation(
                f"Expected sequence {expected_sequence}, received {sequence}."
            )

        pre_prepare_json = canonical_json(message).decode("utf-8")

        with self.storage.transaction() as conn:
            if not is_no_op:
                request_json = canonical_json(request).decode("utf-8")

                prior_request = conn.execute(
                    """
                    SELECT request_digest
                    FROM pbft_requests
                    WHERE client_id = ? AND request_id = ?
                    """,
                    (request["client_id"], request["request_id"]),
                ).fetchone()

                if prior_request is not None:
                    if prior_request["request_digest"] != digest:
                        raise PBFTSafetyViolation(
                            "A client reused a request ID with different request content."
                        )
                    raise PBFTProtocolViolation(
                        "This client request ID has already been ordered."
                    )

                conn.execute(
                    """
                    INSERT INTO pbft_requests (
                        client_id, request_id, request_digest,
                        request_json, status, sequence_number, first_seen_at
                    )
                    VALUES (?, ?, ?, ?, 'ORDERED', ?, strftime('%s','now'))
                    """,
                    (
                        request["client_id"],
                        request["request_id"],
                        digest,
                        request_json,
                        sequence,
                    ),
                )

            conn.execute(
                """
                INSERT INTO pbft_slots (
                    view_number, sequence_number, request_digest,
                    pre_prepare_json, prepared, committed, executed
                )
                VALUES (?, ?, ?, ?, 0, 0, 0)
                """,
                (view, sequence, digest, pre_prepare_json),
            )

            conn.execute(
                """
                UPDATE pbft_state
                SET next_sequence = MAX(next_sequence, ?)
                WHERE singleton = 1
                """,
                (sequence + 1,),
            )
    def _matching_senders(
        self,
        message_type: PBFTMessageType,
        view: int,
        sequence: int,
        digest: str,
    ) -> set[str]:
        rows = self.repository.get_messages(
            view=view,
            sequence=sequence,
            message_type=message_type.value,
        )

        # Track every distinct digest signed by each replica
        # within the same membership epoch and PBFT slot.
        sender_digests: dict[tuple[str, int], set[str]] = {}

        for row in rows:
            try:
                message = json.loads(row["message_json"])

                if not isinstance(message, dict):
                    raise ValueError("message envelope must be an object")

                payload = message.get("payload")
                if not isinstance(payload, dict):
                    raise ValueError("message payload must be an object")

                sender = message["sender"]
                epoch = payload["membership_epoch"]
                request_digest = payload["request_digest"]

                if not isinstance(sender, str) or not sender:
                    raise ValueError("message sender must be a non-empty string")

                if not isinstance(epoch, int) or isinstance(epoch, bool):
                    raise ValueError("membership epoch must be an integer")

                if not isinstance(request_digest, str) or not request_digest:
                    raise ValueError("request digest must be a non-empty string")

            except (KeyError, TypeError, ValueError) as exc:
                raise PBFTRepositoryError(
                    f"Malformed persisted {message_type.value} message "
                    f"for PBFT slot view={view}, sequence={sequence}"
                ) from exc

            if sender not in self.membership.replica_ids:
                continue

            if epoch != self.membership.epoch:
                continue

            key = (sender, epoch)
            sender_digests.setdefault(key, set()).add(request_digest)

        # Exclude equivocating replicas from every digest's quorum.
        return {
            sender
            for (sender, epoch), digests in sender_digests.items()
            if epoch == self.membership.epoch
            and len(digests) == 1
            and digest in digests
        }


    def _mark_prepared(
        self,
        view: int,
        sequence: int,
        digest: str,
    ) -> None:
        with self.storage.transaction() as conn:
            row = conn.execute(
                """
                SELECT request_digest
                FROM pbft_slots
                WHERE view_number = ? AND sequence_number = ?
                """,
                (view, sequence),
            ).fetchone()

            if row is None or row["request_digest"] != digest:
                raise PBFTProtocolViolation(
                    "Cannot prepare a slot without its matching PRE-PREPARE."
                )

            conn.execute(
                """
                UPDATE pbft_slots
                SET prepared = 1
                WHERE view_number = ? AND sequence_number = ?
                """,
                (view, sequence),
            )

    def _mark_committed(
        self,
        view: int,
        sequence: int,
        digest: str,
    ) -> None:
        with self.storage.transaction() as conn:
            row = conn.execute(
                """
                SELECT request_digest, prepared
                FROM pbft_slots
                WHERE view_number = ? AND sequence_number = ?
                """,
                (view, sequence),
            ).fetchone()

            if row is None or row["request_digest"] != digest:
                raise PBFTProtocolViolation(
                    "Cannot commit an unknown or conflicting slot."
                )

            if not row["prepared"]:
                raise PBFTProtocolViolation(
                    "Cannot mark a slot committed before it is prepared."
                )

            conn.execute(
                """
                UPDATE pbft_slots
                SET committed = 1
                WHERE view_number = ? AND sequence_number = ?
                """,
                (view, sequence),
            )

    def _prepare_payload(
        self,
        view: int,
        sequence: int,
        digest: str,
    ) -> dict[str, Any]:
        return {
            "membership_epoch": self.membership.epoch,
            "view": view,
            "sequence": sequence,
            "request_digest": digest,
        }

    def _maybe_commit(
        self,
        view: int,
        sequence: int,
        digest: str,
    ) -> list[dict[str, Any]]:
        slot = self._slot(view, sequence)

        if slot is None or slot["request_digest"] != digest:
            return []

        if slot["prepared"]:
            # Recover from a crash after PREPARED was persisted.
            # Reuse an existing own COMMIT rather than signing another one,
            # but always re-check the persisted commit certificate.
            own_commits = self._matching_senders(
                PBFTMessageType.COMMIT,
                view,
                sequence,
                digest,
            )

            outgoing = []

            if self.replica_id not in own_commits:
                commit_message = self._signed_message(
                    PBFTMessageType.COMMIT,
                    self._prepare_payload(view, sequence, digest),
                )
                outgoing.append(commit_message)

            # Important: this check must also run when our own COMMIT
            # already exists in the durable message log.
            self._mark_committed_if_quorum(view, sequence, digest)

            return outgoing

        prepare_senders = self._matching_senders(
            PBFTMessageType.PREPARE,
            view,
            sequence,
            digest,
        )

        primary_id = self.membership.primary_for_view(view).replica_id

        # In PBFT, PREPARE certificates contain 2f matching PREPARE
        # messages from distinct backups. The primary does not send PREPARE.
        backup_senders = prepare_senders - {primary_id}

        if len(backup_senders) < self.membership.prepare_message_count:
            return []

        # A backup must include its own PREPARE in its prepared certificate.
        # The primary is the exception because it does not send PREPARE.
        primary_id = self.membership.primary_for_view(view).replica_id

        if (
            self.replica_id != primary_id
            and self.replica_id not in backup_senders
        ):
            return []
        self._mark_prepared(view, sequence, digest)

        commit_message = self._signed_message(
            PBFTMessageType.COMMIT,
            self._prepare_payload(view, sequence, digest),
        )

        self._mark_committed_if_quorum(view, sequence, digest)

        return [commit_message]

    def _mark_committed_if_quorum(
        self,
        view: int,
        sequence: int,
        digest: str,
    ) -> bool:
        slot = self._slot(view, sequence)

        if slot is None or slot["request_digest"] != digest:
            return False

        if not slot["prepared"] or slot["committed"]:
            return bool(slot and slot["committed"])

        commit_senders = self._matching_senders(
            PBFTMessageType.COMMIT,
            view,
            sequence,
            digest,
        )

        if (
            len(commit_senders) < self.membership.commit_message_count
            or self.replica_id not in commit_senders
        ):
            return False

        self._mark_committed(view, sequence, digest)
        return True

    def propose(
        self,
        request: TransactionRequest | dict[str, Any],
    ) -> PBFTTransition:
        """Propose one client request. Only the current primary may call this."""
        if isinstance(request, TransactionRequest):
            request_model = request
        else:
            request_model = TransactionRequest.model_validate(request)

        state = self._state()
        view = state["current_view"]
        primary = self.membership.primary_for_view(view)

        if primary.replica_id != self.replica_id:
            raise PBFTProtocolViolation(
                "Only the primary for the current view may propose requests."
            )

        sequence = state["next_sequence"]
        self._check_slot_window(sequence)

        digest = transaction_request_digest(request_model)
        payload = {
            "membership_epoch": self.membership.epoch,
            "view": view,
            "sequence": sequence,
            "request_digest": digest,
            "request": request_model.model_dump(mode="json"),
        }

        validated_payload = payload_for_message(
            PBFTMessageType.PRE_PREPARE,
            payload,
        )

        message = sign_pbft_message(
            self.identity,
            PBFTMessageType.PRE_PREPARE.value,
            validated_payload,
        )

        try:
            message = self.repository.record_pre_prepare(message)
        except PBFTDuplicateClientRequest as exc:
            raise PBFTProtocolViolation(str(exc)) from exc
        except PBFTLocalVoteConflict as exc:
            raise PBFTSafetyViolation(str(exc)) from exc

        outgoing: list[dict[str, Any]] = [message]

        # f=0 is supported for deterministic single-replica tests.
        # With f>=1, the primary waits for 2f backup PREPARE messages.
        if self.membership.prepare_message_count == 0:
            self._mark_prepared(view, sequence, digest)
            commit = self._signed_message(
                PBFTMessageType.COMMIT,
                self._prepare_payload(view, sequence, digest),
            )
            outgoing.append(commit)
            self._mark_committed_if_quorum(view, sequence, digest)

        return PBFTTransition(
            accepted=True,
            phase="PRE-PREPARE",
            outgoing=outgoing,
        )


    def install_new_view(
        self,
        message: dict[str, Any],
    ) -> PBFTTransition:
        """Install a verified NEW-VIEW and begin the backup PREPARE phase.

        The repository atomically verifies and installs the certificate
        and its PRE-PREPARE proposals. Each backup then persists its own
        PREPARE vote before returning it for transport.

        The new primary does not issue PREPARE messages.
        """
        try:
            envelope = validate_pbft_message(message)

            if envelope.type != PBFTMessageType.NEW_VIEW.value:
                raise PBFTProtocolViolation(
                    "Expected a signed NEW-VIEW message."
                )

            payload = payload_for_message(
                PBFTMessageType.NEW_VIEW,
                envelope.payload,
            )

        except PBFTProtocolViolation:
            raise
        except Exception as exc:
            raise PBFTProtocolViolation(
                f"Invalid NEW-VIEW message: {exc}"
            ) from exc

        view = payload["view"]

        # Determine whether this exact view was already accepted.
        previously_accepted = (
            self.repository.get_accepted_new_view(view) is not None
        )

        # This performs certificate verification and atomic installation.
        self.repository.accept_new_view(message)

        # An already accepted certificate may be replayed after the
        # replica has advanced to a later view. Preserve idempotent
        # acceptance, but never generate fresh votes for an old view.
        state = self._state()

        if view < state["current_view"]:
            return PBFTTransition(
                accepted=True,
                phase="NEW-VIEW",
                outgoing=[],
                duplicate=True,
                reason="Previously accepted NEW-VIEW belongs to an older view.",
            )

        primary_id = self.membership.primary_for_view(view).replica_id
        outgoing: list[dict[str, Any]] = []

        for raw_pre_prepare in payload["pre_prepares"]:
            pp_envelope = validate_pbft_message(raw_pre_prepare)

            pp_payload = payload_for_message(
                PBFTMessageType.PRE_PREPARE,
                pp_envelope.payload,
            )

            sequence = pp_payload["sequence"]
            digest = pp_payload["request_digest"]

            # The primary never sends PREPARE for its own proposal.
            if self.replica_id != primary_id:
                existing_prepares = self._matching_senders(
                    PBFTMessageType.PREPARE,
                    view,
                    sequence,
                    digest,
                )

                if self.replica_id not in existing_prepares:
                    prepare = self._signed_message(
                        PBFTMessageType.PREPARE,
                        self._prepare_payload(
                            view,
                            sequence,
                            digest,
                        ),
                    )
                    outgoing.append(prepare)

            # Re-evaluate the prepared certificate after installation.
            # This also supports recovery if quorum messages were persisted
            # before this method was called.
            outgoing.extend(
                self._maybe_commit(
                    view,
                    sequence,
                    digest,
                )
            )

        return PBFTTransition(
            accepted=True,
            phase="PREPARE" if outgoing else "NEW-VIEW",
            outgoing=outgoing,
            duplicate=previously_accepted,
        )


    def initiate_view_change(self, target_view: int) -> PBFTTransition:
        """Create and durably persist this replica's VIEW-CHANGE vote.

        The message includes the latest locally stable checkpoint and
        verified prepared certificates above that checkpoint. It is
        returned for transport; this method does not send network traffic.
        """
        if (
            isinstance(target_view, bool)
            or not isinstance(target_view, int)
            or target_view < 1
        ):
            raise ValueError("target_view must be a positive integer.")

        state = self._state()

        if target_view <= state["current_view"]:
            raise PBFTProtocolViolation(
                "Target view must be greater than the current view."
            )

        checkpoint = (
            self.repository.get_latest_stable_checkpoint_certificate()
        )
        checkpoint_sequence = checkpoint["sequence"]

        rows = self.storage.query(
            """
            SELECT view_number, sequence_number, request_digest,
                   pre_prepare_json
            FROM pbft_slots
            WHERE prepared = 1
              AND sequence_number > ?
            ORDER BY sequence_number ASC, view_number ASC
            """,
            (checkpoint_sequence,),
        )

        # Retain the highest prepared view for each sequence.
        selected_slots = {}

        for row in rows:
            sequence = row["sequence_number"]
            view = row["view_number"]
            digest = row["request_digest"]

            if view >= target_view:
                raise PBFTSafetyViolation(
                    "A prepared slot belongs to the target view or a later view."
                )

            existing = selected_slots.get(sequence)

            if existing is not None and existing["request_digest"] != digest:
                raise PBFTSafetyViolation(
                    "Conflicting prepared digests exist for one sequence."
                )

            if existing is None or view > existing["view_number"]:
                selected_slots[sequence] = row

        prepared_certificates = []

        for sequence in sorted(selected_slots):
            slot = selected_slots[sequence]
            view = slot["view_number"]
            digest = slot["request_digest"]

            try:
                pre_prepare = json.loads(slot["pre_prepare_json"])
            except Exception as exc:
                raise PBFTSafetyViolation(
                    f"Prepared sequence {sequence} has invalid PRE-PREPARE data."
                ) from exc

            primary_id = self.membership.primary_for_view(view).identity.replica_id
            prepare_rows = self.repository.get_messages(
                view=view,
                sequence=sequence,
                message_type=PBFTMessageType.PREPARE.value,
            )

            eligible_senders = self._matching_senders(
                PBFTMessageType.PREPARE,
                view,
                sequence,
                digest,
            )

            prepares_by_sender = {}

            for prepare_row in prepare_rows:
                try:
                    prepare = json.loads(prepare_row["message_json"])
                    payload = prepare["payload"]
                    sender = prepare["sender"]

                    if (
                        payload.get("membership_epoch") != self.membership.epoch
                        or payload.get("view") != view
                        or payload.get("sequence") != sequence
                        or payload.get("request_digest") != digest
                        or sender == primary_id
                        or sender not in self.membership.replica_ids
                        or sender not in eligible_senders
                    ):
                        continue

                    prepares_by_sender.setdefault(sender, prepare)

                except (KeyError, TypeError, ValueError, json.JSONDecodeError):
                    continue

            certificate = {
                "membership_epoch": self.membership.epoch,
                "view": view,
                "sequence": sequence,
                "request_digest": digest,
                "pre_prepare": pre_prepare,
                "prepares": [
                    prepares_by_sender[sender]
                    for sender in sorted(prepares_by_sender)
                ],
            }

            try:
                verify_prepared_certificate(
                    certificate,
                    self.membership,
                )
            except Exception as exc:
                raise PBFTSafetyViolation(
                    f"Prepared sequence {sequence} has incomplete or "
                    f"invalid certificate evidence: {exc}"
                ) from exc

            prepared_certificates.append(certificate)

        payload = payload_for_message(
            PBFTMessageType.VIEW_CHANGE,
            {
                "membership_epoch": self.membership.epoch,
                "new_view": target_view,
                "stable_checkpoint": checkpoint,
                "prepared_certificates": prepared_certificates,
            },
        )

        message = sign_pbft_message(
            self.identity,
            PBFTMessageType.VIEW_CHANGE.value,
            payload,
        )

        existing_votes = self.storage.query(
            """
            SELECT replica_id
            FROM pbft_view_change_votes
            WHERE replica_id = ?
              AND membership_epoch = ?
              AND target_view = ?
            """,
            (
                self.replica_id,
                self.membership.epoch,
                target_view,
            ),
        )

        persisted_message = self.repository.record_local_view_change(message)

        return PBFTTransition(
            accepted=True,
            phase=PBFTMessageType.VIEW_CHANGE.value,
            outgoing=[persisted_message],
            duplicate=bool(existing_votes),
        )



    def _maybe_create_new_view(
        self,
        target_view: int,
    ) -> PBFTTransition | None:
        """Build and install a NEW-VIEW when this replica is its primary."""

        if (
            isinstance(target_view, bool)
            or not isinstance(target_view, int)
            or target_view <= 0
        ):
            raise PBFTProtocolViolation(
                "Target view must be a positive integer."
            )

        current_view = self.repository.get_state()["current_view"]

        if target_view <= current_view:
            raise PBFTProtocolViolation(
                "Target view must be greater than the current view."
            )

        primary = self.membership.primary_for_view(target_view)

        if primary.replica_id != self.replica_id:
            return None

        view_changes = self.repository.get_view_change_messages(
            target_view
        )

        by_sender = {
            message["sender"]: message
            for message in view_changes
        }

        if self.replica_id not in by_sender:
            return None

        required = self.membership.commit_message_count

        if len(by_sender) < required:
            return None

        selected_senders = [
            self.replica_id,
            *sorted(
                sender
                for sender in by_sender
                if sender != self.replica_id
            )[: required - 1],
        ]

        selected_view_changes = [
            by_sender[sender]
            for sender in selected_senders
        ]

        checkpoints = [
            payload_for_message(
                PBFTMessageType.VIEW_CHANGE,
                message["payload"],
            )["stable_checkpoint"]
            for message in selected_view_changes
        ]

        checkpoint_sequence = max(
            checkpoint["sequence"]
            for checkpoint in checkpoints
        )

        highest_checkpoints = [
            checkpoint
            for checkpoint in checkpoints
            if checkpoint["sequence"] == checkpoint_sequence
        ]

        checkpoint_digests = {
            checkpoint["state_digest"]
            for checkpoint in highest_checkpoints
        }

        if len(checkpoint_digests) != 1:
            raise PBFTSafetyViolation(
                "Conflicting stable checkpoint digests at "
                f"sequence {checkpoint_sequence}."
            )

        candidates: dict[int, list[dict[str, Any]]] = {}

        for view_change in selected_view_changes:
            vc_payload = payload_for_message(
                PBFTMessageType.VIEW_CHANGE,
                view_change["payload"],
            )

            for certificate in vc_payload["prepared_certificates"]:
                sequence = certificate["sequence"]

                # A prepared certificate at or below the selected
                # stable checkpoint must not affect the new log.
                if sequence <= checkpoint_sequence:
                    continue

                candidates.setdefault(sequence, []).append(
                    certificate
                )

        selected_certificates = {}

        for sequence, certificates in candidates.items():
            highest_view = max(
                certificate["view"]
                for certificate in certificates
            )

            highest = [
                certificate
                for certificate in certificates
                if certificate["view"] == highest_view
            ]

            digests = {
                certificate["request_digest"]
                for certificate in highest
            }

            if len(digests) != 1:
                raise PBFTSafetyViolation(
                    f"Conflicting prepared digests at sequence {sequence}."
                )

            reference_envelope = validate_pbft_message(
                highest[0]["pre_prepare"]
            )
            reference_payload = payload_for_message(
                PBFTMessageType.PRE_PREPARE,
                reference_envelope.payload,
            )

            for certificate in highest[1:]:
                envelope = validate_pbft_message(
                    certificate["pre_prepare"]
                )
                payload = payload_for_message(
                    PBFTMessageType.PRE_PREPARE,
                    envelope.payload,
                )

                if (
                    payload.get("request") != reference_payload.get("request")
                    or payload.get("no_op") != reference_payload.get("no_op")
                ):
                    raise PBFTSafetyViolation(
                        "Conflicting prepared request contents at "
                        f"sequence {sequence}."
                    )

            selected_certificates[sequence] = highest[0]

        maximum_sequence = max(
            selected_certificates,
            default=checkpoint_sequence,
        )

        pre_prepares = []

        for sequence in range(
            checkpoint_sequence + 1,
            maximum_sequence + 1,
        ):
            certificate = selected_certificates.get(sequence)

            if certificate is not None:
                old_envelope = validate_pbft_message(
                    certificate["pre_prepare"]
                )

                old_payload = payload_for_message(
                    PBFTMessageType.PRE_PREPARE,
                    old_envelope.payload,
                )

                request = old_payload.get("request")
                no_op = old_payload.get("no_op")
                digest = old_payload["request_digest"]

            else:
                request = None
                no_op = True
                digest = no_op_request_digest(
                    self.membership.epoch,
                    sequence,
                )

            payload = payload_for_message(
                PBFTMessageType.PRE_PREPARE,
                {
                    "membership_epoch": self.membership.epoch,
                    "view": target_view,
                    "sequence": sequence,
                    "request_digest": digest,
                    "request": request,
                    "no_op": no_op,
                },
            )

            pre_prepares.append(
                sign_pbft_message(
                    self.identity,
                    PBFTMessageType.PRE_PREPARE.value,
                    payload,
                )
            )

        new_view_payload = payload_for_message(
            PBFTMessageType.NEW_VIEW,
            {
                "membership_epoch": self.membership.epoch,
                "view": target_view,
                "view_changes": selected_view_changes,
                "pre_prepares": pre_prepares,
            },
        )

        new_view_message = sign_pbft_message(
            self.identity,
            PBFTMessageType.NEW_VIEW.value,
            new_view_payload,
        )

        try:
            verify_new_view_message(
                new_view_message,
                self.membership,
            )
        except Exception as exc:
            raise PBFTSafetyViolation(
                f"Constructed NEW-VIEW failed verification: {exc}"
            ) from exc

        installed = self.install_new_view(new_view_message)

        return PBFTTransition(
            accepted=True,
            phase=PBFTMessageType.NEW_VIEW.value,
            outgoing=[
                new_view_message,
                *installed.outgoing,
            ],
            duplicate=installed.duplicate,
        )

    def create_checkpoint(self, sequence: int) -> PBFTTransition:
        """Create and persist this replica's signed checkpoint vote.

        The returned CHECKPOINT message is ready for broadcast. A stable
        checkpoint is installed only after the repository verifies a
        2f+1 certificate and the local execution snapshot.
        """
        snapshot = self.repository.build_checkpoint_snapshot(sequence)
        state_digest = self.repository.checkpoint_snapshot_digest(snapshot)

        payload = payload_for_message(
            PBFTMessageType.CHECKPOINT,
            {
                "membership_epoch": self.membership.epoch,
                "sequence": sequence,
                "state_digest": state_digest,
            },
        )

        message = sign_pbft_message(
            self.identity,
            PBFTMessageType.CHECKPOINT.value,
            payload,
        )

        existing_votes = self.repository.storage.query(
            """
            SELECT replica_id
            FROM pbft_checkpoint_votes
            WHERE replica_id = ?
              AND membership_epoch = ?
              AND sequence_number = ?
            """,
            (
                self.replica_id,
                self.membership.epoch,
                sequence,
            ),
        )

        persisted_message = self.repository.record_local_checkpoint(message)

        stable = self.repository.stabilize_checkpoint(
            sequence,
            state_digest,
        )

        return PBFTTransition(
            accepted=True,
            phase="CHECKPOINT",
            outgoing=[persisted_message],
            duplicate=bool(existing_votes),
            reason=(
                None
                if stable
                else "Checkpoint is awaiting a 2f+1 certificate "
                     "and matching local execution state."
            ),
        )


    def receive(self, message: dict[str, Any]) -> PBFTTransition:
        """Process one authenticated normal-case replica message."""
        try:
            envelope = validate_pbft_message(message)
        except Exception as exc:
            raise PBFTProtocolViolation(
                f"Invalid PBFT message envelope: {exc}"
            ) from exc

        message_type = PBFTMessageType(envelope.type)

        if message_type == PBFTMessageType.NEW_VIEW:
            return self.install_new_view(message)

        if message_type == PBFTMessageType.VIEW_CHANGE:
            payload = payload_for_message(
                PBFTMessageType.VIEW_CHANGE,
                envelope.payload,
            )

            target_view = payload["new_view"]

            if payload["membership_epoch"] != self.membership.epoch:
                raise PBFTProtocolViolation(
                    "VIEW-CHANGE membership epoch is stale."
                )

            current_view = self.repository.get_state()["current_view"]

            if target_view < current_view:
                raise PBFTProtocolViolation(
                    "VIEW-CHANGE targets an already superseded view."
                )

            # Authenticate, semantically verify and durably persist the
            # remote vote. Exact retransmissions remain idempotent.
            was_new = self.repository.append_verified_message(message)

            # A late VIEW-CHANGE for the currently installed view must
            # never cause the primary to construct that view again.
            if target_view == current_view:
                return PBFTTransition(
                    accepted=True,
                    phase=PBFTMessageType.VIEW_CHANGE.value,
                    duplicate=not was_new,
                    reason="The target view is already installed.",
                )

            # Only the deterministic primary can construct NEW-VIEW.
            # The builder independently checks the 2f+1 quorum and
            # requires the primary's own VIEW-CHANGE.
            new_view_transition = self._maybe_create_new_view(
                target_view
            )

            if new_view_transition is not None:
                return new_view_transition

            return PBFTTransition(
                accepted=True,
                phase=PBFTMessageType.VIEW_CHANGE.value,
                duplicate=not was_new,
                reason=(
                    "VIEW-CHANGE recorded. NEW-VIEW construction "
                    "requires the designated primary and a 2f+1 quorum."
                ),
            )

        if message_type == PBFTMessageType.CHECKPOINT:
            payload = payload_for_message(
                PBFTMessageType.CHECKPOINT,
                envelope.payload,
            )

            if payload["membership_epoch"] != self.membership.epoch:
                raise PBFTProtocolViolation(
                    "CHECKPOINT membership epoch is stale."
                )

            # This method authenticates and atomically records the remote
            # vote. It also rejects a second, conflicting vote by that replica.
            was_new = self.repository.record_checkpoint_message(message)

            # A duplicate delivery can still trigger stabilization if this
            # replica's local execution has since caught up.
            stable = self.repository.stabilize_checkpoint(
                payload["sequence"],
                payload["state_digest"],
            )

            return PBFTTransition(
                accepted=True,
                phase="CHECKPOINT",
                duplicate=not was_new,
                reason=(
                    None
                    if stable
                    else "Checkpoint is awaiting a 2f+1 certificate "
                         "and matching local execution state."
                ),
            )

        if message_type not in {
            PBFTMessageType.PRE_PREPARE,
            PBFTMessageType.PREPARE,
            PBFTMessageType.COMMIT,
        }:
            raise PBFTProtocolViolation(
                f"{message_type.value} is not handled by the normal-case engine."
            )

        # The repository verifies sender membership, algorithm, signature,
        # payload schema and membership epoch before persistence.
        was_new = self.repository.append_verified_message(message)

        payload = envelope.payload
        view = payload["view"]
        sequence = payload["sequence"]
        digest = payload["request_digest"]

        state = self._state()

        if payload["membership_epoch"] != self.membership.epoch:
            raise PBFTProtocolViolation("Message membership epoch is stale.")

        if view != state["current_view"]:
            raise PBFTProtocolViolation(
                "Message view differs from the local current view. "
                "View-change handling is not implemented yet."
            )

        self._check_slot_window(sequence)

        outgoing: list[dict[str, Any]] = []

        if message_type == PBFTMessageType.PRE_PREPARE:
            primary = self.membership.primary_for_view(view)

            if envelope.sender != primary.replica_id:
                raise PBFTProtocolViolation(
                    "PRE-PREPARE sender is not the primary for this view."
                )

            if self.replica_id == primary.replica_id:
                raise PBFTProtocolViolation(
                    "The primary must use propose(), not receive its own PRE-PREPARE."
                )

            self._store_pre_prepare(message, payload)

            # Do not sign another PREPARE if this replica has already
            # persisted one for the same slot and request digest.
            existing_prepares = self._matching_senders(
                PBFTMessageType.PREPARE,
                view,
                sequence,
                digest,
            )

            if self.replica_id not in existing_prepares:
                prepare = self._signed_message(
                    PBFTMessageType.PREPARE,
                    self._prepare_payload(view, sequence, digest),
                )
                outgoing.append(prepare)

            # Also handles recovery after persisted protocol state.
            outgoing.extend(self._maybe_commit(view, sequence, digest))

            return PBFTTransition(
                accepted=True,
                phase="PREPARE",
                outgoing=outgoing,
                duplicate=not was_new,
            )

        slot = self._slot(view, sequence)

        if slot is None:
            raise PBFTProtocolViolation(
                f"{message_type.value} arrived before its PRE-PREPARE."
            )

        if slot["request_digest"] != digest:
            raise PBFTSafetyViolation(
                f"{message_type.value} digest conflicts with the slot proposal."
            )

        if message_type == PBFTMessageType.PREPARE:
            primary_id = self.membership.primary_for_view(view).replica_id

            if envelope.sender == primary_id:
                raise PBFTProtocolViolation(
                    "The primary must not send a PREPARE message."
                )

            outgoing.extend(self._maybe_commit(view, sequence, digest))

            return PBFTTransition(
                accepted=True,
                phase=(
                    "COMMIT"
                    if outgoing
                    else "PREPARE"
                ),
                outgoing=outgoing,
                duplicate=not was_new,
            )

        # COMMIT messages are recorded even if this replica has not yet
        # become prepared. They count only after a local prepared certificate
        # exists.
        committed = self._mark_committed_if_quorum(
            view,
            sequence,
            digest,
        )

        return PBFTTransition(
            accepted=True,
            phase="COMMITTED" if committed else "COMMIT",
            outgoing=outgoing,
            duplicate=not was_new,
        )


    def execute_committed(
        self,
        view: int,
        sequence: int,
    ) -> str:
        """Execute a committed request or no-op once, in sequence order.

        Results are retrieved using the complete client request identity,
        not sequence number alone.
        """
        slot = self._slot(view, sequence)

        if slot is None:
            raise PBFTProtocolViolation("Unknown PBFT slot.")

        if not slot["committed"]:
            raise PBFTProtocolViolation(
                "A request cannot execute before it is committed locally."
            )

        pre_prepare = json.loads(slot["pre_prepare_json"])
        payload = pre_prepare["payload"]
        is_no_op = payload.get("no_op") is True

        request = None

        if is_no_op:
            result = "NO-OP"
        else:
            request = TransactionRequest.model_validate(payload["request"])

            # Verify the request signature using its transaction algorithm.
            try:
                provider = get_provider(request.algorithm)
                public_key = b64d(request.public_key_b64)
                signed_message = b64d(request.message_b64)
                signature = b64d(request.signature_b64)

                valid = provider.verify(
                    signed_message,
                    signature,
                    public_key,
                )
            except Exception:
                valid = False

            result = "ACCEPTED" if valid else "REJECTED"

        # A previously executed slot must return its own persisted result.
        if slot["executed"]:
            if is_no_op:
                return "NO-OP"

            rows = self.storage.query(
                """
                SELECT result_json
                FROM pbft_requests
                WHERE client_id = ?
                  AND request_id = ?
                  AND request_digest = ?
                  AND sequence_number = ?
                """,
                (
                    request.client_id,
                    request.request_id,
                    transaction_request_digest(request),
                    sequence,
                ),
            )

            if not rows or not rows[0]["result_json"]:
                raise PBFTConsensusError(
                    "Executed slot is missing its persisted request result."
                )

            return json.loads(rows[0]["result_json"])["result"]

        state = self._state()

        if sequence != state["last_executed"] + 1:
            raise PBFTProtocolViolation(
                "Requests must execute in contiguous sequence order."
            )

        result_json = canonical_json(
            {"result": result}
        ).decode("utf-8")

        with self.storage.transaction() as conn:
            current_slot = conn.execute(
                """
                SELECT committed, executed, request_digest
                FROM pbft_slots
                WHERE view_number = ? AND sequence_number = ?
                """,
                (view, sequence),
            ).fetchone()

            if current_slot is None or not current_slot["committed"]:
                raise PBFTProtocolViolation(
                    "Slot lost its committed state before execution."
                )

            if current_slot["request_digest"] != slot["request_digest"]:
                raise PBFTSafetyViolation(
                    "Slot request digest changed during execution."
                )

            # Handle a concurrent or repeated execution safely.
            if current_slot["executed"]:
                if is_no_op:
                    return "NO-OP"

                rows = conn.execute(
                    """
                    SELECT result_json
                    FROM pbft_requests
                    WHERE client_id = ?
                      AND request_id = ?
                      AND request_digest = ?
                      AND sequence_number = ?
                    """,
                    (
                        request.client_id,
                        request.request_id,
                        current_slot["request_digest"],
                        sequence,
                    ),
                ).fetchone()

                if rows is None or not rows["result_json"]:
                    raise PBFTConsensusError(
                        "Executed slot is missing its persisted request result."
                    )

                return json.loads(rows["result_json"])["result"]

            conn.execute(
                """
                UPDATE pbft_slots
                SET executed = 1
                WHERE view_number = ? AND sequence_number = ?
                """,
                (view, sequence),
            )

            if not is_no_op:
                cursor = conn.execute(
                    """
                    UPDATE pbft_requests
                    SET status = 'EXECUTED',
                        result_json = ?
                    WHERE client_id = ?
                      AND request_id = ?
                      AND request_digest = ?
                      AND sequence_number = ?
                    """,
                    (
                        result_json,
                        request.client_id,
                        request.request_id,
                        current_slot["request_digest"],
                        sequence,
                    ),
                )

                if cursor.rowcount != 1:
                    raise PBFTConsensusError(
                        "Could not update exactly one matching client request."
                    )

            conn.execute(
                """
                UPDATE pbft_state
                SET last_executed = ?
                WHERE singleton = 1
                """,
                (sequence,),
            )

        return result
