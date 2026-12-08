"""Generates Markdown result tables FROM STORED DATA ONLY (SQLite + CSVs).
    python -m dpqc.benchmark.report --results results/phase2_localhost_validation --out REPORT.md
"""
from __future__ import annotations

import argparse
import csv
import json
import statistics
from pathlib import Path

from ..storage.database import Database
from ..storage.repository import Repository


def md(headers, rows):
    out = ["| " + " | ".join(headers) + " |", "|" + "|".join("---" for _ in headers) + "|"]
    out += ["| " + " | ".join("" if c is None else (f"{c:.4g}" if isinstance(c, float) else str(c)) for c in r) + " |" for r in rows]
    return "\n".join(out)


def build(results: Path, microbench_dir: Path | None) -> str:
    repo = Repository(Database(results / "dpqc.sqlite3"))
    exps = [e for e in repo.list_experiments(limit=100000) if e["status"] == "COMPLETED"]
    parts = []
    envs = [e.get("environment", {}) for e in exps if e.get("environment")]
    if envs:
        c = envs[0]["coordinator"]
        parts.append(f"**Coordinator machine:** {c['hostname']} | {c['os']} | {c['cpu_model']} | logical CPUs {c['cpu_count_logical']} | "
                     f"RAM {c['ram_total_mb']} MB | Python {c['python']} | libs {c['libraries']}")
        classes = sorted({e["deployment_classification"] for e in envs})
        parts.append("**Deployment classification(s):** " + "; ".join(classes))
    parts.append(f"**Completed experiments in database:** {len(exps)} "
                 f"(baseline {sum(e['kind']=='baseline' for e in exps)}, distributed {sum(e['kind']=='distributed' for e in exps)})")

    # --- medians across repeats
    groups: dict[tuple, list[dict]] = {}
    for e in exps:
        s, c = e["summary"], e["config"]
        key = (c["algorithm"], c["name"], s["num_workers"], s.get("scheduling_policy"))
        groups.setdefault(key, []).append(e)
    rows = []
    for (alg, name, w, pol), es in sorted(groups.items()):
        d = [x["summary"]["duration_s"] for x in es]
        t = [x["summary"]["throughput_tps"] for x in es]
        sp = [x["summary"].get("speedup") for x in es if x["summary"].get("speedup") is not None]
        ef = [x["summary"].get("parallel_efficiency") for x in es if x["summary"].get("parallel_efficiency") is not None]
        rows.append([alg, name, w, pol or "-", len(es), statistics.median(d), statistics.stdev(d) if len(d) > 1 else None,
                     statistics.median(t), statistics.median(sp) if sp else None, statistics.median(ef) if ef else None,
                     sum(x["summary"]["verdict_mismatches"] for x in es), sum(x["summary"]["failed_jobs"] for x in es)])
    parts.append("### Experiment medians (A baseline, C worker counts, G policies, F fault)\n" + md(
        ["algorithm", "experiment", "workers", "policy", "runs", "duration s (median)", "duration s (sd)", "throughput tx/s (median)",
         "speedup (median)", "efficiency (median)", "verdict mismatches", "failed jobs"], rows))

    # --- latency + network per algorithm (distributed runs with 3 workers, least_outstanding)
    rows = []
    from ..crypto import ALGORITHMS
    for alg in ALGORITHMS:
        es = [e for e in exps if e["kind"] == "distributed" and e["config"]["algorithm"] == alg and e["config"]["name"] == "C-workers-3"]
        bs = [e for e in exps if e["kind"] == "baseline" and e["config"]["algorithm"] == alg]
        if not es:
            continue
        m = lambda f: statistics.median([f(e["summary"]) for e in es])
        rows.append([alg, m(lambda s: s["crypto_latency_ms"]["median"]), m(lambda s: s["crypto_latency_ms"]["p95"]),
                     m(lambda s: s["crypto_latency_ms"]["p99"]), m(lambda s: s["service_latency_ms"]["median"]),
                     m(lambda s: s["service_latency_ms"]["p95"]), m(lambda s: s["network"]["request_bytes_per_tx"]),
                     m(lambda s: s["network"]["response_bytes_per_tx"]), m(lambda s: s["network"]["total_bytes"]) / 1e6,
                     m(lambda s: s["network"]["network_overhead_ms_per_tx"]),
                     statistics.median([b["summary"]["service_latency_ms"]["median"] for b in bs]) if bs else None])
    parts.append("### Latency separation and network cost (3 worker processes, batch size 10)\n" + md(
        ["algorithm", "crypto-only median ms", "crypto p95", "crypto p99", "end-to-end (batch RTT) median ms", "e2e p95 ms",
         "request B/tx", "response B/tx", "total MB", "network overhead ms/tx", "baseline decode+verify median ms"], rows))

    # --- fault runs
    rows = []
    for e in exps:
        if e["config"]["name"].startswith("F-"):
            ft = e["summary"]["fault_tolerance"]
            rows.append([e["config"]["algorithm"], e["config"]["fault"]["mode"], ft["worker_failures_detected"], ft["failed_batches"],
                         ft["jobs_requiring_reassignment"], ft["jobs_recovered"], ft["jobs_permanently_failed"], ft["retry_attempts"],
                         ft["recovery_time_s"], e["summary"]["verdict_mismatches"]])
    if rows:
        parts.append("### Fault tolerance (worker partitioned after 25% of jobs complete)\n" + md(
            ["algorithm", "fault", "worker failures detected", "failed batches", "jobs reassigned", "jobs recovered",
             "jobs permanently failed", "retry attempts", "recovery time s", "verdict mismatches"], rows))

    # --- per-worker utilisation for 3-worker runs
    rows = []
    for e in exps:
        if e["config"]["name"] == "C-workers-3" and e["config"]["algorithm"] == "ML-DSA-65":
            for w in e["summary"]["per_worker"]:
                rows.append([e["experiment_id"], w["worker_id"], w["jobs_completed"], w["utilization"], w["avg_verify_ms"], w["avg_rtt_ms"]])
            break
    if rows:
        parts.append("### Worker utilisation (one ML-DSA-65, 3-worker run)\n" + md(
            ["experiment", "worker", "jobs", "crypto utilisation", "avg verify ms", "avg RTT ms"], rows))

    if microbench_dir:
        csvs = sorted(microbench_dir.glob("microbench_*.csv"))
        if csvs:
            with csvs[-1].open(encoding="utf-8") as f:
                r = list(csv.DictReader(f))
            parts.append(f"### Local microbenchmark ({csvs[-1].name}; 15 x 100, 10 warm-up; median of batch means)\n" + md(
                ["algorithm", "keygen ms", "sign ms", "verify ms", "verify SD ms", "pk B", "sk B", "sig B"],
                [[x["algorithm"], float(x["keygen_median_batch_mean_ms"]), float(x["sign_median_batch_mean_ms"]),
                  float(x["verify_median_batch_mean_ms"]), float(x["verify_batch_mean_sd_ms"]), x["public_key_bytes"],
                  x["secret_key_bytes"], x["signature_bytes"]] for x in r]))
    return "\n\n".join(parts) + "\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", required=True)
    ap.add_argument("--microbench")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    text = build(Path(a.results), Path(a.microbench) if a.microbench else None)
    Path(a.out).write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
