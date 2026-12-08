"""Workload generation + on-disk cache.

A Workload = list of signed transactions + ground truth. The cache file
(.jsonl.gz) stores public data only (public keys, messages, signatures,
expected_valid) - never secret keys. Re-using a cached workload guarantees that
baseline / 1..N workers / every policy verify the *identical* bytes."""
from __future__ import annotations

import gzip
import hashlib
import json
import os
import random
import time
from dataclasses import dataclass
from pathlib import Path

from ..client.signing_client import SigningClient
from ..client.transaction_generator import encode, make_transaction, tamper_message
from ..distributed.serialization import b64d, b64e
from .experiment_config import ExperimentConfig


@dataclass
class Transaction:
    tx_id: str
    algorithm: str
    public_key: bytes
    message: bytes
    signature: bytes
    created_at: float
    expected_valid: bool
    tamper: str | None = None


@dataclass
class Workload:
    workload_id: str
    key: dict
    transactions: list[Transaction]

    def stats(self) -> dict:
        n = len(self.transactions)
        return {"workload_id": self.workload_id, "n": n,
                "invalid": sum(1 for t in self.transactions if not t.expected_valid),
                "avg_message_bytes": sum(len(t.message) for t in self.transactions) / max(n, 1),
                "signature_bytes": len(self.transactions[0].signature) if n else 0,
                "public_key_bytes": len(self.transactions[0].public_key) if n else 0}


def workload_id_for(key: dict) -> str:
    digest = hashlib.sha256(json.dumps(key, sort_keys=True).encode()).hexdigest()[:10]
    return f"wl-{key['algorithm']}-{key['n']}-inv{key['invalid_pct']:g}-s{key['seed']}-{digest}"


def generate_workload(cfg: ExperimentConfig, signing_processes: int | None = None) -> Workload:
    key = cfg.workload_key()
    wid = workload_id_for(key)
    rng = random.Random(cfg.seed)
    n = cfg.n_transactions
    n_invalid = round(n * cfg.invalid_pct / 100.0)
    invalid_idx = set(rng.sample(range(n), n_invalid)) if n_invalid else set()
    signer = SigningClient(cfg.algorithm, cfg.num_signers)
    pks = signer.public_keys
    txs = [make_transaction(rng, i, wid) for i in range(n)]
    msgs = [encode(t) for t in txs]
    signer_idx = [rng.randrange(cfg.num_signers) for _ in range(n)]
    sigs = signer.sign_many(list(zip(signer_idx, msgs)), processes=signing_processes or (os.cpu_count() or 1))
    modes = cfg.tamper_modes or ["message"]
    out: list[Transaction] = []
    k = 0
    now = time.time()
    for i in range(n):
        msg, sig, tamper = msgs[i], sigs[i], None
        if i in invalid_idx:
            tamper = modes[k % len(modes)]
            k += 1
            if tamper == "message":
                msg = tamper_message(txs[i])                      # message changed after signing
            else:
                sig = sig[:-1] + bytes([sig[-1] ^ 0x01])          # flip one signature bit
        out.append(Transaction(txs[i]["tx_id"], cfg.algorithm, pks[signer_idx[i]], msg, sig,
                               now, i not in invalid_idx, tamper))
    return Workload(wid, key, out)


def save_workload(w: Workload, directory: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{w.workload_id}.jsonl.gz"
    tmp = path.with_suffix(".tmp")
    with gzip.open(tmp, "wt", encoding="utf-8") as f:
        f.write(json.dumps({"workload_id": w.workload_id, "key": w.key}) + "\n")
        for t in w.transactions:
            f.write(json.dumps({"tx_id": t.tx_id, "algorithm": t.algorithm, "pk": b64e(t.public_key),
                                "msg": b64e(t.message), "sig": b64e(t.signature), "created_at": t.created_at,
                                "expected_valid": t.expected_valid, "tamper": t.tamper}) + "\n")
    os.replace(tmp, path)
    return path


def load_workload(path: Path) -> Workload:
    with gzip.open(path, "rt", encoding="utf-8") as f:
        head = json.loads(f.readline())
        txs = []
        for line in f:
            d = json.loads(line)
            txs.append(Transaction(d["tx_id"], d["algorithm"], b64d(d["pk"]), b64d(d["msg"]), b64d(d["sig"]),
                                   d["created_at"], d["expected_valid"], d.get("tamper")))
    return Workload(head["workload_id"], head["key"], txs)


def get_workload(cfg: ExperimentConfig, directory: Path) -> tuple[Workload, bool]:
    """Returns (workload, loaded_from_cache)."""
    path = directory / f"{workload_id_for(cfg.workload_key())}.jsonl.gz"
    if cfg.reuse_workload and path.exists():
        return load_workload(path), True
    w = generate_workload(cfg)
    save_workload(w, directory)
    return w, False
