"""Experiment A - sequential single-machine baseline.

Uses the SAME verification function as the worker (base64 decode + verify),
so the baseline and the distributed path perform identical cryptographic work;
the baseline simply has no network, JSON transport or queueing.

Standalone CLI (run it on ANY laptop to get that machine's baseline):
    python -m dpqc.benchmark.local_baseline --algorithm ML-DSA-65 --n 1000 --invalid-pct 5
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from ..distributed.serialization import b64e
from ..worker.verification_engine import verify_job
from .experiment_config import ExperimentConfig
from .metrics import ResourceSampler, latency_stats, throughput
from .workload_generator import Workload, get_workload


def payloads_from_workload(wl: Workload, experiment_id: str) -> list[dict]:
    """Wire-format job payloads (exactly what a worker would receive)."""
    return [{"job_id": f"{experiment_id}-{i:06d}", "experiment_id": experiment_id, "tx_id": t.tx_id,
             "algorithm": t.algorithm, "public_key_b64": b64e(t.public_key), "message_b64": b64e(t.message),
             "signature_b64": b64e(t.signature)} for i, t in enumerate(wl.transactions)]


def run_sequential(payloads: list[dict]) -> dict:
    """Returns timing + per-job outcomes. Duration covers only the verify loop."""
    results, per_job_ns = [], []
    with ResourceSampler() as sampler:
        t0 = time.perf_counter_ns()
        for p in payloads:
            s = time.perf_counter_ns()
            results.append(verify_job(p))
            per_job_ns.append(time.perf_counter_ns() - s)
        duration_ns = time.perf_counter_ns() - t0
    return {"results": results, "per_job_service_ns": per_job_ns, "duration_s": duration_ns / 1e9,
            "resources": sampler.summary()}


def main(argv=None):
    ap = argparse.ArgumentParser(description="Sequential local verification baseline")
    ap.add_argument("--algorithm", default="Ed25519")
    ap.add_argument("--n", type=int, default=1000)
    ap.add_argument("--invalid-pct", type=float, default=0.0)
    ap.add_argument("--seed", type=int, default=12345)
    ap.add_argument("--num-signers", type=int, default=16)
    ap.add_argument("--workload-dir", default="results/workloads")
    ap.add_argument("--out", help="optional JSON output path")
    a = ap.parse_args(argv)
    cfg = ExperimentConfig(name="cli-baseline", kind="baseline", algorithm=a.algorithm, n_transactions=a.n,
                           invalid_pct=a.invalid_pct, seed=a.seed, num_signers=a.num_signers)
    wl, cached = get_workload(cfg, Path(a.workload_dir))
    out = run_sequential(payloads_from_workload(wl, "cli"))
    res = out["results"]
    ok = sum(1 for r, t in zip(res, wl.transactions) if (r["status"] == "ACCEPTED") == t.expected_valid)
    verified = sum(1 for r in res if r["status"] in ("ACCEPTED", "REJECTED"))
    summary = {"workload_id": wl.workload_id, "cached_workload": cached, "n": len(res), "verified": verified,
               "correct_verdicts": ok, "duration_s": out["duration_s"],
               "throughput_tps": throughput(verified, out["duration_s"]),
               "crypto_latency_ms": latency_stats([r["verify_ns"] / 1e6 for r in res]),
               "service_latency_ms": latency_stats([x / 1e6 for x in out["per_job_service_ns"]]),
               "resources": out["resources"]}
    print(json.dumps(summary, indent=2))
    if a.out:
        Path(a.out).write_text(json.dumps(summary, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
