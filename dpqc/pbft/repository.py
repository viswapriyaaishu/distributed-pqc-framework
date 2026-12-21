"""Repository for durable state belonging to one authenticated PBFT replica."""
from __future__ import annotations

import hashlib
import json
import time
from typing import Any

from dpqc.distributed.serialization import canonical_json

from .authentication import verify_pbft_message
from .certificates import (
    select_new_view_stable_checkpoint,
    verify_checkpoint_certificate,
    verify_new_view_message,
    verify_view_change_message,
)
from .membership import PBFTMembershipError, ReplicaMembership
from .messages import (
    PBFTMessageType,
    TransactionRequest,
    no_op_request_digest,
    payload_for_message,
    transaction_request_digest,
    validate_pbft_message,
)
from .storage import PBFTStorage


class PBFTRepositoryError(RuntimeError):
    """Base exception for PBFT repository errors."""


class PBFTIdentityMismatch(PBFTRepositoryError):
    """Raised for an untrusted identity or incompatible membership epoch."""


class PBFTStateRegression(PBFTRepositoryError):
    """Raised when an update would move protocol state backwards."""


class PBFTLocalVoteConflict(PBFTRepositoryError):
    """Raised when this replica attempts conflicting votes in one slot."""

class PBFTDuplicateClientRequest(PBFTRepositoryError):
    """Raised when a client request has already been ordered."""



class PBFTCheckpointConflict(PBFTRepositoryError):
    """Raised when this replica attempts conflicting CHECKPOINT messages."""

class PBFTViewChangeConflict(PBFTRepositoryError):
    """Raised when a replica attempts conflicting VIEW-CHANGE messages."""

class PBFTNewViewConflict(PBFTRepositoryError):
    """Raised when conflicting NEW-VIEW certificates target the same view."""


class PBFTRepository:
    """Persists messages only after membership and signature verification."""

    def __init__(
        self,
        storage: PBFTStorage,
        membership: ReplicaMembership,
        replica_id: str,
        high_watermark: int = 1000,
    ):
        if not isinstance(membership, ReplicaMembership):
            raise TypeError("a trusted ReplicaMembership is required")
        if not isinstance(replica_id, str) or not replica_id.strip():
            raise ValueError("replica_id must not be empty")
        if isinstance(high_watermark, bool) or not isinstance(high_watermark, int) or high_watermark < 1:
            raise ValueError("high_watermark must be a positive integer")

        try:
            membership.get(replica_id)
        except Exception as exc:
            raise PBFTIdentityMismatch(
                f"local replica {replica_id!r} is not in membership"
            ) from exc

        self.storage = storage
        self.membership = membership
        self.replica_id = replica_id
        self.membership_epoch = membership.epoch

        with self.storage.transaction() as conn:
            existing = conn.execute(
                "SELECT * FROM pbft_state WHERE singleton = 1"
            ).fetchone()

            if existing is None:
                conn.execute(
                    """
                    INSERT INTO pbft_state (
                        singleton, replica_id, membership_epoch,
                        current_view, next_sequence, low_watermark,
                        high_watermark, last_executed
                    )
                    VALUES (1, ?, ?, 0, 1, 0, ?, 0)
                    """,
                    (replica_id, self.membership_epoch, high_watermark),
                )
            else:
                if existing["replica_id"] != replica_id:
                    raise PBFTIdentityMismatch(
                        f"Database belongs to replica {existing['replica_id']!r}, "
                        f"not {replica_id!r}."
                    )
                if existing["membership_epoch"] != self.membership_epoch:
                    raise PBFTIdentityMismatch(
                        "Database membership epoch does not match the trusted "
                        "membership. Use an authorized reconfiguration procedure."
                    )

    def get_state(self) -> dict:
        rows = self.storage.query(
            "SELECT * FROM pbft_state WHERE singleton = 1"
        )
        if not rows:
            raise PBFTRepositoryError("PBFT state row is missing.")
        return rows[0]

    def append_verified_message(self, message: Any) -> bool:
        """Authenticate, validate and atomically persist one signed replica message.

        VIEW-CHANGE messages additionally acquire a durable per-replica,
        per-target-view vote lock. Exact retransmissions are idempotent;
        conflicting votes are rejected.
        """
        try:
            if hasattr(message, "model_dump"):
                message_dict = message.model_dump(mode="json")
            elif isinstance(message, dict):
                message_dict = dict(message)
            else:
                raise PBFTRepositoryError(
                    "Message must be a dictionary or model."
                )

            envelope = validate_pbft_message(message_dict)

        except Exception as exc:
            raise PBFTRepositoryError(
                f"PBFT message validation failed: {exc}"
            ) from exc

        try:
            member = self.membership.get(envelope.sender)
        except PBFTMembershipError as exc:
            raise PBFTIdentityMismatch(
                f"Message sender {envelope.sender!r} is not in trusted membership."
            ) from exc

        if envelope.algorithm != member.algorithm:
            raise PBFTIdentityMismatch(
                "Message authentication algorithm does not match "
                "the sender's registered membership identity."
            )

        if not verify_pbft_message(message_dict, member.identity):
            raise PBFTIdentityMismatch(
                "PBFT message signature verification failed."
            )

        try:
            message_type = PBFTMessageType(envelope.type)
            payload = payload_for_message(message_type, envelope.payload)
        except Exception as exc:
            raise PBFTRepositoryError(
                f"PBFT payload validation failed: {exc}"
            ) from exc

        epoch = payload["membership_epoch"]
        if epoch != self.membership_epoch:
            raise PBFTIdentityMismatch(
                f"Message epoch {epoch} does not match local epoch "
                f"{self.membership_epoch}."
            )

        if message_type == PBFTMessageType.VIEW_CHANGE:
            try:
                verify_view_change_message(
                    message_dict,
                    self.membership,
                    expected_new_view=payload["new_view"],
                )
            except Exception as exc:
                raise PBFTRepositoryError(
                    f"VIEW-CHANGE semantic verification failed: {exc}"
                ) from exc

            view_number = payload["new_view"]
        else:
            view_number = payload.get("view")

        sequence_number = payload.get("sequence")
        request_digest = payload.get(
            "request_digest",
            payload.get("state_digest"),
        )

        encoded = canonical_json(message_dict)
        message_hash = hashlib.sha256(encoded).hexdigest()
        message_json = encoded.decode("utf-8")

        with self.storage.transaction() as conn:
            if message_type == PBFTMessageType.VIEW_CHANGE:
                target_view = payload["new_view"]
                payload_digest = hashlib.sha256(
                    canonical_json(payload)
                ).hexdigest()

                existing = conn.execute(
                    """
                    SELECT payload_digest, message_hash
                    FROM pbft_view_change_votes
                    WHERE replica_id = ?
                      AND membership_epoch = ?
                      AND target_view = ?
                    """,
                    (envelope.sender, epoch, target_view),
                ).fetchone()

                if existing is not None:
                    if existing["payload_digest"] != payload_digest:
                        raise PBFTViewChangeConflict(
                            f"Replica {envelope.sender!r} already issued "
                            f"a different VIEW-CHANGE for view {target_view}."
                        )

                    stored = conn.execute(
                        """
                        SELECT message_json
                        FROM pbft_messages
                        WHERE message_hash = ?
                        """,
                        (existing["message_hash"],),
                    ).fetchone()

                    if stored is None:
                        raise PBFTRepositoryError(
                            "Recorded VIEW-CHANGE vote has no "
                            "corresponding persisted signed message."
                        )

                    return False

                conn.execute(
                    """
                    INSERT INTO pbft_view_change_votes (
                        replica_id, membership_epoch, target_view,
                        message_hash, payload_digest, created_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        envelope.sender,
                        epoch,
                        target_view,
                        message_hash,
                        payload_digest,
                        time.time(),
                    ),
                )

            cursor = conn.execute(
                """
                INSERT OR IGNORE INTO pbft_messages (
                    message_hash, message_type, sender,
                    membership_epoch, view_number, sequence_number,
                    request_digest, message_json, received_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    message_hash,
                    envelope.type,
                    envelope.sender,
                    epoch,
                    view_number,
                    sequence_number,
                    request_digest,
                    message_json,
                    time.time(),
                ),
            )

            return cursor.rowcount == 1

    def record_pre_prepare(self, message: Any) -> dict:
        """Atomically persist a primary proposal, its local vote and its slot."""
        if hasattr(message, "model_dump"):
            message_dict = message.model_dump(mode="json")
        elif isinstance(message, dict):
            message_dict = dict(message)
        else:
            raise PBFTRepositoryError(
                "PRE-PREPARE must be a dictionary or model."
            )

        try:
            envelope = validate_pbft_message(message_dict)

            if envelope.type != PBFTMessageType.PRE_PREPARE.value:
                raise PBFTRepositoryError("Expected a PRE-PREPARE message.")

            payload = payload_for_message(
                PBFTMessageType.PRE_PREPARE,
                envelope.payload,
            )
        except Exception as exc:
            if isinstance(exc, PBFTRepositoryError):
                raise
            raise PBFTRepositoryError(
                f"PRE-PREPARE validation failed: {exc}"
            ) from exc

        if envelope.sender != self.replica_id:
            raise PBFTIdentityMismatch(
                "A local PRE-PREPARE must be signed by this replica."
            )

        try:
            member = self.membership.get(envelope.sender)
            primary = self.membership.primary_for_view(payload["view"])
        except PBFTMembershipError as exc:
            raise PBFTIdentityMismatch(
                "PRE-PREPARE sender is absent from trusted membership."
            ) from exc

        if primary.identity.replica_id != self.replica_id:
            raise PBFTIdentityMismatch(
                "Only the designated primary may record a PRE-PREPARE."
            )

        if envelope.algorithm != member.algorithm:
            raise PBFTIdentityMismatch(
                "PRE-PREPARE authentication algorithm does not match membership."
            )

        if not verify_pbft_message(message_dict, member.identity):
            raise PBFTIdentityMismatch(
                "PRE-PREPARE signature verification failed."
            )

        epoch = payload["membership_epoch"]
        view = payload["view"]
        sequence = payload["sequence"]
        digest = payload["request_digest"]
        request = payload.get("request")
        is_no_op = payload.get("no_op") is True

        if epoch != self.membership_epoch:
            raise PBFTIdentityMismatch(
                "PRE-PREPARE membership epoch does not match the repository."
            )

        if is_no_op or request is None:
            raise PBFTRepositoryError(
                "This method accepts client requests, not no-op proposals."
            )

        request_json = canonical_json(request).decode("utf-8")
        encoded = canonical_json(message_dict)
        message_hash = hashlib.sha256(encoded).hexdigest()
        message_json = encoded.decode("utf-8")
        now = time.time()

        with self.storage.transaction() as conn:
            state = conn.execute(
                "SELECT * FROM pbft_state WHERE singleton = 1"
            ).fetchone()

            if state is None:
                raise PBFTRepositoryError("PBFT state row is missing.")

            if view != state["current_view"]:
                raise PBFTRepositoryError(
                    "PRE-PREPARE view does not match the current local view."
                )

            if sequence != state["next_sequence"]:
                raise PBFTRepositoryError(
                    f"Expected sequence {state['next_sequence']}, "
                    f"received {sequence}."
                )

            if sequence <= state["last_executed"]:
                raise PBFTRepositoryError(
                    "PRE-PREPARE sequence has already been executed."
                )

            existing_request = conn.execute(
                """
                SELECT request_digest, request_json
                FROM pbft_requests
                WHERE client_id = ? AND request_id = ?
                """,
                (request["client_id"], request["request_id"]),
            ).fetchone()

            if existing_request is not None:
                if existing_request["request_digest"] != digest:
                    raise PBFTLocalVoteConflict(
                        "A client reused a request ID with different content."
                    )

                if existing_request["request_json"] != request_json:
                    raise PBFTLocalVoteConflict(
                        "Stored client request content conflicts with this proposal."
                    )

                raise PBFTDuplicateClientRequest(
                    "This client request ID has already been ordered."
                )

            existing_slot = conn.execute(
                """
                SELECT request_digest
                FROM pbft_slots
                WHERE view_number = ? AND sequence_number = ?
                """,
                (view, sequence),
            ).fetchone()

            if existing_slot is not None:
                raise PBFTLocalVoteConflict(
                    "A PRE-PREPARE slot already exists for this view and sequence."
                )

            existing_vote = conn.execute(
                """
                SELECT request_digest
                FROM pbft_local_votes
                WHERE replica_id = ?
                  AND membership_epoch = ?
                  AND view_number = ?
                  AND sequence_number = ?
                  AND message_type = ?
                """,
                (
                    self.replica_id,
                    epoch,
                    view,
                    sequence,
                    PBFTMessageType.PRE_PREPARE.value,
                ),
            ).fetchone()

            if existing_vote is not None:
                if existing_vote["request_digest"] != digest:
                    raise PBFTLocalVoteConflict(
                        "This replica already voted for a different "
                        "PRE-PREPARE digest in this slot."
                    )

                raise PBFTRepositoryError(
                    "A PRE-PREPARE vote exists without its corresponding "
                    "proposal slot. Manual state repair is not permitted."
                )

            conn.execute(
                """
                INSERT INTO pbft_local_votes (
                    replica_id, membership_epoch, view_number,
                    sequence_number, message_type, request_digest,
                    message_hash, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    self.replica_id,
                    epoch,
                    view,
                    sequence,
                    PBFTMessageType.PRE_PREPARE.value,
                    digest,
                    message_hash,
                    now,
                ),
            )

            conn.execute(
                """
                INSERT INTO pbft_messages (
                    message_hash, message_type, sender,
                    membership_epoch, view_number, sequence_number,
                    request_digest, message_json, received_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    message_hash,
                    PBFTMessageType.PRE_PREPARE.value,
                    envelope.sender,
                    epoch,
                    view,
                    sequence,
                    digest,
                    message_json,
                    now,
                ),
            )

            conn.execute(
                """
                INSERT INTO pbft_requests (
                    client_id, request_id, request_digest,
                    request_json, status, sequence_number,
                    first_seen_at
                )
                VALUES (?, ?, ?, ?, 'ORDERED', ?, ?)
                """,
                (
                    request["client_id"],
                    request["request_id"],
                    digest,
                    request_json,
                    sequence,
                    now,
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
                (
                    view,
                    sequence,
                    digest,
                    message_json,
                ),
            )

            conn.execute(
                """
                UPDATE pbft_state
                SET next_sequence = ?
                WHERE singleton = 1
                """,
                (sequence + 1,),
            )

        return message_dict
    def record_local_vote(self, message: Any) -> dict:
        """Atomically persist a local vote and its signed message.

        A replica may produce only one digest per message type and slot
        within a membership epoch and view. Repeated requests for the
        same vote return the original signed message.
        """
        if hasattr(message, "model_dump"):
            message_dict = message.model_dump(mode="json")
        elif isinstance(message, dict):
            message_dict = dict(message)
        else:
            raise PBFTRepositoryError(
                "Local vote must be a dictionary or model."
            )

        try:
            envelope = validate_pbft_message(message_dict)
            message_type = PBFTMessageType(envelope.type)
            payload = payload_for_message(
                message_type,
                envelope.payload,
            )
        except Exception as exc:
            raise PBFTRepositoryError(
                f"Local vote validation failed: {exc}"
            ) from exc

        if envelope.sender != self.replica_id:
            raise PBFTIdentityMismatch(
                "A local vote must be signed by this repository's replica."
            )

        if message_type not in {
            PBFTMessageType.PRE_PREPARE,
            PBFTMessageType.PREPARE,
            PBFTMessageType.COMMIT,
        }:
            raise PBFTRepositoryError(
                "Only PRE-PREPARE, PREPARE and COMMIT can be recorded "
                "as local votes."
            )

        try:
            member = self.membership.get(envelope.sender)
        except PBFTMembershipError as exc:
            raise PBFTIdentityMismatch(
                "Local replica is absent from trusted membership."
            ) from exc

        if envelope.algorithm != member.algorithm:
            raise PBFTIdentityMismatch(
                "Local vote authentication algorithm does not match membership."
            )

        if not verify_pbft_message(message_dict, member.identity):
            raise PBFTIdentityMismatch(
                "Local vote signature verification failed."
            )

        epoch = payload["membership_epoch"]
        if epoch != self.membership_epoch:
            raise PBFTIdentityMismatch(
                "Local vote membership epoch does not match the repository."
            )

        view = payload["view"]
        sequence = payload["sequence"]
        digest = payload["request_digest"]

        encoded = canonical_json(message_dict)
        message_hash = hashlib.sha256(encoded).hexdigest()
        message_json = encoded.decode("utf-8")

        # BEGIN IMMEDIATE serializes competing local vote attempts.
        # Both the vote lock and message are committed or rolled back
        # together. Nothing is returned for broadcast before COMMIT.
        with self.storage.transaction() as conn:
            existing = conn.execute(
                """
                SELECT request_digest, message_hash
                FROM pbft_local_votes
                WHERE replica_id = ?
                  AND membership_epoch = ?
                  AND view_number = ?
                  AND sequence_number = ?
                  AND message_type = ?
                """,
                (
                    self.replica_id,
                    epoch,
                    view,
                    sequence,
                    message_type.value,
                ),
            ).fetchone()

            if existing is not None:
                if existing["request_digest"] != digest:
                    raise PBFTLocalVoteConflict(
                        f"Replica {self.replica_id!r} already voted for "
                        f"a different digest in {message_type.value}, "
                        f"view {view}, sequence {sequence}."
                    )

                stored = conn.execute(
                    """
                    SELECT message_json
                    FROM pbft_messages
                    WHERE message_hash = ?
                    """,
                    (existing["message_hash"],),
                ).fetchone()

                if stored is None:
                    raise PBFTRepositoryError(
                        "Recorded local vote has no corresponding message."
                    )

                return json.loads(stored["message_json"])

            state = conn.execute(
                """
                SELECT current_view, low_watermark, high_watermark
                FROM pbft_state
                WHERE singleton = 1
                """
            ).fetchone()

            if state is None:
                raise PBFTRepositoryError("PBFT state row is missing.")

            if view != state["current_view"]:
                raise PBFTRepositoryError(
                    "Cannot persist a new local vote outside the current view."
                )

            if sequence <= state["low_watermark"]:
                raise PBFTRepositoryError(
                    "Cannot persist a local vote at or below the low watermark."
                )

            if sequence > state["high_watermark"]:
                raise PBFTRepositoryError(
                    "Cannot persist a local vote above the high watermark."
                )

            conn.execute(
                """
                INSERT INTO pbft_local_votes (
                    replica_id, membership_epoch, view_number,
                    sequence_number, message_type, request_digest,
                    message_hash, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    self.replica_id,
                    epoch,
                    view,
                    sequence,
                    message_type.value,
                    digest,
                    message_hash,
                    time.time(),
                ),
            )

            conn.execute(
                """
                INSERT OR IGNORE INTO pbft_messages (
                    message_hash, message_type, sender,
                    membership_epoch, view_number, sequence_number,
                    request_digest, message_json, received_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    message_hash,
                    envelope.type,
                    envelope.sender,
                    epoch,
                    view,
                    sequence,
                    digest,
                    message_json,
                    time.time(),
                ),
            )

            return json.loads(message_json)

    def get_messages(
        self,
        view: int | None = None,
        sequence: int | None = None,
        message_type: str | None = None,
    ) -> list[dict]:
        """Return stored messages, optionally filtered by protocol slot."""
        clauses = []
        params: list[Any] = []

        if view is not None:
            clauses.append("view_number = ?")
            params.append(view)
        if sequence is not None:
            clauses.append("sequence_number = ?")
            params.append(sequence)
        if message_type is not None:
            clauses.append("message_type = ?")
            params.append(message_type)

        where = " WHERE " + " AND ".join(clauses) if clauses else ""

        return self.storage.query(
            """
            SELECT message_hash, message_type, sender,
                   membership_epoch, view_number, sequence_number,
                   request_digest, message_json, received_at
            FROM pbft_messages
            """
            + where
            + """
            ORDER BY received_at ASC, message_hash ASC
            """,
            tuple(params),
        )

    def get_message_count(self) -> int:
        rows = self.storage.query(
            "SELECT COUNT(*) AS count FROM pbft_messages"
        )
        return int(rows[0]["count"])

    def advance_protocol_state(
        self,
        *,
        current_view: int | None = None,
        next_sequence: int | None = None,
        low_watermark: int | None = None,
        high_watermark: int | None = None,
        last_executed: int | None = None,
    ) -> dict:
        """Atomically validate and advance monotonic protocol counters."""
        proposed = {
            "current_view": current_view,
            "next_sequence": next_sequence,
            "low_watermark": low_watermark,
            "high_watermark": high_watermark,
            "last_executed": last_executed,
        }

        with self.storage.transaction() as conn:
            current_row = conn.execute(
                "SELECT * FROM pbft_state WHERE singleton = 1"
            ).fetchone()

            if current_row is None:
                raise PBFTRepositoryError("PBFT state row is missing.")

            current = dict(current_row)

            for field, value in proposed.items():
                if value is None:
                    continue
                if not isinstance(value, int) or isinstance(value, bool):
                    raise ValueError(f"{field} must be an integer")
                if value < current[field]:
                    raise PBFTStateRegression(
                        f"{field} cannot decrease from "
                        f"{current[field]} to {value}."
                    )

            new_low = (
                low_watermark
                if low_watermark is not None
                else current["low_watermark"]
            )
            new_high = (
                high_watermark
                if high_watermark is not None
                else current["high_watermark"]
            )

            if new_high <= new_low:
                raise ValueError(
                    "high_watermark must be greater than low_watermark"
                )

            # The low watermark may advance only to a locally stable,
            # certificate-verified checkpoint.
            if new_low > current["low_watermark"]:
                checkpoint_row = conn.execute(
                    """
                    SELECT sequence_number, state_digest
                    FROM pbft_checkpoints
                    WHERE sequence_number = ?
                    """,
                    (new_low,),
                ).fetchone()

                if checkpoint_row is None:
                    raise PBFTRepositoryError(
                        "Low watermark can advance only to a locally "
                        "persisted stable checkpoint."
                    )

                self._require_local_stable_checkpoint(
                    conn,
                    {
                        "sequence": checkpoint_row["sequence_number"],
                        "state_digest": checkpoint_row["state_digest"],
                    },
                )

            assignments = []
            values = []

            for field, value in proposed.items():
                if value is not None:
                    assignments.append(f"{field} = ?")
                    values.append(value)

            if assignments:
                conn.execute(
                    "UPDATE pbft_state SET "
                    + ", ".join(assignments)
                    + " WHERE singleton = 1",
                    tuple(values),
                )

            updated = conn.execute(
                "SELECT * FROM pbft_state WHERE singleton = 1"
            ).fetchone()

            return dict(updated)

    def _require_local_stable_checkpoint(
        self,
        conn,
        checkpoint: dict,
    ) -> None:
        """Require a checkpoint to be part of this replica's durable state."""
        sequence = checkpoint["sequence"]
        state_digest = checkpoint["state_digest"]

        # Genesis is established by the trusted membership configuration.
        if sequence == 0:
            if state_digest != self.membership.genesis_digest:
                raise PBFTRepositoryError(
                    "Genesis checkpoint is not locally persisted and stable."
                )

            state = conn.execute(
                """
                SELECT last_executed
                FROM pbft_state
                WHERE singleton = 1
                """
            ).fetchone()

            if state is None or state["last_executed"] != 0:
                raise PBFTRepositoryError(
                    "Genesis checkpoint cannot be used after local execution "
                    "has advanced; a locally persisted stable checkpoint is required."
                )
            return

        row = conn.execute(
            """
            SELECT sequence_number, state_digest,
                   certificate_json, stable
            FROM pbft_checkpoints
            WHERE sequence_number = ?
            """,
            (sequence,),
        ).fetchone()

        if (
            row is None
            or row["stable"] != 1
            or row["state_digest"] != state_digest
            or not row["certificate_json"]
        ):
            raise PBFTRepositoryError(
                "Checkpoint is not locally persisted and stable."
            )

        state = conn.execute(
            """
            SELECT last_executed
            FROM pbft_state
            WHERE singleton = 1
            """
        ).fetchone()

        if state is None or state["last_executed"] < sequence:
            raise PBFTRepositoryError(
                "Checkpoint is not locally persisted and stable: "
                "local execution has not reached its sequence."
            )

        try:
            certificate = json.loads(row["certificate_json"])

            if not verify_checkpoint_certificate(
                certificate,
                self.membership,
            ):
                raise ValueError("Checkpoint certificate verification returned false.")

            if (
                certificate["sequence"] != sequence
                or certificate["state_digest"] != state_digest
                or certificate["membership_epoch"] != self.membership_epoch
            ):
                raise ValueError("Stored checkpoint certificate does not match its row.")

        except Exception as exc:
            raise PBFTRepositoryError(
                "Checkpoint is not locally persisted and stable: "
                f"stored certificate verification failed: {exc}"
            ) from exc

    def get_latest_stable_checkpoint_certificate(self) -> dict:
        """Return the latest locally stable and verifiable checkpoint."""
        state = self.get_state()

        rows = self.storage.query(
            """
            SELECT sequence_number, state_digest,
                   certificate_json, stable
            FROM pbft_checkpoints
            WHERE stable = 1
            ORDER BY sequence_number DESC
            LIMIT 1
            """
        )

        if not rows:
            if state["last_executed"] != 0:
                raise PBFTRepositoryError(
                    "Executed history has no locally stable checkpoint."
                )

            genesis = {
                "membership_epoch": self.membership_epoch,
                "sequence": 0,
                "state_digest": self.membership.genesis_digest,
                "checkpoint_messages": [],
            }

            if not verify_checkpoint_certificate(genesis, self.membership):
                raise PBFTRepositoryError(
                    "Trusted genesis checkpoint verification failed."
                )

            return genesis

        row = rows[0]

        if not row["certificate_json"]:
            raise PBFTRepositoryError(
                "Latest stable checkpoint has no persisted certificate."
            )

        checkpoint = {
            "sequence": row["sequence_number"],
            "state_digest": row["state_digest"],
        }

        try:
            with self.storage.transaction() as conn:
                self._require_local_stable_checkpoint(conn, checkpoint)

                certificate = json.loads(row["certificate_json"])

                snapshot = self.build_checkpoint_snapshot(
                    row["sequence_number"]
                )
                expected_digest = self.checkpoint_snapshot_digest(snapshot)

                if expected_digest != row["state_digest"]:
                    raise PBFTRepositoryError(
                        "Latest stable checkpoint does not match "
                        "the local executed snapshot."
                    )

                if not verify_checkpoint_certificate(
                    certificate,
                    self.membership,
                ):
                    raise PBFTRepositoryError(
                        "Latest stable checkpoint certificate is invalid."
                    )

                return certificate

        except PBFTRepositoryError:
            raise
        except Exception as exc:
            raise PBFTRepositoryError(
                f"Could not verify latest stable checkpoint: {exc}"
            ) from exc

    def record_local_view_change(self, message: Any) -> dict:
        """Atomically persist one local VIEW-CHANGE per target view."""
        if hasattr(message, "model_dump"):
            message_dict = message.model_dump(mode="json")
        elif isinstance(message, dict):
            message_dict = dict(message)
        else:
            raise PBFTRepositoryError("Local VIEW-CHANGE must be a dictionary or model.")

        try:
            envelope = validate_pbft_message(message_dict)
            if envelope.type != PBFTMessageType.VIEW_CHANGE.value:
                raise PBFTRepositoryError("Expected a VIEW-CHANGE message.")
            payload = payload_for_message(PBFTMessageType.VIEW_CHANGE, envelope.payload)
        except Exception as exc:
            if isinstance(exc, PBFTRepositoryError):
                raise
            raise PBFTRepositoryError(f"Local VIEW-CHANGE validation failed: {exc}") from exc

        if envelope.sender != self.replica_id:
            raise PBFTIdentityMismatch("A local VIEW-CHANGE must be signed by this replica.")

        try:
            member = self.membership.get(envelope.sender)
        except PBFTMembershipError as exc:
            raise PBFTIdentityMismatch("Local replica is absent from trusted membership.") from exc

        if envelope.algorithm != member.algorithm:
            raise PBFTIdentityMismatch("Local VIEW-CHANGE authentication algorithm does not match membership.")

        if not verify_pbft_message(message_dict, member.identity):
            raise PBFTIdentityMismatch("Local VIEW-CHANGE signature verification failed.")

        epoch = payload["membership_epoch"]
        if epoch != self.membership_epoch:
            raise PBFTIdentityMismatch("Local VIEW-CHANGE membership epoch does not match the repository.")

        try:
            verify_view_change_message(
                message_dict,
                self.membership,
                expected_new_view=payload["new_view"],
            )
        except Exception as exc:
            raise PBFTRepositoryError(
                f"Local VIEW-CHANGE semantic verification failed: {exc}"
            ) from exc

        target_view = payload["new_view"]
        encoded = canonical_json(message_dict)
        message_hash = hashlib.sha256(encoded).hexdigest()
        message_json = encoded.decode("utf-8")
        payload_digest = hashlib.sha256(canonical_json(payload)).hexdigest()

        with self.storage.transaction() as conn:
            self._require_local_stable_checkpoint(
                conn,
                payload["stable_checkpoint"],
            )
            existing = conn.execute(
                """
                SELECT payload_digest, message_hash
                FROM pbft_view_change_votes
                WHERE replica_id = ?
                  AND membership_epoch = ?
                  AND target_view = ?
                """,
                (self.replica_id, epoch, target_view),
            ).fetchone()

            if existing is not None:
                if existing["payload_digest"] != payload_digest:
                    raise PBFTViewChangeConflict(
                        f"Replica {self.replica_id!r} already issued a different VIEW-CHANGE for view {target_view}."
                    )

                stored = conn.execute(
                    "SELECT message_json FROM pbft_messages WHERE message_hash = ?",
                    (existing["message_hash"],),
                ).fetchone()

                if stored is None:
                    raise PBFTRepositoryError("Recorded VIEW-CHANGE has no corresponding persisted signed message.")

                return json.loads(stored["message_json"])

            conn.execute(
                """
                INSERT INTO pbft_view_change_votes (
                    replica_id, membership_epoch, target_view,
                    message_hash, payload_digest, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (self.replica_id, epoch, target_view, message_hash, payload_digest, time.time()),
            )

            conn.execute(
                """
                INSERT INTO pbft_messages (
                    message_hash, message_type, sender,
                    membership_epoch, view_number, sequence_number,
                    request_digest, message_json, received_at
                )
                VALUES (?, ?, ?, ?, ?, NULL, NULL, ?, ?)
                """,
                (message_hash, envelope.type, envelope.sender, epoch, target_view, message_json, time.time()),
            )

            return json.loads(message_json)

    def get_view_change_messages(self, target_view: int) -> list[dict]:
        """Return authenticated VIEW-CHANGE messages for a target view."""
        if isinstance(target_view, bool) or not isinstance(target_view, int) or target_view < 1:
            raise ValueError("target_view must be a positive integer")

        rows = self.storage.query(
            """
            SELECT message_json
            FROM pbft_messages
            WHERE membership_epoch = ?
              AND message_type = ?
              AND view_number = ?
            ORDER BY sender ASC, message_hash ASC
            """,
            (self.membership_epoch, PBFTMessageType.VIEW_CHANGE.value, target_view),
        )

        messages = [json.loads(row["message_json"]) for row in rows]

        for message in messages:
            try:
                verify_view_change_message(
                    message,
                    self.membership,
                    expected_new_view=target_view,
                )
            except Exception as exc:
                raise PBFTRepositoryError(
                    "Persisted VIEW-CHANGE failed semantic verification: "
                    f"{exc}"
                ) from exc

        return messages



    def accept_new_view(self, message: Any) -> dict:
        """Verify, persist and atomically install an accepted NEW-VIEW."""
        if hasattr(message, "model_dump"):
            message_dict = message.model_dump(mode="json")
        elif isinstance(message, dict):
            message_dict = dict(message)
        else:
            raise PBFTRepositoryError(
                "NEW-VIEW must be a dictionary or model."
            )

        try:
            envelope = validate_pbft_message(message_dict)

            if envelope.type != PBFTMessageType.NEW_VIEW.value:
                raise PBFTRepositoryError("Expected a NEW-VIEW message.")

            payload = payload_for_message(
                PBFTMessageType.NEW_VIEW,
                envelope.payload,
            )
        except Exception as exc:
            if isinstance(exc, PBFTRepositoryError):
                raise
            raise PBFTRepositoryError(
                f"NEW-VIEW validation failed: {exc}"
            ) from exc

        epoch = payload["membership_epoch"]
        view = payload["view"]

        if epoch != self.membership_epoch:
            raise PBFTIdentityMismatch(
                "NEW-VIEW membership epoch does not match the repository."
            )

        try:
            primary = self.membership.primary_for_view(view)
            member = self.membership.get(envelope.sender)
        except PBFTMembershipError as exc:
            raise PBFTIdentityMismatch(
                "NEW-VIEW sender is absent from trusted membership."
            ) from exc

        if envelope.sender != primary.identity.replica_id:
            raise PBFTIdentityMismatch(
                "NEW-VIEW was not signed by the deterministic primary."
            )

        if envelope.algorithm != member.algorithm:
            raise PBFTIdentityMismatch(
                "NEW-VIEW authentication algorithm does not match membership."
            )

        if not verify_pbft_message(message_dict, member.identity):
            raise PBFTIdentityMismatch(
                "NEW-VIEW primary signature verification failed."
            )

        try:
            selected_checkpoint = select_new_view_stable_checkpoint(
                message_dict,
                self.membership,
            )
        except Exception as exc:
            raise PBFTRepositoryError(
                f"NEW-VIEW certificate semantic verification failed: {exc}"
            ) from exc

        # Independently validate every PRE-PREPARE before installation.
        # The certificate verifier also checks their sequence safety.
        verified_pre_prepares = []

        for raw_pre_prepare in payload["pre_prepares"]:
            try:
                pp_envelope = validate_pbft_message(raw_pre_prepare)

                if pp_envelope.type != PBFTMessageType.PRE_PREPARE.value:
                    raise PBFTRepositoryError(
                        "NEW-VIEW contains a non-PRE-PREPARE proposal."
                    )

                pp_payload = payload_for_message(
                    PBFTMessageType.PRE_PREPARE,
                    pp_envelope.payload,
                )

                if pp_payload["membership_epoch"] != epoch:
                    raise PBFTRepositoryError(
                        "Installed PRE-PREPARE has an incorrect membership epoch."
                    )

                if pp_payload["view"] != view:
                    raise PBFTRepositoryError(
                        "Installed PRE-PREPARE belongs to another view."
                    )

                if pp_envelope.sender != primary.identity.replica_id:
                    raise PBFTIdentityMismatch(
                        "Installed PRE-PREPARE was not signed by the new primary."
                    )

                pp_member = self.membership.get(pp_envelope.sender)

                if pp_envelope.algorithm != pp_member.algorithm:
                    raise PBFTIdentityMismatch(
                        "PRE-PREPARE authentication algorithm does not match membership."
                    )

                if not verify_pbft_message(
                    raw_pre_prepare,
                    pp_member.identity,
                ):
                    raise PBFTIdentityMismatch(
                        "PRE-PREPARE signature verification failed."
                    )

                verified_pre_prepares.append(
                    (dict(raw_pre_prepare), pp_payload)
                )

            except Exception as exc:
                if isinstance(exc, PBFTRepositoryError):
                    raise
                raise PBFTRepositoryError(
                    f"NEW-VIEW PRE-PREPARE validation failed: {exc}"
                ) from exc

        encoded = canonical_json(message_dict)
        message_hash = hashlib.sha256(encoded).hexdigest()
        message_json = encoded.decode("utf-8")
        now = time.time()

        with self.storage.transaction() as conn:
            state = conn.execute(
                "SELECT * FROM pbft_state WHERE singleton = 1"
            ).fetchone()

            if state is None:
                raise PBFTRepositoryError("PBFT state row is missing.")

            existing = conn.execute(
                """
                SELECT primary_replica_id, message_hash, message_json
                FROM pbft_new_views
                WHERE membership_epoch = ? AND view_number = ?
                """,
                (epoch, view),
            ).fetchone()

            if existing is not None:
                stored_json = existing["message_json"]
                stored_hash = hashlib.sha256(
                    canonical_json(json.loads(stored_json))
                ).hexdigest()

                if stored_hash != existing["message_hash"]:
                    raise PBFTRepositoryError(
                        "Persisted NEW-VIEW certificate hash is inconsistent."
                    )

                if existing["message_hash"] != message_hash:
                    raise PBFTNewViewConflict(
                        f"A different NEW-VIEW certificate is already "
                        f"accepted for view {view}."
                    )

                if existing["primary_replica_id"] != envelope.sender:
                    raise PBFTRepositoryError(
                        "Persisted NEW-VIEW primary does not match its sender."
                    )

                stored_message = json.loads(stored_json)

                if not verify_pbft_message(
                    stored_message,
                    member.identity,
                ):
                    raise PBFTRepositoryError(
                        "Persisted NEW-VIEW signature verification failed."
                    )

                try:
                    verify_new_view_message(
                        stored_message,
                        self.membership,
                    )
                except Exception as exc:
                    raise PBFTRepositoryError(
                        f"Persisted NEW-VIEW certificate verification failed: {exc}"
                    ) from exc

                return stored_message

            else:
                self._require_local_stable_checkpoint(
                    conn,
                    selected_checkpoint,
                )

                if view < state["current_view"]:
                    raise PBFTStateRegression(
                        f"Cannot accept stale view {view}; "
                        f"current view is {state['current_view']}."
                    )

                conn.execute(
                    """
                    INSERT INTO pbft_new_views (
                        membership_epoch, view_number,
                        primary_replica_id, message_hash,
                        message_json, accepted_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        epoch,
                        view,
                        envelope.sender,
                        message_hash,
                        message_json,
                        now,
                    ),
                )

                conn.execute(
                    """
                    INSERT OR IGNORE INTO pbft_messages (
                        message_hash, message_type, sender,
                        membership_epoch, view_number, sequence_number,
                        request_digest, message_json, received_at
                    )
                    VALUES (?, ?, ?, ?, ?, NULL, NULL, ?, ?)
                    """,
                    (
                        message_hash,
                        envelope.type,
                        envelope.sender,
                        epoch,
                        view,
                        message_json,
                        now,
                    ),
                )

            # Install every verified PRE-PREPARE in this same transaction.
            # A conflict at any point rolls back the entire NEW-VIEW install.
            next_sequence = state["next_sequence"]

            for pp_message, pp_payload in verified_pre_prepares:
                sequence = pp_payload["sequence"]
                digest = pp_payload["request_digest"]
                request = pp_payload.get("request")
                is_no_op = pp_payload.get("no_op") is True

                if sequence <= state["last_executed"]:
                    raise PBFTRepositoryError(
                        "NEW-VIEW attempts to reinstall an already executed sequence."
                    )

                if (request is None) == (not is_no_op):
                    raise PBFTRepositoryError(
                        "PRE-PREPARE must contain exactly one request or no-op."
                    )

                pp_json = canonical_json(pp_message).decode("utf-8")

                existing_slot = conn.execute(
                    """
                    SELECT request_digest, pre_prepare_json
                    FROM pbft_slots
                    WHERE view_number = ? AND sequence_number = ?
                    """,
                    (view, sequence),
                ).fetchone()

                if existing_slot is not None:
                    if (
                        existing_slot["request_digest"] != digest
                        or existing_slot["pre_prepare_json"] != pp_json
                    ):
                        raise PBFTNewViewConflict(
                            "NEW-VIEW conflicts with an existing PRE-PREPARE slot."
                        )

                if not is_no_op:
                    request_json = canonical_json(request).decode("utf-8")

                    prior_request = conn.execute(
                        """
                        SELECT request_digest, request_json,
                               sequence_number, status
                        FROM pbft_requests
                        WHERE client_id = ? AND request_id = ?
                        """,
                        (request["client_id"], request["request_id"]),
                    ).fetchone()

                    if prior_request is not None:
                        if prior_request["request_digest"] != digest:
                            raise PBFTNewViewConflict(
                                "A client reused a request ID with different content."
                            )

                        if prior_request["request_json"] != request_json:
                            raise PBFTNewViewConflict(
                                "Stored request content conflicts with NEW-VIEW."
                            )

                        prior_sequence = prior_request["sequence_number"]

                        if (
                            prior_sequence is not None
                            and prior_sequence != sequence
                        ):
                            raise PBFTNewViewConflict(
                                "The same client request is assigned to "
                                "conflicting sequence numbers."
                            )

                        if prior_request["status"] == "EXECUTED":
                            raise PBFTRepositoryError(
                                "NEW-VIEW attempts to reorder an executed request."
                            )

                        conn.execute(
                            """
                            UPDATE pbft_requests
                            SET status = 'ORDERED',
                                sequence_number = ?
                            WHERE client_id = ? AND request_id = ?
                            """,
                            (
                                sequence,
                                request["client_id"],
                                request["request_id"],
                            ),
                        )

                    else:
                        conn.execute(
                            """
                            INSERT INTO pbft_requests (
                                client_id, request_id, request_digest,
                                request_json, status, sequence_number,
                                first_seen_at
                            )
                            VALUES (?, ?, ?, ?, 'ORDERED', ?, ?)
                            """,
                            (
                                request["client_id"],
                                request["request_id"],
                                digest,
                                request_json,
                                sequence,
                                now,
                            ),
                        )

                if existing_slot is None:
                    conn.execute(
                        """
                        INSERT INTO pbft_slots (
                            view_number, sequence_number, request_digest,
                            pre_prepare_json, prepared, committed, executed
                        )
                        VALUES (?, ?, ?, ?, 0, 0, 0)
                        """,
                        (
                            view,
                            sequence,
                            digest,
                            pp_json,
                        ),
                    )

                # Keep the signed proposal in the durable message log too.
                pp_encoded = canonical_json(pp_message)
                pp_hash = hashlib.sha256(pp_encoded).hexdigest()

                conn.execute(
                    """
                    INSERT OR IGNORE INTO pbft_messages (
                        message_hash, message_type, sender,
                        membership_epoch, view_number, sequence_number,
                        request_digest, message_json, received_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        pp_hash,
                        PBFTMessageType.PRE_PREPARE.value,
                        primary.identity.replica_id,
                        epoch,
                        view,
                        sequence,
                        digest,
                        pp_encoded.decode("utf-8"),
                        now,
                    ),
                )

                next_sequence = max(next_sequence, sequence + 1)

            conn.execute(
                """
                UPDATE pbft_state
                SET current_view = MAX(current_view, ?),
                    next_sequence = MAX(next_sequence, ?)
                WHERE singleton = 1
                """,
                (view, next_sequence),
            )

        return message_dict


    def _verify_installed_new_view_pre_prepares(
        self,
        conn,
        payload: dict,
    ) -> None:
        """Verify that every accepted NEW-VIEW proposal remains durably installed."""
        for raw_pre_prepare in payload["pre_prepares"]:
            try:
                envelope = validate_pbft_message(raw_pre_prepare)

                if envelope.type != PBFTMessageType.PRE_PREPARE.value:
                    raise PBFTRepositoryError(
                        "Persisted NEW-VIEW contains a non-PRE-PREPARE proposal."
                    )

                pp_payload = payload_for_message(
                    PBFTMessageType.PRE_PREPARE,
                    envelope.payload,
                )

                view = pp_payload["view"]
                sequence = pp_payload["sequence"]
                digest = pp_payload["request_digest"]
                request = pp_payload.get("request")
                is_no_op = pp_payload.get("no_op") is True

                pp_json = canonical_json(raw_pre_prepare).decode("utf-8")
                pp_hash = hashlib.sha256(
                    canonical_json(raw_pre_prepare)
                ).hexdigest()

                slot = conn.execute(
                    """
                    SELECT request_digest, pre_prepare_json, executed
                    FROM pbft_slots
                    WHERE view_number = ? AND sequence_number = ?
                    """,
                    (view, sequence),
                ).fetchone()

                if slot is None:
                    raise PBFTRepositoryError(
                        "Accepted NEW-VIEW is missing its installed PRE-PREPARE slot."
                    )

                if (
                    slot["request_digest"] != digest
                    or slot["pre_prepare_json"] != pp_json
                ):
                    raise PBFTRepositoryError(
                        "Installed PRE-PREPARE slot conflicts with its accepted NEW-VIEW certificate."
                    )

                stored_message = conn.execute(
                    """
                    SELECT message_type, sender, membership_epoch,
                           view_number, sequence_number, request_digest,
                           message_json
                    FROM pbft_messages
                    WHERE message_hash = ?
                    """,
                    (pp_hash,),
                ).fetchone()

                if stored_message is None:
                    raise PBFTRepositoryError(
                        "Accepted NEW-VIEW is missing its durable signed PRE-PREPARE message."
                    )

                if (
                    stored_message["message_type"]
                    != PBFTMessageType.PRE_PREPARE.value
                    or stored_message["sender"] != envelope.sender
                    or stored_message["membership_epoch"]
                    != pp_payload["membership_epoch"]
                    or stored_message["view_number"] != view
                    or stored_message["sequence_number"] != sequence
                    or stored_message["request_digest"] != digest
                    or stored_message["message_json"] != pp_json
                ):
                    raise PBFTRepositoryError(
                        "Durable PRE-PREPARE message conflicts with its accepted NEW-VIEW certificate."
                    )

                if is_no_op:
                    continue

                request_json = canonical_json(request).decode("utf-8")

                stored_request = conn.execute(
                    """
                    SELECT request_digest, request_json,
                           sequence_number, status
                    FROM pbft_requests
                    WHERE client_id = ? AND request_id = ?
                    """,
                    (request["client_id"], request["request_id"]),
                ).fetchone()

                if stored_request is None:
                    raise PBFTRepositoryError(
                        "Accepted NEW-VIEW is missing its installed client request."
                    )

                if (
                    stored_request["request_digest"] != digest
                    or stored_request["request_json"] != request_json
                    or stored_request["sequence_number"] != sequence
                ):
                    raise PBFTRepositoryError(
                        "Installed client request conflicts with its accepted NEW-VIEW certificate."
                    )

                status = stored_request["status"]

                if status not in {"ORDERED", "EXECUTED"}:
                    raise PBFTRepositoryError(
                        "Installed client request has an invalid status for an accepted NEW-VIEW."
                    )

                if (status == "EXECUTED") != bool(slot["executed"]):
                    raise PBFTRepositoryError(
                        "Installed request status and PRE-PREPARE execution state are inconsistent."
                    )

            except PBFTRepositoryError:
                raise
            except Exception as exc:
                raise PBFTRepositoryError(
                    f"Installed NEW-VIEW PRE-PREPARE consistency check failed: {exc}"
                ) from exc
    def get_accepted_new_view(self, view_number: int) -> dict | None:
        """Retrieve and re-verify a persisted NEW-VIEW certificate."""
        if (
            isinstance(view_number, bool)
            or not isinstance(view_number, int)
            or view_number < 1
        ):
            raise ValueError("view_number must be a positive integer.")

        rows = self.storage.query(
            """
            SELECT primary_replica_id, message_hash, message_json
            FROM pbft_new_views
            WHERE membership_epoch = ? AND view_number = ?
            """,
            (self.membership_epoch, view_number),
        )

        if not rows:
            return None

        row = rows[0]

        try:
            message = json.loads(row["message_json"])
            encoded = canonical_json(message)
            actual_hash = hashlib.sha256(encoded).hexdigest()

            if actual_hash != row["message_hash"]:
                raise PBFTRepositoryError(
                    "Persisted NEW-VIEW certificate hash is inconsistent."
                )

            envelope = validate_pbft_message(message)

            if envelope.type != PBFTMessageType.NEW_VIEW.value:
                raise PBFTRepositoryError(
                    "Persisted certificate is not a NEW-VIEW message."
                )

            payload = payload_for_message(
                PBFTMessageType.NEW_VIEW,
                envelope.payload,
            )

            if payload["membership_epoch"] != self.membership_epoch:
                raise PBFTRepositoryError(
                    "Persisted NEW-VIEW has an incorrect membership epoch."
                )

            if payload["view"] != view_number:
                raise PBFTRepositoryError(
                    "Persisted NEW-VIEW has an incorrect view number."
                )

            if envelope.sender != row["primary_replica_id"]:
                raise PBFTRepositoryError(
                    "Persisted NEW-VIEW primary does not match its sender."
                )

            primary = self.membership.primary_for_view(view_number)
            if envelope.sender != primary.identity.replica_id:
                raise PBFTRepositoryError(
                    "Persisted NEW-VIEW sender is not the deterministic primary."
                )

            member = self.membership.get(envelope.sender)

            if envelope.algorithm != member.algorithm:
                raise PBFTRepositoryError(
                    "Persisted NEW-VIEW authentication algorithm is incorrect."
                )

            if not verify_pbft_message(message, member.identity):
                raise PBFTRepositoryError(
                    "Persisted NEW-VIEW signature verification failed."
                )

            verify_new_view_message(message, self.membership)
            with self.storage.transaction() as conn:
                self._verify_installed_new_view_pre_prepares(
                    conn,
                    payload,
                )

        except PBFTRepositoryError:
            raise
        except Exception as exc:
            raise PBFTRepositoryError(
                f"Persisted NEW-VIEW failed verification: {exc}"
            ) from exc

        return message

    def build_checkpoint_snapshot(self, sequence: int) -> dict:
        """Build a deterministic snapshot of locally executed PBFT history."""
        if (
            isinstance(sequence, bool)
            or not isinstance(sequence, int)
            or sequence < 1
        ):
            raise ValueError("sequence must be a positive integer.")

        state = self.get_state()

        if sequence > state["last_executed"]:
            raise PBFTRepositoryError(
                "Cannot checkpoint beyond the locally executed sequence."
            )

        rows = self.storage.query(
            """
            SELECT view_number, sequence_number, request_digest,
                   pre_prepare_json, committed, executed
            FROM pbft_slots
            WHERE sequence_number <= ?
              AND executed = 1
            ORDER BY sequence_number, view_number
            """,
            (sequence,),
        )

        by_sequence = {}

        for row in rows:
            slot_sequence = row["sequence_number"]

            if slot_sequence in by_sequence:
                raise PBFTRepositoryError(
                    f"Multiple executed slots exist for sequence {slot_sequence}."
                )

            by_sequence[slot_sequence] = row

        if set(by_sequence) != set(range(1, sequence + 1)):
            raise PBFTRepositoryError(
                "Executed history contains missing or unexpected sequences."
            )

        entries = []

        for slot_sequence in range(1, sequence + 1):
            slot = by_sequence[slot_sequence]

            if not slot["committed"] or not slot["executed"]:
                raise PBFTRepositoryError(
                    f"Sequence {slot_sequence} is not committed and executed."
                )

            try:
                pre_prepare = json.loads(slot["pre_prepare_json"])
                envelope = validate_pbft_message(pre_prepare)

                if envelope.type != PBFTMessageType.PRE_PREPARE.value:
                    raise PBFTRepositoryError(
                        "Executed slot does not contain a PRE-PREPARE."
                    )

                payload = payload_for_message(
                    PBFTMessageType.PRE_PREPARE,
                    envelope.payload,
                )

                view = payload["view"]

                if (
                    payload["membership_epoch"] != self.membership_epoch
                    or payload["sequence"] != slot_sequence
                    or payload["view"] != slot["view_number"]
                    or payload["request_digest"] != slot["request_digest"]
                ):
                    raise PBFTRepositoryError(
                        "Executed PRE-PREPARE metadata is inconsistent."
                    )

                primary = self.membership.primary_for_view(view)

                if envelope.sender != primary.identity.replica_id:
                    raise PBFTRepositoryError(
                        "Executed PRE-PREPARE was not signed by its view primary."
                    )

                member = self.membership.get(envelope.sender)

                if (
                    envelope.algorithm != member.algorithm
                    or not verify_pbft_message(pre_prepare, member.identity)
                ):
                    raise PBFTRepositoryError(
                        "Executed PRE-PREPARE signature verification failed."
                    )

                request_data = payload.get("request")
                is_no_op = payload.get("no_op") is True

                if is_no_op:
                    if request_data is not None:
                        raise PBFTRepositoryError(
                            "No-op PRE-PREPARE unexpectedly contains a request."
                        )

                    expected_digest = no_op_request_digest(
                        self.membership_epoch,
                        slot_sequence,
                    )

                    if expected_digest != slot["request_digest"]:
                        raise PBFTRepositoryError(
                            "Executed no-op digest is inconsistent."
                        )

                    entries.append(
                        {
                            "sequence": slot_sequence,
                            "request_digest": slot["request_digest"],
                            "kind": "NO-OP",
                            "result": "NO-OP",
                        }
                    )
                    continue

                if request_data is None:
                    raise PBFTRepositoryError(
                        "Executed PRE-PREPARE contains neither a request nor a no-op."
                    )

                request = TransactionRequest.model_validate(request_data)
                expected_digest = transaction_request_digest(request)

                if expected_digest != slot["request_digest"]:
                    raise PBFTRepositoryError(
                        "Executed transaction request digest is inconsistent."
                    )

                request_rows = self.storage.query(
                    """
                    SELECT request_digest, request_json, sequence_number,
                           status, result_json
                    FROM pbft_requests
                    WHERE client_id = ? AND request_id = ?
                    """,
                    (request.client_id, request.request_id),
                )

                if len(request_rows) != 1:
                    raise PBFTRepositoryError(
                        "Executed sequence must have exactly one matching client request."
                    )

                stored_request = request_rows[0]
                expected_request_json = canonical_json(
                    request.model_dump(mode="json")
                ).decode("utf-8")

                if (
                    stored_request["request_digest"] != expected_digest
                    or stored_request["request_json"] != expected_request_json
                    or stored_request["sequence_number"] != slot_sequence
                    or stored_request["status"] != "EXECUTED"
                    or not stored_request["result_json"]
                ):
                    raise PBFTRepositoryError(
                        "Persisted execution record conflicts with its PRE-PREPARE."
                    )

                result_data = json.loads(stored_request["result_json"])

                if (
                    not isinstance(result_data, dict)
                    or set(result_data) != {"result"}
                    or result_data["result"] not in {"ACCEPTED", "REJECTED"}
                ):
                    raise PBFTRepositoryError(
                        "Persisted transaction execution result is invalid."
                    )

                entries.append(
                    {
                        "sequence": slot_sequence,
                        "request_digest": expected_digest,
                        "kind": "TRANSACTION",
                        "client_id": request.client_id,
                        "request_id": request.request_id,
                        "result": result_data["result"],
                    }
                )

            except PBFTRepositoryError:
                raise
            except Exception as exc:
                raise PBFTRepositoryError(
                    f"Checkpoint history validation failed at sequence "
                    f"{slot_sequence}: {exc}"
                ) from exc

        return {
            "protocol": "DPQC-PBFT-CHECKPOINT-V1",
            "membership_epoch": self.membership_epoch,
            "sequence": sequence,
            "entries": entries,
        }

    @staticmethod
    def checkpoint_snapshot_digest(snapshot: dict) -> str:
        """Calculate the SHA-256 digest of a canonical checkpoint snapshot."""
        return hashlib.sha256(canonical_json(snapshot)).hexdigest()

    def record_local_checkpoint(self, message: Any) -> dict:
        """Atomically persist one locally signed checkpoint per sequence."""
        if hasattr(message, "model_dump"):
            message_dict = message.model_dump(mode="json")
        elif isinstance(message, dict):
            message_dict = dict(message)
        else:
            raise PBFTRepositoryError(
                "Local CHECKPOINT must be a dictionary or model."
            )

        try:
            envelope = validate_pbft_message(message_dict)

            if envelope.type != PBFTMessageType.CHECKPOINT.value:
                raise PBFTRepositoryError("Expected a CHECKPOINT message.")

            payload = payload_for_message(
                PBFTMessageType.CHECKPOINT,
                envelope.payload,
            )
        except Exception as exc:
            if isinstance(exc, PBFTRepositoryError):
                raise
            raise PBFTRepositoryError(
                f"Local CHECKPOINT validation failed: {exc}"
            ) from exc

        if envelope.sender != self.replica_id:
            raise PBFTIdentityMismatch(
                "A local CHECKPOINT must be signed by this replica."
            )

        try:
            member = self.membership.get(envelope.sender)
        except PBFTMembershipError as exc:
            raise PBFTIdentityMismatch(
                "Local replica is absent from trusted membership."
            ) from exc

        if envelope.algorithm != member.algorithm:
            raise PBFTIdentityMismatch(
                "Local CHECKPOINT algorithm does not match membership."
            )

        if not verify_pbft_message(message_dict, member.identity):
            raise PBFTIdentityMismatch(
                "Local CHECKPOINT signature verification failed."
            )

        epoch = payload["membership_epoch"]
        sequence = payload["sequence"]
        state_digest = payload["state_digest"]

        if epoch != self.membership_epoch:
            raise PBFTIdentityMismatch(
                "Local CHECKPOINT membership epoch does not match."
            )

        encoded = canonical_json(message_dict)
        message_hash = hashlib.sha256(encoded).hexdigest()
        message_json = encoded.decode("utf-8")

        with self.storage.transaction() as conn:
            state = conn.execute(
                """
                SELECT membership_epoch, low_watermark,
                       high_watermark, last_executed
                FROM pbft_state
                WHERE singleton = 1
                """
            ).fetchone()

            if state is None:
                raise PBFTRepositoryError("PBFT state row is missing.")

            if state["membership_epoch"] != epoch:
                raise PBFTIdentityMismatch(
                    "Stored PBFT state has a different membership epoch."
                )

            if state["last_executed"] < sequence:
                raise PBFTRepositoryError(
                    "Cannot checkpoint a sequence not executed locally."
                )

            existing = conn.execute(
                """
                SELECT state_digest, message_hash
                FROM pbft_checkpoint_votes
                WHERE replica_id = ?
                  AND membership_epoch = ?
                  AND sequence_number = ?
                """,
                (self.replica_id, epoch, sequence),
            ).fetchone()

            if existing is not None:
                if existing["state_digest"] != state_digest:
                    raise PBFTCheckpointConflict(
                        "This replica already checkpointed a different "
                        f"digest for sequence {sequence}."
                    )

                stored = conn.execute(
                    """
                    SELECT message_json
                    FROM pbft_messages
                    WHERE message_hash = ?
                    """,
                    (existing["message_hash"],),
                ).fetchone()

                if stored is None:
                    raise PBFTRepositoryError(
                        "Recorded CHECKPOINT has no persisted signed message."
                    )

                stored_message = json.loads(stored["message_json"])
                stored_hash = hashlib.sha256(
                    canonical_json(stored_message)
                ).hexdigest()

                if stored_hash != existing["message_hash"]:
                    raise PBFTRepositoryError(
                        "Persisted CHECKPOINT message hash is inconsistent."
                    )

                return stored_message

            # Independently rebuild the executed state snapshot only
            # after checking whether this replica has already voted.
            snapshot = self.build_checkpoint_snapshot(sequence)
            expected_digest = self.checkpoint_snapshot_digest(snapshot)

            if state_digest != expected_digest:
                raise PBFTRepositoryError(
                    "CHECKPOINT digest does not match the local executed snapshot."
                )

            if sequence <= state["low_watermark"]:
                raise PBFTRepositoryError(
                    "Cannot issue a new CHECKPOINT at or below the low watermark."
                )

            if sequence > state["high_watermark"]:
                raise PBFTRepositoryError(
                    "Cannot issue a CHECKPOINT above the high watermark."
                )

            conn.execute(
                """
                INSERT INTO pbft_checkpoint_votes (
                    replica_id, membership_epoch, sequence_number,
                    state_digest, message_hash, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    self.replica_id,
                    epoch,
                    sequence,
                    state_digest,
                    message_hash,
                    time.time(),
                ),
            )

            conn.execute(
                """
                INSERT OR IGNORE INTO pbft_messages (
                    message_hash, message_type, sender,
                    membership_epoch, view_number, sequence_number,
                    request_digest, message_json, received_at
                )
                VALUES (?, ?, ?, ?, NULL, ?, ?, ?, ?)
                """,
                (
                    message_hash,
                    envelope.type,
                    envelope.sender,
                    epoch,
                    sequence,
                    state_digest,
                    message_json,
                    time.time(),
                ),
            )

            return json.loads(message_json)

    def record_checkpoint_message(self, message: Any) -> bool:
        """Authenticate and atomically persist one remote checkpoint vote."""
        if hasattr(message, "model_dump"):
            message_dict = message.model_dump(mode="json")
        elif isinstance(message, dict):
            message_dict = dict(message)
        else:
            raise PBFTRepositoryError(
                "Remote CHECKPOINT must be a dictionary or model."
            )

        try:
            envelope = validate_pbft_message(message_dict)
            if envelope.type != PBFTMessageType.CHECKPOINT.value:
                raise PBFTRepositoryError("Expected a CHECKPOINT message.")

            payload = payload_for_message(
                PBFTMessageType.CHECKPOINT,
                envelope.payload,
            )
        except Exception as exc:
            if isinstance(exc, PBFTRepositoryError):
                raise
            raise PBFTRepositoryError(
                f"Remote CHECKPOINT validation failed: {exc}"
            ) from exc

        if envelope.sender == self.replica_id:
            raise PBFTIdentityMismatch(
                "Use record_local_checkpoint() for the local replica."
            )

        try:
            member = self.membership.get(envelope.sender)
        except PBFTMembershipError as exc:
            raise PBFTIdentityMismatch(
                "Remote CHECKPOINT sender is not in trusted membership."
            ) from exc

        if envelope.algorithm != member.algorithm:
            raise PBFTIdentityMismatch(
                "Remote CHECKPOINT algorithm does not match membership."
            )

        if not verify_pbft_message(message_dict, member.identity):
            raise PBFTIdentityMismatch(
                "Remote CHECKPOINT signature verification failed."
            )

        epoch = payload["membership_epoch"]
        sequence = payload["sequence"]
        state_digest = payload["state_digest"]

        if epoch != self.membership_epoch:
            raise PBFTIdentityMismatch(
                "Remote CHECKPOINT membership epoch does not match."
            )

        encoded = canonical_json(message_dict)
        message_hash = hashlib.sha256(encoded).hexdigest()
        message_json = encoded.decode("utf-8")

        with self.storage.transaction() as conn:
            state = conn.execute(
                """
                SELECT membership_epoch, low_watermark, high_watermark
                FROM pbft_state
                WHERE singleton = 1
                """
            ).fetchone()

            if state is None:
                raise PBFTRepositoryError("PBFT state row is missing.")

            if state["membership_epoch"] != epoch:
                raise PBFTIdentityMismatch(
                    "Stored PBFT state has a different membership epoch."
                )

            existing = conn.execute(
                """
                SELECT state_digest, message_hash
                FROM pbft_checkpoint_votes
                WHERE replica_id = ?
                  AND membership_epoch = ?
                  AND sequence_number = ?
                """,
                (envelope.sender, epoch, sequence),
            ).fetchone()

            if existing is not None:
                if existing["state_digest"] != state_digest:
                    raise PBFTCheckpointConflict(
                        "Remote replica already checkpointed a different "
                        f"digest for sequence {sequence}."
                    )

                stored = conn.execute(
                    """
                    SELECT message_json
                    FROM pbft_messages
                    WHERE message_hash = ?
                    """,
                    (existing["message_hash"],),
                ).fetchone()

                if stored is None:
                    raise PBFTRepositoryError(
                        "Recorded remote CHECKPOINT has no persisted message."
                    )

                stored_message = json.loads(stored["message_json"])
                stored_hash = hashlib.sha256(
                    canonical_json(stored_message)
                ).hexdigest()

                if stored_hash != existing["message_hash"]:
                    raise PBFTRepositoryError(
                        "Persisted remote CHECKPOINT hash is inconsistent."
                    )

                return False

            if sequence <= state["low_watermark"]:
                raise PBFTRepositoryError(
                    "Cannot record a new CHECKPOINT at or below the low watermark."
                )

            if sequence > state["high_watermark"]:
                raise PBFTRepositoryError(
                    "Remote CHECKPOINT exceeds the high watermark."
                )

            conn.execute(
                """
                INSERT INTO pbft_checkpoint_votes (
                    replica_id, membership_epoch, sequence_number,
                    state_digest, message_hash, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    envelope.sender,
                    epoch,
                    sequence,
                    state_digest,
                    message_hash,
                    time.time(),
                ),
            )

            conn.execute(
                """
                INSERT OR IGNORE INTO pbft_messages (
                    message_hash, message_type, sender,
                    membership_epoch, view_number, sequence_number,
                    request_digest, message_json, received_at
                )
                VALUES (?, ?, ?, ?, NULL, ?, ?, ?, ?)
                """,
                (
                    message_hash,
                    envelope.type,
                    envelope.sender,
                    epoch,
                    sequence,
                    state_digest,
                    message_json,
                    time.time(),
                ),
            )

            return True

    def stabilize_checkpoint(
        self,
        sequence: int,
        state_digest: str,
    ) -> bool:
        """Persist a stable checkpoint after certificate and local-state verification.

        Returns False when quorum is incomplete or local execution has not
        reached the checkpoint. Raises on conflicting or invalid evidence.
        """
        if (
            isinstance(sequence, bool)
            or not isinstance(sequence, int)
            or sequence < 1
        ):
            raise ValueError("sequence must be a positive integer.")

        # Reuse the strict CHECKPOINT payload schema for digest validation.
        payload = payload_for_message(
            PBFTMessageType.CHECKPOINT,
            {
                "membership_epoch": self.membership_epoch,
                "sequence": sequence,
                "state_digest": state_digest,
            },
        )

        state_digest = payload["state_digest"]

        with self.storage.transaction() as conn:
            state = conn.execute(
                """
                SELECT membership_epoch, low_watermark,
                       high_watermark, last_executed
                FROM pbft_state
                WHERE singleton = 1
                """
            ).fetchone()

            if state is None:
                raise PBFTRepositoryError("PBFT state row is missing.")

            if state["membership_epoch"] != self.membership_epoch:
                raise PBFTIdentityMismatch(
                    "Stored PBFT state has a different membership epoch."
                )

            existing = conn.execute(
                """
                SELECT sequence_number, state_digest,
                       certificate_json, stable
                FROM pbft_checkpoints
                WHERE sequence_number = ?
                """,
                (sequence,),
            ).fetchone()

            if existing is not None:
                if existing["state_digest"] != state_digest:
                    raise PBFTCheckpointConflict(
                        f"A different checkpoint digest is already stored "
                        f"for sequence {sequence}."
                    )

                if existing["stable"] == 1:
                    self._require_local_stable_checkpoint(
                        conn,
                        {
                            "sequence": sequence,
                            "state_digest": state_digest,
                        },
                    )
                    snapshot = self.build_checkpoint_snapshot(sequence)
                    if self.checkpoint_snapshot_digest(snapshot) != state_digest:
                        raise PBFTRepositoryError(
                            "Stable checkpoint no longer matches local execution."
                        )
                    return True

            if sequence <= state["low_watermark"]:
                raise PBFTRepositoryError(
                    "Checkpoint is at or below the current low watermark."
                )

            if sequence > state["high_watermark"]:
                raise PBFTRepositoryError(
                    "Checkpoint exceeds the current high watermark."
                )

            if state["last_executed"] < sequence:
                return False

            # Rebuild the local execution history inside the transaction.
            # The certificate alone must never authorize an unknown local state.
            snapshot = self.build_checkpoint_snapshot(sequence)
            local_digest = self.checkpoint_snapshot_digest(snapshot)

            if local_digest != state_digest:
                raise PBFTRepositoryError(
                    "Certified CHECKPOINT digest does not match "
                    "the local executed snapshot."
                )

            vote_rows = conn.execute(
                """
                SELECT replica_id, state_digest, message_hash
                FROM pbft_checkpoint_votes
                WHERE membership_epoch = ?
                  AND sequence_number = ?
                  AND state_digest = ?
                ORDER BY replica_id
                """,
                (
                    self.membership_epoch,
                    sequence,
                    state_digest,
                ),
            ).fetchall()

            required = self.membership.commit_message_count

            if len(vote_rows) < required:
                return False

            checkpoint_messages = []
            seen_replicas = set()

            for vote in vote_rows:
                replica_id = vote["replica_id"]

                if replica_id in seen_replicas:
                    raise PBFTRepositoryError(
                        "Duplicate replica found in checkpoint vote ledger."
                    )
                seen_replicas.add(replica_id)

                stored = conn.execute(
                    """
                    SELECT message_type, sender, message_json
                    FROM pbft_messages
                    WHERE message_hash = ?
                    """,
                    (vote["message_hash"],),
                ).fetchone()

                if stored is None:
                    raise PBFTRepositoryError(
                        "Checkpoint vote has no persisted signed message."
                    )

                if (
                    stored["message_type"] != PBFTMessageType.CHECKPOINT.value
                    or stored["sender"] != replica_id
                ):
                    raise PBFTRepositoryError(
                        "Checkpoint vote ledger and message log disagree."
                    )

                message = json.loads(stored["message_json"])
                actual_hash = hashlib.sha256(
                    canonical_json(message)
                ).hexdigest()

                if actual_hash != vote["message_hash"]:
                    raise PBFTRepositoryError(
                        "Persisted checkpoint message hash is inconsistent."
                    )

                envelope = validate_pbft_message(message)

                if (
                    envelope.type != PBFTMessageType.CHECKPOINT.value
                    or envelope.sender != replica_id
                    or envelope.payload["membership_epoch"] != self.membership_epoch
                    or envelope.payload["sequence"] != sequence
                    or envelope.payload["state_digest"] != state_digest
                ):
                    raise PBFTRepositoryError(
                        "Persisted checkpoint message does not match its vote."
                    )

                checkpoint_messages.append(message)

            certificate = {
                "membership_epoch": self.membership_epoch,
                "sequence": sequence,
                "state_digest": state_digest,
                "checkpoint_messages": checkpoint_messages,
            }

            if not verify_checkpoint_certificate(
                certificate,
                self.membership,
            ):
                raise PBFTRepositoryError(
                    "Checkpoint certificate verification failed."
                )

            certificate_json = canonical_json(certificate).decode("utf-8")

            if existing is None:
                conn.execute(
                    """
                    INSERT INTO pbft_checkpoints (
                        sequence_number, state_digest,
                        certificate_json, stable, created_at
                    )
                    VALUES (?, ?, ?, 1, ?)
                    """,
                    (
                        sequence,
                        state_digest,
                        certificate_json,
                        time.time(),
                    ),
                )
            else:
                conn.execute(
                    """
                    UPDATE pbft_checkpoints
                    SET certificate_json = ?, stable = 1
                    WHERE sequence_number = ?
                      AND state_digest = ?
                    """,
                    (
                        certificate_json,
                        sequence,
                        state_digest,
                    ),
                )

            # Preserve the configured watermark window width.
            new_high = (
                state["high_watermark"]
                + sequence
                - state["low_watermark"]
            )

            conn.execute(
                """
                UPDATE pbft_state
                SET low_watermark = ?, high_watermark = ?
                WHERE singleton = 1
                """,
                (sequence, new_high),
            )

            return True
