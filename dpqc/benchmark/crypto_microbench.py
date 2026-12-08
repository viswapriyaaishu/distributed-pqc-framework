"""Phase 1 microbenchmark methodology, re-run through the Phase 2 provider
layer: 10 warm-ups, 15 batches x 100 iterations, median of batch means, SD of
batch means. Local only: no network, no Solana. Writes a NEW file (never
overwrites Phase 1 outputs).

    python -m dpqc.benchmark.crypto_microbench --out results/phase2_microbench
"""
from __future__ import annotations

import argparse
import csv
import json
import statistics
import time
from datetime import datetime, timezone
from pathlib import Path

from ..crypto import ALGORITHMS, get_provider
from ..sysinfo import machine_info

MESSAGE = b"Post-Quantum Cryptography for Solana Transactions"   # identical to Phase 1


def measure(op, warmups, batches, iters):
    for _ in range(warmups):
        op()
    means = []
    for _ in range(batches):
        s = []
        for _ in range(iters):
            t = time.perf_counter_ns()
            op()
            s.append((time.perf_counter_ns() - t) / 1e6)
        means.append(statistics.mean(s))
    return {"median_batch_mean_ms": statistics.median(means), "batch_mean_sd_ms": statistics.stdev(means),
            "mean_ms": statistics.mean(means), "min_batch_mean_ms": min(means), "max_batch_mean_ms": max(means)}


def run(warmups=10, batches=15, iters=100):
    rows = []
    for name in ALGORITHMS:
        p = get_provider(name)
        pk, sk = p.generate_keypair()
        sig = p.sign(MESSAGE, sk)
        assert p.verify(MESSAGE, sig, pk) and not p.verify(MESSAGE + b"x", sig, pk)
        row = {"algorithm": name, "batches": batches, "iterations_per_batch": iters, "warmup_operations": warmups,
               "public_key_bytes": len(pk), "secret_key_bytes": len(sk), "signature_bytes": len(sig)}
        ops = {"keygen": p.generate_keypair, "sign": lambda: p.sign(MESSAGE, sk), "verify": lambda: p.verify(MESSAGE, sig, pk)}
        for op_name, op in ops.items():
            for k, v in measure(op, warmups, batches, iters).items():
                row[f"{op_name}_{k}"] = round(v, 6)
        rows.append(row)
        print(f"{name:10s} keygen {row['keygen_median_batch_mean_ms']:.4f} ms  sign {row['sign_median_batch_mean_ms']:.4f} ms  "
              f"verify {row['verify_median_batch_mean_ms']:.4f} ms")
    return rows


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="results/phase2_microbench")
    ap.add_argument("--batches", type=int, default=15)
    ap.add_argument("--iterations", type=int, default=100)
    a = ap.parse_args(argv)
    rows = run(batches=a.batches, iters=a.iterations)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    machine = machine_info()
    machine["hostname"] = "benchmark-host"
    host = machine["hostname"]
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    csv_path = out / f"microbench_{host}_{stamp}.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    (out / f"microbench_{host}_{stamp}.env.json").write_text(json.dumps(
        {"timestamp_utc": stamp, "machine": machine, "message_bytes": len(MESSAGE),
         "note": "Phase 2 re-run of the Phase 1 methodology via dpqc.crypto providers; local only."}, indent=2), encoding="utf-8")
    print("wrote", csv_path)


if __name__ == "__main__":
    main()
