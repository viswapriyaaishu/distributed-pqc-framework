"""Synthetic Solana-STYLE transaction descriptions (canonical JSON).

Preserves the Phase 1 approach (sender/recipient/amount_lamports, canonical
sorted-key JSON) and adds a unique tx_id + nonce. These are NOT native Solana
transactions (no Solana wire format, no recent-blockhash semantics)."""
from __future__ import annotations

import random

from ..distributed.serialization import canonical_json

_B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def _fake_address(rng: random.Random) -> str:
    return "".join(rng.choice(_B58) for _ in range(44))


def make_transaction(rng: random.Random, index: int, experiment_tag: str) -> dict:
    return {
        "network": "local-solana-style-testbed",
        "tx_id": f"{experiment_tag}-tx{index:07d}",
        "nonce": rng.getrandbits(64),
        "sender": _fake_address(rng),
        "recipient": _fake_address(rng),
        "amount_lamports": rng.randint(1, 10_000_000_000),
    }


def encode(tx: dict) -> bytes:
    return canonical_json(tx)


def tamper_message(tx: dict) -> bytes:
    """Change the amount WITHOUT re-signing (Phase 1 tamper test). Returns new canonical bytes."""
    changed = {**tx, "amount_lamports": tx["amount_lamports"] + 1_000_000_000}
    return canonical_json(changed)
