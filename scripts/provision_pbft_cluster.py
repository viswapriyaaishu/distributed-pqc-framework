
"""Provision a local four-replica DPQC PBFT cluster.

Private identities are stored under .local-pbft and must never be
committed or distributed. membership.json contains public keys only.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from dpqc.pbft.authentication import generate_replica_identity
from dpqc.pbft.membership import ReplicaMember, ReplicaMembership
from dpqc.distributed.serialization import b64e


ROOT = Path(__file__).resolve().parents[1]
OUTPUT_DIR = ROOT / ".local-pbft"
MEMBERSHIP_FILE = OUTPUT_DIR / "membership.json"

REPLICAS = [
    ("replica-0", "Ed25519", "127.0.0.1", 9301),
    ("replica-1", "ML-DSA-44", "127.0.0.1", 9302),
    ("replica-2", "ML-DSA-65", "127.0.0.1", 9303),
    ("replica-3", "ML-DSA-87", "127.0.0.1", 9304),
]


def write_private_identity(path: Path, identity) -> None:
    """Write a private identity file with restrictive permissions."""
    document = {
        "replica_id": identity.replica_id,
        "algorithm": identity.algorithm,
        "public_key": b64e(identity.public_key),
        "secret_key": b64e(identity.secret_key),
    }

    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    descriptor = os.open(path, flags, 0o600)

    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        json.dump(document, handle, indent=2)
        handle.write("\n")


def main() -> int:
    if OUTPUT_DIR.exists():
        print("ERROR: .local-pbft already exists.")
        print("Refusing to overwrite existing replica identities.")
        return 1

    OUTPUT_DIR.mkdir(mode=0o700, parents=True)

    identities = []
    members = []

    try:
        for replica_id, algorithm, host, port in REPLICAS:
            identity = generate_replica_identity(replica_id, algorithm)

            identity_path = (
                OUTPUT_DIR / replica_id / "replica-identity.json"
            )
            identity_path.parent.mkdir(mode=0o700)

            write_private_identity(identity_path, identity)

            identities.append(identity)
            members.append(
                ReplicaMember(
                    identity=identity.public_identity,
                    host=host,
                    port=port,
                )
            )

            print(f"Generated {replica_id} ({algorithm})")

        membership = ReplicaMembership(
            members,
            epoch=1,
            max_byzantine=1,
        )

        membership_document = membership.to_dict()
        MEMBERSHIP_FILE.write_text(
            json.dumps(membership_document, indent=2) + "\n",
            encoding="utf-8",
        )

        print("\nPBFT provisioning completed.")
        print(f"Membership: {MEMBERSHIP_FILE}")
        print("Replicas: 4")
        print("Maximum Byzantine faults configured: 1")
        print("Private keys were not printed.")

        return 0

    except Exception as exc:
        print(f"ERROR: provisioning failed: {exc}")
        print("Do not start replicas with incomplete provisioning.")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
