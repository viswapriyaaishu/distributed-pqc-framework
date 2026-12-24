
"""Standalone launcher for one persistent PBFT replica."""

from __future__ import annotations

import argparse
import base64
import json
import os
import sys
from pathlib import Path

import uvicorn

from dpqc.crypto import get_provider
from dpqc.pbft.authentication import ReplicaIdentity
from dpqc.pbft.membership import ReplicaMembership
from dpqc.pbft.consensus import PBFTConsensus
from dpqc.pbft.storage import PBFTStorage
from dpqc.pbft.repository import PBFTRepository
from dpqc.pbft.api import create_app


def load_identity(identity_path: Path) -> ReplicaIdentity:
    """Load an existing replica identity without generating new keys."""

    if not identity_path.is_file():
        raise FileNotFoundError(
            f"Replica identity file not found: {identity_path}"
        )

    data = json.loads(identity_path.read_text(encoding="utf-8"))

    required = {"replica_id", "algorithm", "public_key", "secret_key"}

    if not isinstance(data, dict) or set(data) != required:
        raise ValueError("Replica identity file has an invalid structure")

    if not isinstance(data["replica_id"], str) or not data["replica_id"].strip():
        raise ValueError("Invalid replica ID in identity file")

    if not isinstance(data["algorithm"], str):
        raise ValueError("Invalid algorithm in identity file")

    if not isinstance(data["public_key"], str):
        raise ValueError("Invalid public key encoding")

    if not isinstance(data["secret_key"], str):
        raise ValueError("Invalid secret key encoding")

    try:
        public_key = base64.b64decode(data["public_key"], validate=True)
        secret_key = base64.b64decode(data["secret_key"], validate=True)
    except Exception as exc:
        raise ValueError("Invalid base64 in replica identity file") from exc

    provider = get_provider(data["algorithm"])

    if len(public_key) != provider.get_public_key_size():
        raise ValueError("Replica public key has an incorrect length")

    if len(secret_key) != provider.get_secret_key_size():
        raise ValueError("Replica secret key has an incorrect length")

    # Prove that this private key corresponds to this public key.
    challenge = (
        b"DPQC-PBFT-IDENTITY-VALIDATION-V1:"
        + data["replica_id"].encode("utf-8")
    )

    signature = provider.sign(challenge, secret_key)

    if not provider.verify(challenge, signature, public_key):
        raise ValueError(
            "Replica public/private key pair validation failed"
        )

    return ReplicaIdentity(
        replica_id=data["replica_id"],
        algorithm=data["algorithm"],
        public_key=public_key,
        secret_key=secret_key,
    )


def load_auth_token(config_dir: Path) -> str:
    """Load the cluster token from local config, falling back to the environment."""

    token_path = config_dir / "auth-token.env"

    if token_path.is_file():
        entries = [
            line.strip()
            for line in token_path.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        ]

        values = [
            line.split("=", 1)[1]
            for line in entries
            if line.startswith("DPQC_PBFT_AUTH_TOKEN=")
        ]

        if len(values) != 1 or not values[0]:
            raise RuntimeError(
                "Authentication token file has an invalid structure"
            )

        return values[0]

    token = os.environ.get("DPQC_PBFT_AUTH_TOKEN")
    if token:
        return token

    raise RuntimeError(
        f"Authentication token not found: {token_path}"
    )


def load_membership(membership_path: Path) -> ReplicaMembership:
    """Load and validate the shared public membership configuration."""

    if not membership_path.is_file():
        raise FileNotFoundError(
            f"Membership file not found: {membership_path}"
        )

    data = json.loads(membership_path.read_text(encoding="utf-8"))

    if not isinstance(data, dict):
        raise ValueError("Membership configuration must be a JSON object")

    return ReplicaMembership.from_dict(data)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Start one DPQC PBFT replica"
    )

    parser.add_argument(
        "--replica-id",
        required=True,
        help="Replica identifier, e.g. replica-0",
    )

    parser.add_argument(
        "--config-dir",
        type=Path,
        default=Path(".local-pbft"),
        help="Directory containing membership.json and replica identities",
    )

    parser.add_argument(
        "--enable-recovery",
        action="store_true",
        help="Enable automatic verified PBFT state recovery from peers",
    )

    args = parser.parse_args()

    config_dir = args.config_dir.resolve()
    replica_dir = config_dir / args.replica_id

    membership_path = config_dir / "membership.json"
    identity_path = replica_dir / "replica-identity.json"

    # Load the public membership and this replica's private identity.
    membership = load_membership(membership_path)
    identity = load_identity(identity_path)

    if identity.replica_id != args.replica_id:
        raise ValueError("Identity file belongs to a different replica")

    member = membership.get(args.replica_id)

    if member.algorithm != identity.algorithm:
        raise ValueError("Identity algorithm does not match membership")

    if member.identity.public_key != identity.public_key:
        raise ValueError(
            "Identity public key does not match the membership public key"
        )

    # Each replica must use its own persistent database.
    database_path = replica_dir / "pbft.sqlite3"

    storage = PBFTStorage(database_path)

    try:
        repository = PBFTRepository(
            storage=storage,
            membership=membership,
            replica_id=args.replica_id,
        )

        consensus = PBFTConsensus(
            identity=identity,
            membership=membership,
            repository=repository,
        )

        # All replicas in this cluster must use the same transport token.
        auth_token = load_auth_token(config_dir)

        app = create_app(
            consensus,
            auth_token=auth_token,
            recovery_enabled=args.enable_recovery,
        )

        print()
        print("DPQC PBFT replica starting")
        print("--------------------------")
        print(f"Replica ID : {identity.replica_id}")
        print(f"Algorithm  : {identity.algorithm}")
        print(f"Endpoint   : http://{member.host}:{member.port}")
        print(f"Epoch      : {membership.epoch}")
        print(f"Replicas   : {len(membership.replicas)}")
        print(f"Fault bound: {membership.max_byzantine}")
        print(f"Database   : {database_path}")
        print("--------------------------")
        print("Private key material will not be displayed.")
        print()

        uvicorn.run(
            app,
            host=member.host,
            port=member.port,
            log_level="info",
        )

    finally:
        storage.close()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nPBFT replica stopped.")
    except Exception as exc:
        print(f"\nPBFT startup failed: {exc}", file=sys.stderr)
        raise SystemExit(1)
