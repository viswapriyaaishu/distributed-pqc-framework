
"""FastAPI transport service for one PBFT replica.

The consensus engine remains independent of HTTP transport.
Each replica exposes its own API and broadcasts only newly generated
outgoing protocol messages to the other configured replicas.
"""
from __future__ import annotations

import asyncio
import hmac
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlsplit

import httpx
from fastapi import FastAPI, Header, HTTPException
from pydantic import ValidationError

from .consensus import (
    PBFTConsensus,
    PBFTConsensusError,
    PBFTProtocolViolation,
    PBFTSafetyViolation,
)
from .messages import TransactionRequest
from .repository import PBFTRepositoryError
from .recovery import (
    PBFTRecoveryError,
    build_recovery_bundle,
    install_verified_recovery,
    verify_recovery_bundle,
)


def create_app(
    consensus: PBFTConsensus,
    *,
    auth_token: str | None = None,
    request_timeout: float = 2.0,
    broadcast_attempts: int = 2,
    broadcast_enabled: bool = True,
    recovery_enabled: bool = False,
    recovery_interval: float = 5.0,
    recovery_max_interval: float = 60.0,
) -> FastAPI:
    """Create an HTTP service for one configured PBFT replica."""

    if not isinstance(consensus, PBFTConsensus):
        raise TypeError("consensus must be a PBFTConsensus instance")

    if (
        isinstance(request_timeout, bool)
        or not isinstance(request_timeout, (int, float))
        or request_timeout <= 0
    ):
        raise ValueError("request_timeout must be a positive number")

    if (
        isinstance(broadcast_attempts, bool)
        or not isinstance(broadcast_attempts, int)
        or broadcast_attempts < 1
    ):
        raise ValueError("broadcast_attempts must be at least one")

    if not isinstance(broadcast_enabled, bool):
        raise TypeError("broadcast_enabled must be a boolean")

    if not isinstance(recovery_enabled, bool):
        raise TypeError("recovery_enabled must be a boolean")

    for name, value in (
        ("recovery_interval", recovery_interval),
        ("recovery_max_interval", recovery_max_interval),
    ):
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or value <= 0
        ):
            raise ValueError(f"{name} must be a positive number")

    if recovery_max_interval < recovery_interval:
        raise ValueError(
            "recovery_max_interval must be at least recovery_interval"
        )

    if auth_token is not None and (
        not isinstance(auth_token, str) or not auth_token
    ):
        raise ValueError("auth_token must be a non-empty string or None")

    app = FastAPI(
        title="DPQC PBFT Replica",
        version="1.0.0",
        description="Authenticated PBFT replica transport and execution API.",
    )

    # Serialize local consensus transitions. Network requests happen
    # after releasing this lock.
    transition_lock = asyncio.Lock()

    # Recovery is opt-in. When enabled, consensus traffic remains gated
    # until the background synchronizer verifies a peer history.
    app.state.recovery_enabled = recovery_enabled
    app.state.recovery_ready = not recovery_enabled
    app.state.recovery_last_error = None
    app.state.recovery_last_success = None


    async def recovery_loop() -> None:
        """Continuously fetch, verify, compare, and install peer history."""
        delay = float(recovery_interval)

        while True:
            try:
                candidates: list[tuple[dict[str, Any], dict[str, Any]]] = []
                peer_errors: list[str] = []

                peers = [
                    member
                    for member in consensus.membership.replicas
                    if member.replica_id != consensus.replica_id
                ]

                async with httpx.AsyncClient(
                    timeout=request_timeout,
                    trust_env=False,
                ) as client:
                    for peer in peers:
                        if (
                            not isinstance(peer.host, str)
                            or not peer.host.strip()
                            or any(char in peer.host for char in "/?#@")
                            or isinstance(peer.port, bool)
                            or not isinstance(peer.port, int)
                            or not 1 <= peer.port <= 65535
                        ):
                            peer_errors.append(
                                f"{peer.replica_id}: invalid peer address"
                            )
                            continue

                        url = (
                            f"http://{peer.host}:{peer.port}/recovery/bundle"
                        )
                        headers: dict[str, str] = {}
                        if auth_token is not None:
                            headers["X-DPQC-PBFT-Token"] = auth_token

                        try:
                            response = await client.get(
                                url,
                                headers=headers,
                            )
                            if response.status_code != 200:
                                peer_errors.append(
                                    f"{peer.replica_id}: HTTP "
                                    f"{response.status_code}"
                                )
                                continue

                            bundle = response.json()
                            verified = verify_recovery_bundle(
                                bundle,
                                consensus.membership,
                            )

                            if (
                                verified["source_replica_id"]
                                != peer.replica_id
                            ):
                                peer_errors.append(
                                    f"{peer.replica_id}: source identity "
                                    "does not match contacted peer"
                                )
                                continue

                            candidates.append((bundle, verified))

                        except Exception as exc:
                            peer_errors.append(
                                f"{peer.replica_id}: {str(exc)[:200]}"
                            )

                if not candidates:
                    raise RuntimeError(
                        "No peer supplied a verifiable recovery history. "
                        + "; ".join(peer_errors[:5])
                    )

                # Every pair of valid histories must agree on their
                # overlapping sequence digests. A conflict is fatal.
                for index, (_, left) in enumerate(candidates):
                    for _, right in candidates[index + 1:]:
                        for left_slot, right_slot in zip(
                            left["slots"],
                            right["slots"],
                        ):
                            if (
                                left_slot["sequence"]
                                != right_slot["sequence"]
                                or left_slot["request_digest"]
                                != right_slot["request_digest"]
                            ):
                                raise PBFTRecoveryError(
                                    "conflicting verified peer histories "
                                    f"at sequence {left_slot['sequence']}"
                                )

                local_state = consensus.repository.get_state()
                local_last = int(local_state["last_executed"])

                # If local history exists, independently verify and compare
                # it before accepting any remote extension.
                if local_last > 0:
                    local_bundle = build_recovery_bundle(
                        consensus.repository,
                        consensus.replica_id,
                    )
                    local_verified = verify_recovery_bundle(
                        local_bundle,
                        consensus.membership,
                    )

                    for _, remote in candidates:
                        for local_slot, remote_slot in zip(
                            local_verified["slots"],
                            remote["slots"],
                        ):
                            if (
                                local_slot["sequence"]
                                != remote_slot["sequence"]
                                or local_slot["request_digest"]
                                != remote_slot["request_digest"]
                            ):
                                raise PBFTRecoveryError(
                                    "local and peer histories conflict "
                                    f"at sequence {local_slot['sequence']}"
                                )

                eligible = [
                    item
                    for item in candidates
                    if item[1]["last_sequence"] >= local_last
                ]

                if not eligible:
                    if not app.state.recovery_ready:
                        raise RuntimeError(
                            "No verified peer history reaches the local "
                            f"executed sequence {local_last}."
                        )
                else:
                    selected_bundle, selected = max(
                        eligible,
                        key=lambda item: item[1]["last_sequence"],
                    )

                    async with transition_lock:
                        app.state.recovery_ready = False
                        result = install_verified_recovery(
                            selected_bundle,
                            consensus.membership,
                            consensus.storage,
                            consensus.replica_id,
                        )
                        app.state.recovery_last_success = (
                            datetime.now(timezone.utc).isoformat()
                        )
                        app.state.recovery_last_error = None
                        app.state.recovery_ready = True

                app.state.recovery_last_success = (
                    datetime.now(timezone.utc).isoformat()
                )
                app.state.recovery_last_error = None
                app.state.recovery_ready = True
                delay = float(recovery_interval)

            except PBFTRecoveryError as exc:
                # A verified-history conflict or failed atomic installation
                # must never be treated as an ordinary network outage.
                app.state.recovery_ready = False
                app.state.recovery_last_error = str(exc)[:500]
                delay = min(
                    max(delay * 2, recovery_interval),
                    recovery_max_interval,
                )

            except Exception as exc:
                # Preserve readiness after ordinary outages once the replica
                # has completed its initial verified synchronization.
                app.state.recovery_last_error = str(exc)[:500]
                delay = min(
                    max(delay * 2, recovery_interval),
                    recovery_max_interval,
                )

            await asyncio.sleep(delay)

    @asynccontextmanager
    async def recovery_lifespan(_app: FastAPI):
        task: asyncio.Task[None] | None = None

        if recovery_enabled:
            task = asyncio.create_task(recovery_loop())

        try:
            yield
        finally:
            if task is not None:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass

    def authorize(token: str | None) -> None:
        if auth_token is None:
            return

        if token is None or not hmac.compare_digest(token, auth_token):
            raise HTTPException(
                status_code=401,
                detail="Invalid or missing PBFT transport token.",
            )


    def require_recovery_ready() -> None:
        if not app.state.recovery_ready:
            raise HTTPException(
                status_code=503,
                detail="Replica is waiting for verified PBFT recovery.",
                headers={"Retry-After": "5"},
            )

    async def broadcast(
        messages: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Deliver newly generated messages with bounded retries.

        This is best-effort delivery, not a durable network outbox.
        """
        if not broadcast_enabled or not messages:
            return []

        results: list[dict[str, Any]] = []

        peers = [
            member
            for member in consensus.membership.replicas
            if member.replica_id != consensus.replica_id
        ]

        async with httpx.AsyncClient(
            timeout=request_timeout,
            trust_env=False,
        ) as client:
            for peer in peers:
                # Membership host values must be valid hostnames or IPs,
                # not URLs containing arbitrary paths or schemes.
                if (
                    not isinstance(peer.host, str)
                    or not peer.host.strip()
                    or any(char in peer.host for char in "/?#@")
                ):
                    results.append({
                        "peer": peer.replica_id,
                        "message_type": None,
                        "delivered": False,
                        "attempts": 0,
                        "error": "Invalid peer host configuration.",
                    })
                    continue

                url = f"http://{peer.host}:{peer.port}/messages"

                for message in messages:
                    delivered = False
                    last_error: str | None = None
                    attempts_used = 0

                    for attempt in range(1, broadcast_attempts + 1):
                        attempts_used = attempt
                        headers: dict[str, str] = {}

                        if auth_token is not None:
                            headers["X-DPQC-PBFT-Token"] = auth_token

                        try:
                            response = await client.post(
                                url,
                                json=message,
                                headers=headers,
                            )

                            if 200 <= response.status_code < 300:
                                delivered = True
                                break

                            last_error = (
                                f"HTTP {response.status_code}: "
                                f"{response.text[:300]}"
                            )

                        except httpx.HTTPError as exc:
                            last_error = str(exc)

                    results.append({
                        "peer": peer.replica_id,
                        "message_type": message.get("type"),
                        "delivered": delivered,
                        "attempts": attempts_used,
                        "error": None if delivered else last_error,
                    })

        return results

    def execute_ready() -> list[dict[str, Any]]:
        """Execute locally committed slots in contiguous sequence order."""
        executed: list[dict[str, Any]] = []

        while True:
            state = consensus.repository.get_state()
            next_sequence = state["last_executed"] + 1

            rows = consensus.storage.query(
                """
                SELECT view_number, sequence_number, request_digest
                FROM pbft_slots
                WHERE sequence_number = ?
                  AND committed = 1
                  AND executed = 0
                ORDER BY view_number DESC
                """,
                (next_sequence,),
            )

            if not rows:
                break

            # Different committed digests for one sequence indicate a
            # safety violation. Never choose one arbitrarily.
            digests = {row["request_digest"] for row in rows}
            if len(digests) != 1:
                raise PBFTSafetyViolation(
                    "Conflicting committed request digests found "
                    f"for sequence {next_sequence}."
                )

            # Identical committed requests across views represent the
            # same logical sequence. Execute one locally.
            slot = rows[0]

            result = consensus.execute_committed(
                slot["view_number"],
                slot["sequence_number"],
            )

            executed.append({
                "view": slot["view_number"],
                "sequence": slot["sequence_number"],
                "result": result,
            })

        return executed

    def protocol_error(exc: Exception) -> HTTPException:
        if isinstance(exc, PBFTSafetyViolation):
            return HTTPException(status_code=409, detail=str(exc))

        if isinstance(exc, PBFTProtocolViolation):
            return HTTPException(status_code=400, detail=str(exc))

        if isinstance(exc, PBFTConsensusError):
            return HTTPException(status_code=409, detail=str(exc))

        if isinstance(exc, PBFTRepositoryError):
            return HTTPException(status_code=409, detail=str(exc))

        return HTTPException(
            status_code=400,
            detail=f"PBFT request could not be processed: {exc}",
        )

    @app.get("/health")
    async def health() -> dict[str, Any]:
        state = consensus.repository.get_state()

        ready = app.state.recovery_ready

        return {
            "status": "healthy" if ready else "recovering",
            "ready": ready,
            "recovery_enabled": app.state.recovery_enabled,
            "recovery_last_error": app.state.recovery_last_error,
            "recovery_last_success": app.state.recovery_last_success,
            "protocol": "DPQC-PBFT",
            "replica_id": consensus.replica_id,
            "membership_epoch": consensus.membership.epoch,
            "replica_count": len(consensus.membership.replicas),
            "current_view": state["current_view"],
        }

    @app.get("/state")
    async def get_state(
        token: str | None = Header(
            default=None,
            alias="X-DPQC-PBFT-Token",
        ),
    ) -> dict[str, Any]:
        authorize(token)

        state = consensus.repository.get_state()

        return {
            "replica_id": consensus.replica_id,
            "membership_epoch": consensus.membership.epoch,
            **state,
        }

    @app.get("/recovery/bundle")
    async def export_recovery_bundle(
        token: str | None = Header(
            default=None,
            alias="X-DPQC-PBFT-Token",
        ),
    ) -> dict[str, Any]:
        authorize(token)

        try:
            bundle = build_recovery_bundle(
                consensus.repository,
                consensus.replica_id,
            )
            return bundle
        except PBFTRecoveryError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/recovery/install")
    async def install_recovery_bundle(
        bundle: dict[str, Any],
        token: str | None = Header(
            default=None,
            alias="X-DPQC-PBFT-Token",
        ),
    ) -> dict[str, Any]:
        authorize(token)

        try:
            async with transition_lock:
                result = install_verified_recovery(
                    bundle,
                    consensus.membership,
                    consensus.storage,
                    consensus.replica_id,
                )

            return {
                "accepted": True,
                "replica_id": consensus.replica_id,
                **result,
            }
        except PBFTRecoveryError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/proposals")
    async def submit_proposal(
        request: TransactionRequest,
        token: str | None = Header(
            default=None,
            alias="X-DPQC-PBFT-Token",
        ),
    ) -> dict[str, Any]:
        authorize(token)
        require_recovery_ready()


        try:
            async with transition_lock:
                transition = consensus.propose(request)
                executed = execute_ready()

            deliveries = await broadcast(transition.outgoing)

            return {
                "accepted": transition.accepted,
                "phase": transition.phase,
                "duplicate": transition.duplicate,
                "replica_id": consensus.replica_id,
                "outgoing_count": len(transition.outgoing),
                "deliveries": deliveries,
                "executed": executed,
            }

        except (
            PBFTConsensusError,
            PBFTRepositoryError,
        ) as exc:
            raise protocol_error(exc) from exc

        except ValidationError as exc:
            raise HTTPException(
                status_code=422,
                detail=exc.errors(include_url=False),
            ) from exc

    @app.post("/view-changes/{target_view}")
    async def initiate_view_change(
        target_view: int,
        token: str | None = Header(
            default=None,
            alias="X-DPQC-PBFT-Token",
        ),
    ) -> dict[str, Any]:
        authorize(token)
        require_recovery_ready()


        if target_view < 1:
            raise HTTPException(
                status_code=422,
                detail="Target view must be a positive integer.",
            )

        try:
            async with transition_lock:
                transition = consensus.initiate_view_change(target_view)

            deliveries = await broadcast(transition.outgoing)

            return {
                "accepted": transition.accepted,
                "phase": transition.phase,
                "duplicate": transition.duplicate,
                "replica_id": consensus.replica_id,
                "target_view": target_view,
                "outgoing_count": len(transition.outgoing),
                "deliveries": deliveries,
                "reason": transition.reason,
            }

        except (
            PBFTConsensusError,
            PBFTRepositoryError,
            ValueError,
        ) as exc:
            raise protocol_error(exc) from exc

    @app.post("/checkpoints/{sequence}")
    async def create_checkpoint(
        sequence: int,
        token: str | None = Header(
            default=None,
            alias="X-DPQC-PBFT-Token",
        ),
    ) -> dict[str, Any]:
        authorize(token)
        require_recovery_ready()


        if sequence < 1:
            raise HTTPException(
                status_code=422,
                detail="Checkpoint sequence must be positive.",
            )

        try:
            async with transition_lock:
                transition = consensus.create_checkpoint(sequence)

            deliveries = await broadcast(transition.outgoing)

            rows = consensus.storage.query(
                """
                SELECT sequence_number, state_digest, stable
                FROM pbft_checkpoints
                WHERE sequence_number = ?
                """,
                (sequence,),
            )

            checkpoint = rows[0] if rows else None

            return {
                "accepted": transition.accepted,
                "phase": transition.phase,
                "duplicate": transition.duplicate,
                "replica_id": consensus.replica_id,
                "sequence": sequence,
                "outgoing_count": len(transition.outgoing),
                "deliveries": deliveries,
                "stable": bool(checkpoint and checkpoint["stable"]),
                "state_digest": (
                    checkpoint["state_digest"] if checkpoint else None
                ),
                "reason": transition.reason,
            }

        except (
            PBFTConsensusError,
            PBFTRepositoryError,
            ValueError,
        ) as exc:
            raise protocol_error(exc) from exc

    @app.post("/messages")
    async def receive_message(
        message: dict[str, Any],
        token: str | None = Header(
            default=None,
            alias="X-DPQC-PBFT-Token",
        ),
    ) -> dict[str, Any]:
        authorize(token)
        require_recovery_ready()


        try:
            async with transition_lock:
                transition = consensus.receive(message)
                executed = execute_ready()

            # Broadcast only newly generated messages.
            # Never rebroadcast the incoming message itself.
            deliveries = await broadcast(transition.outgoing)

            return {
                "accepted": transition.accepted,
                "phase": transition.phase,
                "duplicate": transition.duplicate,
                "replica_id": consensus.replica_id,
                "outgoing_count": len(transition.outgoing),
                "deliveries": deliveries,
                "executed": executed,
            }

        except (
            PBFTConsensusError,
            PBFTRepositoryError,
        ) as exc:
            raise protocol_error(exc) from exc

        except ValidationError as exc:
            raise HTTPException(
                status_code=422,
                detail=exc.errors(include_url=False),
            ) from exc

    app.router.lifespan_context = recovery_lifespan
    return app
