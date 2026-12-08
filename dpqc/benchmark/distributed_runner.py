"""Experiment-suite orchestrator (talks to a RUNNING coordinator over HTTP).

Experiments (see docs/EXPERIMENTAL_METHODOLOGY.md):
  A  local baseline            (kind=baseline)
  B/C single / multi worker    worker counts 1..N, same workload bytes
  D  algorithm comparison      loop over --algorithms
  E  network overhead          read from every distributed run (batches table)
  F  fault tolerance           --fault  (crash one worker mid-run; needs --enable-fault-injection on it)
  G  scheduling comparison     --policies

  python -m dpqc.benchmark.distributed_runner suite --coordinator-url http://IP:8000 \
      --algorithms Ed25519 ML-DSA-65 --n 5000 --worker-counts 1 2 3 --repeats 3 --policies round_robin random least_outstanding
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import statistics
import time
from pathlib import Path

from ..client.workload_submitter import CoordinatorClient
from ..config import load_settings
from ..crypto import ALGORITHMS

FIELDS = ["suite_id", "experiment_id", "experiment", "algorithm", "kind", "workers", "policy", "repeat", "n", "invalid_pct",
          "batch_size", "duration_s", "throughput_tps", "speedup", "parallel_efficiency", "verified", "failed_jobs",
          "verdict_mismatches", "crypto_median_ms", "crypto_p95_ms", "crypto_p99_ms", "service_median_ms",
          "service_p95_ms", "total_bytes", "network_overhead_ms_per_tx", "avg_rtt_ms", "deployment"]


def row_from(exp: dict, suite_id: str, label: str, repeat: int) -> dict:
    s, c = exp["summary"], exp["config"]
    net = s.get("network") or {}
    return {"suite_id": suite_id, "experiment_id": exp["experiment_id"], "experiment": label, "algorithm": c["algorithm"],
            "kind": c["kind"], "workers": s["num_workers"], "policy": s.get("scheduling_policy"), "repeat": repeat,
            "n": c["n_transactions"], "invalid_pct": c["invalid_pct"], "batch_size": c["batch_size"],
            "duration_s": s["duration_s"], "throughput_tps": s["throughput_tps"], "speedup": s.get("speedup"),
            "parallel_efficiency": s.get("parallel_efficiency"), "verified": s["verified"], "failed_jobs": s["failed_jobs"],
            "verdict_mismatches": s["verdict_mismatches"], "crypto_median_ms": s["crypto_latency_ms"]["median"],
            "crypto_p95_ms": s["crypto_latency_ms"]["p95"], "crypto_p99_ms": s["crypto_latency_ms"]["p99"],
            "service_median_ms": s["service_latency_ms"]["median"], "service_p95_ms": s["service_latency_ms"]["p95"],
            "total_bytes": net.get("total_bytes"), "network_overhead_ms_per_tx": net.get("network_overhead_ms_per_tx"),
            "avg_rtt_ms": net.get("avg_rtt_ms"), "deployment": exp["environment"].get("deployment_classification")}


def run_suite(a) -> list[dict]:
    s = load_settings(overrides={"coordinator_url": a.coordinator_url, "auth_token": a.token})
    c = CoordinatorClient(s.coordinator_url, s.auth_token)
    suite_id = a.suite_id or time.strftime("suite-%Y%m%d-%H%M%S")
    active = c.workers()
    max_w = a.max_workers or len([w for w in active if w["status"] == "ACTIVE"])
    counts = [n for n in (a.worker_counts or range(1, max_w + 1)) if n <= max_w]
    base = dict(n_transactions=a.n, invalid_pct=a.invalid_pct, seed=a.seed, num_signers=a.num_signers,
                batch_size=a.batch_size, suite_id=suite_id, request_timeout_s=a.timeout)
    rows: list[dict] = []

    def go(label, repeat, **cfg):
        if cfg.get("kind") == "distributed":      # a previous fault run may have left a worker recovering
            c.wait_for_workers(max(counts), timeout=60)
        e = c.run({**base, "name": f"{label}", **cfg}, on_progress=None)
        if e["status"] != "COMPLETED":
            print(f"  ! {label} FAILED: {e.get('error')}")
            return
        r = row_from(e, suite_id, label, repeat)
        rows.append(r)
        print(f"  {label:34s} alg={r['algorithm']:10s} w={r['workers']} dur={r['duration_s']:.3f}s tps={r['throughput_tps']:.0f} "
              f"speedup={r['speedup'] if r['speedup'] is None else round(r['speedup'], 3)} mism={r['verdict_mismatches']} fail={r['failed_jobs']}")

    for alg in a.algorithms:
        print(f"== {alg}")
        for rep in range(a.repeats):
            go("A-baseline", rep, kind="baseline", algorithm=alg)
            for n in counts:                                              # B + C (+D by outer loop)
                go(f"C-workers-{n}", rep, kind="distributed", algorithm=alg, num_workers=n,
                   scheduling_policy=a.default_policy)
            for pol in (a.policies or []):                                # G
                go(f"G-policy-{pol}", rep, kind="distributed", algorithm=alg, num_workers=max(counts),
                   scheduling_policy=pol)
        if a.fault and max(counts) >= 2:                                  # F (single run, not averaged)
            go(f"F-fault-{a.fault_mode}", 0, kind="distributed", algorithm=alg, num_workers=max(counts),
               scheduling_policy=a.default_policy, request_timeout_s=min(a.timeout, 5),
               fault={"mode": a.fault_mode, "after_completed_jobs": max(1, a.n // 4), "duration_s": 3.0})
    out = Path(a.out) / suite_id
    out.mkdir(parents=True, exist_ok=True)
    with (out / "suite_runs.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)
    write_median_table(rows, out / "suite_medians.csv")
    (out / "suite_args.json").write_text(json.dumps(vars(a) | {"token": "<redacted>"}, indent=2, default=str), encoding="utf-8")
    print("wrote", out)
    return rows


def write_median_table(rows: list[dict], path: Path) -> None:
    groups: dict[tuple, list[dict]] = {}
    for r in rows:
        groups.setdefault((r["experiment"], r["algorithm"], r["workers"], r["policy"]), []).append(r)
    cols = ["experiment", "algorithm", "workers", "policy", "repeats", "duration_s_median", "duration_s_stdev",
            "throughput_tps_median", "speedup_median", "parallel_efficiency_median", "network_overhead_ms_per_tx_median"]
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        for (exp, alg, wk, pol), rs in groups.items():
            def med(k):
                v = [x[k] for x in rs if x[k] is not None]
                return statistics.median(v) if v else None
            d = [x["duration_s"] for x in rs]
            w.writerow({"experiment": exp, "algorithm": alg, "workers": wk, "policy": pol, "repeats": len(rs),
                        "duration_s_median": med("duration_s"), "duration_s_stdev": statistics.stdev(d) if len(d) > 1 else None,
                        "throughput_tps_median": med("throughput_tps"), "speedup_median": med("speedup"),
                        "parallel_efficiency_median": med("parallel_efficiency"),
                        "network_overhead_ms_per_tx_median": med("network_overhead_ms_per_tx")})


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("suite")
    s.add_argument("--coordinator-url")
    s.add_argument("--token")
    s.add_argument("--algorithms", nargs="+", default=list(ALGORITHMS), choices=list(ALGORITHMS))
    s.add_argument("--n", type=int, default=1000)
    s.add_argument("--invalid-pct", type=float, default=5.0)
    s.add_argument("--seed", type=int, default=12345)
    s.add_argument("--num-signers", type=int, default=16)
    s.add_argument("--batch-size", type=int, default=10)
    s.add_argument("--worker-counts", type=int, nargs="*")
    s.add_argument("--max-workers", type=int)
    s.add_argument("--repeats", type=int, default=3)
    s.add_argument("--policies", nargs="*", default=[])
    s.add_argument("--default-policy", default="least_outstanding")
    s.add_argument("--fault", action="store_true")
    s.add_argument("--fault-mode", default="partition", choices=["partition", "drop", "crash"],
                   help="partition (default) self-heals; crash kills the worker process (restart it manually afterwards)")
    s.add_argument("--timeout", type=float, default=30.0)
    s.add_argument("--suite-id")
    s.add_argument("--out", default="results/suites")
    a = ap.parse_args(argv)
    run_suite(a)


if __name__ == "__main__":
    main()
