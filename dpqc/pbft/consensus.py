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
    transaction_request_digest,
    validate_pbft_message,
)
from .membership import ReplicaMembership
from .repository import (
    PBFTIdentityMismatch,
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

        senders: set[str] = set()

        for row in rows:
            try:
                message = json.loads(row["message_json"])
                payload = message["payload"]

                if payload.get("request_digest") != digest:
                    continue

                sender = message["sender"]

                # Membership and signature validation happened before the
                # message entered the repository.
                if sender in self.membership.replica_ids:
                    senders.add(sender)
            except (KeyError, TypeError, ValueError, json.JSONDecodeError):
                continue

        return senders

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

        message = self._signed_message(
            PBFTMessageType.PRE_PREPARE,
            payload,
        )

        self._store_pre_prepare(message, payload)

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


    def receive(self, message: dict[str, Any]) -> PBFTTransition:
        """Process one authenticated normal-case replica message."""
        try:
            envelope = validate_pbft_message(message)
        except Exception as exc:
            raise PBFTProtocolViolation(
                f"Invalid PBFT message envelope: {exc}"
            ) from exc

        message_type = PBFTMessageType(envelope.type)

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
