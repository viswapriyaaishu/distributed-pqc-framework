"""Read-only verification of complete PBFT recovery history bundles."""
from __future__ import annotations

import base64
import hashlib
import json
import time
from collections.abc import Mapping
from typing import Any

from dpqc.crypto.registry import get_provider
from dpqc.distributed.serialization import canonical_json

from .certificates import (
    PBFTCertificateError,
    verify_commit_certificate,
    verify_prepared_certificate,
)
from .membership import ReplicaMembership
from .messages import (
    PBFTMessageType,
    TransactionRequest,
    no_op_request_digest,
    transaction_request_digest,
    validate_pbft_message,
)


RECOVERY_PROTOCOL = "DPQC-PBFT-RECOVERY-V1"


class PBFTRecoveryError(RuntimeError):
    """Raised when a transferred PBFT recovery history is invalid."""


def _decode_b64(value: str, field: str) -> bytes:
    try:
        decoded = base64.b64decode(value, validate=True)
    except (ValueError, TypeError) as exc:
        raise PBFTRecoveryError(
            f"recovery transaction contains invalid {field}"
        ) from exc

    if not decoded:
        raise PBFTRecoveryError(
            f"recovery transaction contains empty {field}"
        )

    return decoded


def _verify_transaction(request_data: Mapping[str, Any]) -> bool:
    """Verify the original client signature using its declared algorithm."""
    try:
        request = TransactionRequest.model_validate(dict(request_data))
        provider = get_provider(request.algorithm)

        public_key = _decode_b64(request.public_key_b64, "public key")
        message = _decode_b64(request.message_b64, "message")
        signature = _decode_b64(request.signature_b64, "signature")

        return bool(provider.verify(message, signature, public_key))
    except PBFTRecoveryError:
        raise
    except Exception as exc:
        raise PBFTRecoveryError(
            "recovery transaction signature could not be verified"
        ) from exc


def _check_equivocation(
    messages: list[dict[str, Any]],
) -> None:
    """Reject conflicting signed votes by one sender for one PBFT slot."""
    observed: dict[tuple[Any, ...], bytes] = {}

    relevant_types = {
        PBFTMessageType.PRE_PREPARE.value,
        PBFTMessageType.PREPARE.value,
        PBFTMessageType.COMMIT.value,
    }

    for raw in messages:
        message = validate_pbft_message(raw)

        if message.type not in relevant_types:
            continue

        payload = message.payload
        key = (
            message.sender,
            message.type,
            payload.get("membership_epoch"),
            payload.get("view"),
            payload.get("sequence"),
        )
        digest = hashlib.sha256(canonical_json(payload)).digest()

        previous = observed.get(key)
        if previous is not None and previous != digest:
            raise PBFTRecoveryError(
                "recovery history contains conflicting signed votes "
                f"from {message.sender}"
            )

        observed[key] = digest


def verify_recovery_bundle(
    bundle: Mapping[str, Any],
    membership: ReplicaMembership,
) -> dict[str, Any]:
    """Validate a complete genesis-based recovery history without writing state.

    Bundle format:
      {
        "protocol": "DPQC-PBFT-RECOVERY-V1",
        "membership_epoch": int,
        "source_replica_id": str,
        "slots": [
          {
            "pre_prepare": signed PRE-PREPARE,
            "prepare_messages": [signed PREPARE, ...],
            "commit_messages": [signed COMMIT, ...]
          }
        ]
      }

    Slots must cover every sequence from 1 through the final sequence.
    Each slot must contain a verifiable prepared certificate and a
    quorum-backed commit certificate. Transaction signatures are checked
    independently. This function never modifies a replica database.
    """
    if not isinstance(membership, ReplicaMembership):
        raise PBFTRecoveryError("trusted PBFT membership is required")

    if not isinstance(bundle, Mapping):
        raise PBFTRecoveryError("recovery bundle must be an object")

    if bundle.get("protocol") != RECOVERY_PROTOCOL:
        raise PBFTRecoveryError("unsupported recovery bundle protocol")

    epoch = bundle.get("membership_epoch")
    if (
        isinstance(epoch, bool)
        or not isinstance(epoch, int)
        or epoch != membership.epoch
    ):
        raise PBFTRecoveryError("recovery membership epoch mismatch")

    source = bundle.get("source_replica_id")
    if not isinstance(source, str) or not source.strip():
        raise PBFTRecoveryError("recovery source identity is missing")

    try:
        membership.get(source)
    except Exception as exc:
        raise PBFTRecoveryError(
            "recovery source is not in trusted membership"
        ) from exc

    slots = bundle.get("slots")
    if not isinstance(slots, list):
        raise PBFTRecoveryError("recovery slots must be a list")

    validated_slots: list[dict[str, Any]] = []
    all_messages: list[dict[str, Any]] = []

    for expected_sequence, slot in enumerate(slots, start=1):
        if not isinstance(slot, Mapping):
            raise PBFTRecoveryError("recovery slot must be an object")

        pre_prepare_raw = slot.get("pre_prepare")
        prepare_messages = slot.get("prepare_messages")
        commit_messages = slot.get("commit_messages")

        if not isinstance(pre_prepare_raw, Mapping):
            raise PBFTRecoveryError("recovery slot has no PRE-PREPARE")

        if not isinstance(prepare_messages, list):
            raise PBFTRecoveryError("recovery PREPARE evidence must be a list")

        if not isinstance(commit_messages, list):
            raise PBFTRecoveryError("recovery COMMIT evidence must be a list")

        try:
            pre_prepare = validate_pbft_message(dict(pre_prepare_raw))
        except Exception as exc:
            raise PBFTRecoveryError(
                "recovery contains an invalid PRE-PREPARE"
            ) from exc

        if pre_prepare.type != PBFTMessageType.PRE_PREPARE.value:
            raise PBFTRecoveryError(
                "recovery slot contains a non-PRE-PREPARE proposal"
            )

        payload = pre_prepare.payload

        if (
            payload.get("membership_epoch") != epoch
            or payload.get("sequence") != expected_sequence
        ):
            raise PBFTRecoveryError(
                "recovery history is not contiguous or has a wrong epoch"
            )

        view = payload.get("view")
        request_digest = payload.get("request_digest")

        if (
            isinstance(view, bool)
            or not isinstance(view, int)
            or view < 0
            or not isinstance(request_digest, str)
        ):
            raise PBFTRecoveryError("recovery PRE-PREPARE metadata is invalid")

        request_data = payload.get("request")
        is_no_op = payload.get("no_op") is True

        if is_no_op:
            if request_data is not None:
                raise PBFTRecoveryError(
                    "recovery no-op unexpectedly contains a transaction"
                )

            expected_digest = no_op_request_digest(epoch, expected_sequence)
            result = "NO-OP"
        else:
            if not isinstance(request_data, Mapping):
                raise PBFTRecoveryError(
                    "recovery transaction PRE-PREPARE has no request"
                )

            try:
                request = TransactionRequest.model_validate(dict(request_data))
            except Exception as exc:
                raise PBFTRecoveryError(
                    "recovery transaction request is invalid"
                ) from exc

            expected_digest = transaction_request_digest(request)

            result = (
                "ACCEPTED"
                if _verify_transaction(request.model_dump(mode="json"))
                else "REJECTED"
            )

        if expected_digest != request_digest:
            raise PBFTRecoveryError(
                "recovery PRE-PREPARE request digest does not match its content"
            )

        prepared_certificate = {
            "membership_epoch": epoch,
            "view": view,
            "sequence": expected_sequence,
            "request_digest": request_digest,
            "pre_prepare": dict(pre_prepare_raw),
            "prepares": prepare_messages,
        }

        try:
            verify_prepared_certificate(prepared_certificate, membership)
        except Exception as exc:
            raise PBFTRecoveryError(
                f"recovery PREPARE certificate is invalid at sequence "
                f"{expected_sequence}"
            ) from exc

        try:
            verify_commit_certificate(
                commit_messages,
                membership,
                membership_epoch=epoch,
                view=view,
                sequence=expected_sequence,
                request_digest=request_digest,
            )
        except Exception as exc:
            raise PBFTRecoveryError(
                f"recovery COMMIT certificate is invalid at sequence "
                f"{expected_sequence}"
            ) from exc

        normalized_prepares = [
            validate_pbft_message(dict(message)).model_dump(mode="json")
            for message in prepare_messages
        ]
        normalized_commits = [
            validate_pbft_message(dict(message)).model_dump(mode="json")
            for message in commit_messages
        ]
        normalized_pre_prepare = pre_prepare.model_dump(mode="json")

        all_messages.extend(
            [normalized_pre_prepare, *normalized_prepares, *normalized_commits]
        )

        validated_slots.append(
            {
                "sequence": expected_sequence,
                "view": view,
                "request_digest": request_digest,
                "kind": "NO-OP" if is_no_op else "TRANSACTION",
                "result": result,
                "pre_prepare": normalized_pre_prepare,
                "prepare_messages": normalized_prepares,
                "commit_messages": normalized_commits,
            }
        )

    try:
        _check_equivocation(all_messages)
    except PBFTRecoveryError:
        raise
    except Exception as exc:
        raise PBFTRecoveryError(
            "recovery history could not be checked for equivocation"
        ) from exc

    return {
        "protocol": RECOVERY_PROTOCOL,
        "membership_epoch": epoch,
        "source_replica_id": source,
        "last_sequence": len(validated_slots),
        "verified_slot_count": len(validated_slots),
        "slots": validated_slots,
    }


def install_verified_recovery(
    bundle: Mapping[str, Any],
    membership: ReplicaMembership,
    storage: Any,
    replica_id: str,
) -> dict[str, int]:
    """Atomically merge a cryptographically verified genesis-based history.

    Existing local vote locks, checkpoints, view-change records, membership,
    and replica identity are never deleted or rewritten.
    """
    verified = verify_recovery_bundle(bundle, membership)

    try:
        local_member = membership.get(replica_id)
    except Exception as exc:
        raise PBFTRecoveryError(
            "recovering replica is absent from trusted membership"
        ) from exc

    if local_member.identity.replica_id != replica_id:
        raise PBFTRecoveryError("recovering replica identity mismatch")

    inserted_messages = 0
    installed_slots = 0
    now = time.time()

    try:
        with storage.transaction() as conn:
            state = conn.execute(
                "SELECT * FROM pbft_state WHERE singleton = 1"
            ).fetchone()

            if state is None:
                raise PBFTRecoveryError("local PBFT state row is missing")

            if state["replica_id"] != replica_id:
                raise PBFTRecoveryError(
                    "local database belongs to a different replica"
                )

            if state["membership_epoch"] != verified["membership_epoch"]:
                raise PBFTRecoveryError(
                    "local database membership epoch does not match recovery"
                )

            if state["last_executed"] > verified["last_sequence"]:
                raise PBFTRecoveryError(
                    "recovery history is behind local executed state"
                )

            local_suffix = conn.execute(
                """
                SELECT sequence_number
                FROM pbft_slots
                WHERE sequence_number > ?
                LIMIT 1
                """,
                (verified["last_sequence"],),
            ).fetchone()
            if local_suffix is not None:
                raise PBFTRecoveryError(
                    "recovery conflicts with an unverified local slot "
                    f"at sequence {local_suffix['sequence_number']}"
                )

            local_vote_suffix = conn.execute(
                """
                SELECT sequence_number
                FROM pbft_local_votes
                WHERE replica_id = ?
                  AND membership_epoch = ?
                  AND sequence_number > ?
                LIMIT 1
                """,
                (
                    replica_id,
                    verified["membership_epoch"],
                    verified["last_sequence"],
                ),
            ).fetchone()
            if local_vote_suffix is not None:
                raise PBFTRecoveryError(
                    "recovery conflicts with an unverified local vote lock "
                    f"at sequence {local_vote_suffix['sequence_number']}"
                )

            local_request_suffix = conn.execute(
                """
                SELECT sequence_number
                FROM pbft_requests
                WHERE sequence_number > ?
                LIMIT 1
                """,
                (verified["last_sequence"],),
            ).fetchone()
            if local_request_suffix is not None:
                raise PBFTRecoveryError(
                    "recovery conflicts with an unverified local request "
                    f"at sequence {local_request_suffix['sequence_number']}"
                )

            local_message_suffix = conn.execute(
                """
                SELECT sequence_number, message_type
                FROM pbft_messages
                WHERE membership_epoch = ?
                  AND sequence_number > ?
                LIMIT 1
                """,
                (
                    verified["membership_epoch"],
                    verified["last_sequence"],
                ),
            ).fetchone()
            if local_message_suffix is not None:
                raise PBFTRecoveryError(
                    "recovery conflicts with an unverified local PBFT message "
                    f"({local_message_suffix['message_type']}) at sequence "
                    f"{local_message_suffix['sequence_number']}"
                )

            for slot in verified["slots"]:
                sequence = slot["sequence"]
                view = slot["view"]
                digest = slot["request_digest"]

                # Never overwrite a different value already associated
                # with this sequence, even if it is stored under another view.
                existing_slots = conn.execute(
                    """
                    SELECT view_number, request_digest
                    FROM pbft_slots
                    WHERE sequence_number = ?
                    """,
                    (sequence,),
                ).fetchall()

                if any(row["request_digest"] != digest for row in existing_slots):
                    raise PBFTRecoveryError(
                        f"local slot conflicts with recovery at sequence {sequence}"
                    )

                # A durable local vote is a safety lock. Recovery may agree
                # with it, but must never replace or contradict it.
                local_votes = conn.execute(
                    """
                    SELECT request_digest
                    FROM pbft_local_votes
                    WHERE replica_id = ?
                      AND membership_epoch = ?
                      AND view_number = ?
                      AND sequence_number = ?
                    """,
                    (
                        replica_id,
                        verified["membership_epoch"],
                        view,
                        sequence,
                    ),
                ).fetchall()

                if any(row["request_digest"] != digest for row in local_votes):
                    raise PBFTRecoveryError(
                        f"local vote lock conflicts at sequence {sequence}"
                    )

                if slot["kind"] == "TRANSACTION":
                    request = slot["pre_prepare"]["payload"]["request"]
                    request_json = canonical_json(request).decode("utf-8")
                    existing_request = conn.execute(
                        """
                        SELECT request_digest, request_json, sequence_number,
                               result_json
                        FROM pbft_requests
                        WHERE client_id = ? AND request_id = ?
                        """,
                        (request["client_id"], request["request_id"]),
                    ).fetchone()

                    if existing_request is not None:
                        if (
                            existing_request["request_digest"] != digest
                            or existing_request["request_json"] != request_json
                            or existing_request["sequence_number"] != sequence
                        ):
                            raise PBFTRecoveryError(
                                "local client request conflicts with recovery "
                                f"at sequence {sequence}"
                            )

                        if existing_request["result_json"]:
                            stored_result = json.loads(
                                existing_request["result_json"]
                            ).get("result")
                            if stored_result != slot["result"]:
                                raise PBFTRecoveryError(
                                    "local executed result conflicts with recovery"
                                )
                    else:
                        conn.execute(
                            """
                            INSERT INTO pbft_requests (
                                client_id, request_id, request_digest,
                                request_json, status, sequence_number,
                                result_json, first_seen_at
                            )
                            VALUES (?, ?, ?, ?, 'EXECUTED', ?, ?, ?)
                            """,
                            (
                                request["client_id"],
                                request["request_id"],
                                digest,
                                request_json,
                                sequence,
                                canonical_json(
                                    {"result": slot["result"]}
                                ).decode("utf-8"),
                                now,
                            ),
                        )

                    cursor = conn.execute(
                        """
                        UPDATE pbft_requests
                        SET status = 'EXECUTED', result_json = ?
                        WHERE client_id = ?
                          AND request_id = ?
                          AND request_digest = ?
                          AND sequence_number = ?
                        """,
                        (
                            canonical_json(
                                {"result": slot["result"]}
                            ).decode("utf-8"),
                            request["client_id"],
                            request["request_id"],
                            digest,
                            sequence,
                        ),
                    )
                    if cursor.rowcount != 1:
                        raise PBFTRecoveryError(
                            "could not restore exactly one matching request"
                        )

                pre_prepare_json = canonical_json(
                    slot["pre_prepare"]
                ).decode("utf-8")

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
                        or existing_slot["pre_prepare_json"] != pre_prepare_json
                    ):
                        raise PBFTRecoveryError(
                            f"local PRE-PREPARE conflicts at sequence {sequence}"
                        )

                    conn.execute(
                        """
                        UPDATE pbft_slots
                        SET prepared = 1, committed = 1, executed = 1
                        WHERE view_number = ? AND sequence_number = ?
                        """,
                        (view, sequence),
                    )
                else:
                    conn.execute(
                        """
                        INSERT INTO pbft_slots (
                            view_number, sequence_number, request_digest,
                            pre_prepare_json, prepared, committed, executed
                        )
                        VALUES (?, ?, ?, ?, 1, 1, 1)
                        """,
                        (view, sequence, digest, pre_prepare_json),
                    )

                installed_slots += 1

                evidence = [
                    slot["pre_prepare"],
                    *slot["prepare_messages"],
                    *slot["commit_messages"],
                ]

                for raw_message in evidence:
                    message = validate_pbft_message(raw_message)
                    payload = message.payload
                    encoded = canonical_json(raw_message)
                    message_hash = hashlib.sha256(encoded).hexdigest()

                    existing_message = conn.execute(
                        """
                        SELECT message_json
                        FROM pbft_messages
                        WHERE message_hash = ?
                        """,
                        (message_hash,),
                    ).fetchone()

                    message_json = encoded.decode("utf-8")

                    if existing_message is not None:
                        if existing_message["message_json"] != message_json:
                            raise PBFTRecoveryError(
                                "message hash collision in local message history"
                            )
                        continue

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
                            message.type,
                            message.sender,
                            payload["membership_epoch"],
                            payload.get("view"),
                            payload.get("sequence"),
                            payload.get("request_digest"),
                            message_json,
                            now,
                        ),
                    )
                    inserted_messages += 1

            conn.execute(
                """
                UPDATE pbft_state
                SET last_executed = ?,
                    next_sequence = MAX(next_sequence, ?)
                WHERE singleton = 1
                """,
                (
                    verified["last_sequence"],
                    verified["last_sequence"] + 1,
                ),
            )

    except PBFTRecoveryError:
        raise
    except Exception as exc:
        raise PBFTRecoveryError(
            f"atomic recovery installation failed: {exc}"
        ) from exc

    return {
        "last_executed": verified["last_sequence"],
        "next_sequence": verified["last_sequence"] + 1,
        "installed_slots": installed_slots,
        "inserted_messages": inserted_messages,
    }

def build_recovery_bundle(repository: Any, source_replica_id: str) -> dict[str, Any]:
    """Export a verified, genesis-based history of locally executed PBFT slots.

    A consistent SQLite read snapshot is captured under the storage lock.
    Signature and certificate verification happens after the snapshot closes.
    """
    if not isinstance(source_replica_id, str) or not source_replica_id.strip():
        raise PBFTRecoveryError("recovery source identity is missing")

    membership = repository.membership
    if not isinstance(membership, ReplicaMembership):
        raise PBFTRecoveryError("trusted PBFT membership is required")

    try:
        membership.get(source_replica_id)
    except Exception as exc:
        raise PBFTRecoveryError(
            "recovery source is not in trusted membership"
        ) from exc

    if repository.replica_id != source_replica_id:
        raise PBFTRecoveryError(
            "recovery source does not match repository identity"
        )

    storage = repository.storage

    try:
        with storage.lock:
            conn = storage.conn
            conn.execute("BEGIN")
            try:
                state_row = conn.execute(
                    "SELECT * FROM pbft_state WHERE singleton = 1"
                ).fetchone()
                if state_row is None:
                    raise PBFTRecoveryError("source PBFT state row is missing")

                state = dict(state_row)
                if state["replica_id"] != source_replica_id:
                    raise PBFTRecoveryError(
                        "source database belongs to a different replica"
                    )
                if state["membership_epoch"] != membership.epoch:
                    raise PBFTRecoveryError(
                        "source database membership epoch mismatch"
                    )

                last_executed = state["last_executed"]
                if (
                    isinstance(last_executed, bool)
                    or not isinstance(last_executed, int)
                    or last_executed < 0
                ):
                    raise PBFTRecoveryError(
                        "source last-executed sequence is invalid"
                    )

                pending_committed = conn.execute(
                    """
                    SELECT sequence_number
                    FROM pbft_slots
                    WHERE committed = 1 AND executed = 0
                    ORDER BY sequence_number
                    """
                ).fetchall()

                if pending_committed:
                    raise PBFTRecoveryError(
                        "source has committed but unexecuted history"
                    )

                slot_rows = conn.execute(
                    """
                    SELECT view_number, sequence_number, request_digest,
                           pre_prepare_json, prepared, committed, executed
                    FROM pbft_slots
                    WHERE executed = 1
                      AND sequence_number <= ?
                    ORDER BY sequence_number, view_number
                    """,
                    (last_executed,),
                ).fetchall()

                message_rows = conn.execute(
                    """
                    SELECT message_hash, message_type, sender,
                           membership_epoch, view_number, sequence_number,
                           request_digest, message_json
                    FROM pbft_messages
                    WHERE membership_epoch = ?
                      AND sequence_number <= ?
                      AND message_type IN (?, ?, ?)
                    ORDER BY sequence_number, view_number, message_type,
                             sender, message_hash
                    """,
                    (
                        membership.epoch,
                        last_executed,
                        PBFTMessageType.PRE_PREPARE.value,
                        PBFTMessageType.PREPARE.value,
                        PBFTMessageType.COMMIT.value,
                    ),
                ).fetchall()

                slots_snapshot = [dict(row) for row in slot_rows]
                messages_snapshot = [dict(row) for row in message_rows]
            finally:
                conn.execute("COMMIT")
    except PBFTRecoveryError:
        raise
    except Exception as exc:
        raise PBFTRecoveryError(
            "could not capture a consistent source recovery snapshot"
        ) from exc

    if len(slots_snapshot) != last_executed:
        raise PBFTRecoveryError(
            "source executed history is incomplete or contains multiple "
            "views for a sequence"
        )

    by_sequence: dict[int, dict[str, Any]] = {}
    for row in slots_snapshot:
        sequence = row["sequence_number"]
        if sequence in by_sequence:
            raise PBFTRecoveryError(
                f"source has multiple executed slots at sequence {sequence}"
            )
        if not row["prepared"] or not row["committed"]:
            raise PBFTRecoveryError(
                f"source executed slot {sequence} lacks prepared/committed state"
            )
        by_sequence[sequence] = row

    parsed_messages: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for row in messages_snapshot:
        try:
            raw = json.loads(row["message_json"])
            message = validate_pbft_message(raw)
        except Exception as exc:
            raise PBFTRecoveryError(
                "source contains malformed signed PBFT evidence"
            ) from exc

        payload = message.payload
        expected_metadata = (
            message.type == row["message_type"]
            and message.sender == row["sender"]
            and payload.get("membership_epoch") == row["membership_epoch"]
            and payload.get("view") == row["view_number"]
            and payload.get("sequence") == row["sequence_number"]
            and payload.get("request_digest") == row["request_digest"]
        )
        if not expected_metadata:
            raise PBFTRecoveryError(
                "source PBFT message database metadata does not match "
                "its signed content"
            )

        expected_hash = hashlib.sha256(canonical_json(raw)).hexdigest()
        if row["message_hash"] != expected_hash:
            raise PBFTRecoveryError(
                "source PBFT message hash does not match signed content"
            )

        parsed_messages.append((raw, row))

    # Check the complete captured evidence before filtering it by slot.
    _check_equivocation([raw for raw, _ in parsed_messages])

    exported_slots: list[dict[str, Any]] = []

    for sequence in range(1, last_executed + 1):
        slot_row = by_sequence.get(sequence)
        if slot_row is None:
            raise PBFTRecoveryError(
                f"source executed history has a gap at sequence {sequence}"
            )

        try:
            pre_prepare = json.loads(slot_row["pre_prepare_json"])
            validated_pre_prepare = validate_pbft_message(pre_prepare)
        except Exception as exc:
            raise PBFTRecoveryError(
                f"source PRE-PREPARE is malformed at sequence {sequence}"
            ) from exc

        payload = validated_pre_prepare.payload
        view = slot_row["view_number"]
        digest = slot_row["request_digest"]

        if (
            validated_pre_prepare.type != PBFTMessageType.PRE_PREPARE.value
            or payload.get("membership_epoch") != membership.epoch
            or payload.get("view") != view
            or payload.get("sequence") != sequence
            or payload.get("request_digest") != digest
        ):
            raise PBFTRecoveryError(
                f"source PRE-PREPARE does not match slot {sequence}"
            )

        matching: dict[str, list[dict[str, Any]]] = {
            PBFTMessageType.PREPARE.value: [],
            PBFTMessageType.COMMIT.value: [],
        }

        for raw, row in parsed_messages:
            same_slot = (
                row["sequence_number"] == sequence
                and row["view_number"] == view
            )

            if not same_slot:
                continue

            if row["message_type"] == PBFTMessageType.PRE_PREPARE.value:
                if canonical_json(raw) != canonical_json(pre_prepare):
                    raise PBFTRecoveryError(
                        f"source has conflicting PRE-PREPARE evidence "
                        f"at sequence {sequence}"
                    )
                continue

            if row["request_digest"] != digest:
                raise PBFTRecoveryError(
                    f"source has conflicting signed evidence "
                    f"at sequence {sequence}"
                )

            if row["message_type"] in matching:
                matching[row["message_type"]].append(raw)

        exported_slots.append(
            {
                "pre_prepare": pre_prepare,
                "prepare_messages": matching[PBFTMessageType.PREPARE.value],
                "commit_messages": matching[PBFTMessageType.COMMIT.value],
            }
        )

    bundle = {
        "protocol": RECOVERY_PROTOCOL,
        "membership_epoch": membership.epoch,
        "source_replica_id": source_replica_id,
        "slots": exported_slots,
    }

    # Fail closed: an export is returned only after the same complete
    # cryptographic verification required by the destination installer.
    verify_recovery_bundle(bundle, membership)
    return bundle
