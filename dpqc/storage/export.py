"""CSV / JSON export. CLI:
   python -m dpqc.storage.export --db results/dpqc.sqlite3 --out results/exports [--experiment ID]"""
from __future__ import annotations

import argparse
import csv
import io
import json
from pathlib import Path

from .database import Database
from .repository import Repository


def rows_to_csv(rows: list[dict]) -> str:
    if not rows:
        return ""
    buf = io.StringIO()
    fields: list[str] = []
    for r in rows:                      # union of keys, first-seen order (rows may be heterogeneous)
        for k in r:
            if k not in fields:
                fields.append(k)
    w = csv.DictWriter(buf, fieldnames=fields, restval="")
    w.writeheader()
    w.writerows(rows)
    return buf.getvalue()


def flatten(d: dict, prefix: str = "") -> dict:
    out = {}
    for k, v in d.items():
        key = f"{prefix}{k}"
        if isinstance(v, dict):
            out.update(flatten(v, key + "."))
        elif isinstance(v, (list, tuple)):
            out[key] = json.dumps(v)
        else:
            out[key] = v
    return out


def experiment_summary_rows(repo: Repository, experiment_id: str | None = None) -> list[dict]:
    exps = [repo.get_experiment(experiment_id)] if experiment_id else repo.list_experiments()
    rows = []
    for e in exps:
        if not e:
            continue
        row = {k: e.get(k) for k in ("experiment_id", "name", "kind", "suite_id", "status", "algorithm",
                                     "workload_id", "created_at", "started_at", "finished_at")}
        row.update(flatten(e.get("summary") or {}, "summary."))
        row.update(flatten(e.get("config") or {}, "config."))
        rows.append(row)
    return rows


def worker_performance_rows(repo: Repository, experiment_id: str | None = None) -> list[dict]:
    rows = []
    for s in repo.table("worker_stats", experiment_id):
        d = json.loads(s["stats_json"])
        d["experiment_id"] = s["experiment_id"]
        rows.append(flatten(d))
    return rows


def export_all(repo: Repository, out_dir: Path, experiment_id: str | None = None) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    tag = experiment_id or "all"
    written = []
    tables = {
        "experiment_summary": experiment_summary_rows(repo, experiment_id),
        "worker_performance": worker_performance_rows(repo, experiment_id),
        "jobs": repo.table("jobs", experiment_id),
        "batches": repo.table("batches", experiment_id),
        "failure_events": repo.table("failure_events", experiment_id),
    }
    for name, rows in tables.items():
        p = out_dir / f"{tag}_{name}.csv"
        p.write_text(rows_to_csv(rows), encoding="utf-8")
        written.append(p)
        pj = out_dir / f"{tag}_{name}.json"
        pj.write_text(json.dumps(rows, indent=2, default=str), encoding="utf-8")
        written.append(pj)
    return written


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="results/dpqc.sqlite3")
    ap.add_argument("--out", default="results/exports")
    ap.add_argument("--experiment")
    a = ap.parse_args()
    repo = Repository(Database(a.db))
    for p in export_all(repo, Path(a.out), a.experiment):
        print("wrote", p)


if __name__ == "__main__":
    main()
