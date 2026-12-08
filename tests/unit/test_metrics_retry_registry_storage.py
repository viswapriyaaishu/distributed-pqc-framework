import json
import time

import pytest

from dpqc.benchmark.metrics import (latency_stats, parallel_efficiency, percentile, speedup, throughput,
                                    worker_utilization)
from dpqc.coordinator.job_manager import Job
from dpqc.coordinator.worker_registry import ACTIVE, UNAVAILABLE, WorkerRegistry
from dpqc.distributed.retry import RetryPolicy, classify_exception
from dpqc.storage.database import Database
from dpqc.storage.export import export_all, rows_to_csv
from dpqc.storage.repository import Repository, new_experiment_id

pytestmark = pytest.mark.unit


def test_percentiles_match_numpy_linear_definition():
    xs = list(range(1, 101))
    assert percentile(xs, 50) == 50.5
    assert percentile(xs, 95) == pytest.approx(95.05)
    assert percentile(xs, 99) == pytest.approx(99.01)
    assert percentile([7], 99) == 7 and percentile([1, 2], 0) == 1 and percentile([1, 2], 100) == 2
    with pytest.raises(ValueError):
        percentile(xs, 101)


def test_latency_stats_and_empty():
    s = latency_stats([1.0, 2.0, 3.0, 4.0])
    assert s["mean"] == 2.5 and s["median"] == 2.5 and s["min"] == 1 and s["max"] == 4
    assert latency_stats([])["count"] == 0


def test_throughput_speedup_efficiency():
    assert throughput(1000, 2.0) == 500
    assert throughput(5, 0) == 0
    assert speedup(10.0, 4.0) == 2.5 and speedup(0, 1) is None
    assert parallel_efficiency(2.5, 5) == 0.5 and parallel_efficiency(None, 3) is None
    # speedup < 1 must be reported as is (no clamping to linear)
    assert speedup(1.0, 4.0) == 0.25


def test_worker_utilization_bounded():
    assert worker_utilization(5_000_000_000, 10.0) == 0.5
    assert worker_utilization(50_000_000_000, 10.0) == 1.0
    assert worker_utilization(5_000_000_000, 10.0, processes=2) == 0.25


def test_retry_policy_bounds_and_classes():
    p = RetryPolicy(3)
    assert p.can_retry(1, "network_timeout") and p.can_retry(2, "connection_error")
    assert not p.can_retry(3, "network_timeout") and not p.can_retry(1, "verdict_rejected")
    import httpx
    assert classify_exception(httpx.ReadTimeout("x")) == "network_timeout"
    assert classify_exception(httpx.ConnectError("x")) == "connection_error"


def test_registry_heartbeat_timeout_and_reregistration():
    reg = WorkerRegistry(2.0, 1.0, 2)
    events = []
    reg.add_listener(lambda w, s, r: events.append((w, s, r)))
    w, rereg = reg.register("a", "h", 1, {}, {})
    assert not rereg and w.status == ACTIVE
    assert reg.check_heartbeats(now=time.time() + 1) == []
    assert reg.check_heartbeats(now=time.time() + 5) == ["a"]
    assert w.status == UNAVAILABLE and w.unavailable_reason == "heartbeat_timeout"
    w.completed_jobs = 7
    w2, rereg = reg.register("a", "h", 1, {}, {})                 # worker restarted
    assert rereg and w2.status == ACTIVE and w2.completed_jobs == 7 and w2.registrations == 2
    assert ("a", UNAVAILABLE, "heartbeat_timeout") in events and ("a", ACTIVE, "reregistered") in events
    assert reg.heartbeat("ghost", 0, 0, 0) is None


@pytest.fixture()
def repo():
    return Repository(Database(":memory:"))


def test_repository_never_overwrites(repo):
    eid = new_experiment_id()
    cfg = {"name": "n", "kind": "baseline", "algorithm": "Ed25519"}
    repo.create_experiment(eid, cfg, {})
    with pytest.raises(ValueError):
        repo.create_experiment(eid, cfg, {})
    assert new_experiment_id() != new_experiment_id()


def test_repository_roundtrip_and_export(repo, tmp_path):
    eid = new_experiment_id()
    repo.create_experiment(eid, {"name": "n", "kind": "baseline", "algorithm": "Ed25519"}, {"a": 1})
    j = Job("j1", 0, "t1", "Ed25519", True, {}, state="COMPLETED", status="ACCEPTED", attempts=1, verify_ns=5)
    repo.save_jobs(eid, [j])
    repo.save_batches(eid, [{"batch_id": "b1", "worker_id": "w", "n_jobs": 1, "request_bytes": 10, "response_bytes": 5,
                             "rtt_ns": 1, "worker_handle_ns": 1, "worker_queue_ns": 0, "worker_verify_ns": 1,
                             "network_overhead_ns": 0, "outcome": "ok", "sent_at_ns": 1}])
    repo.save_failure_events(eid, [{"ts": 1.0, "kind": "x", "worker_id": "w", "detail": "d"}])
    repo.save_worker_stats(eid, [{"worker_id": "w", "jobs_completed": 1}])
    repo.update_experiment(eid, status="COMPLETED", summary={"duration_s": 1.5, "network": {"total_bytes": 15}})
    e = repo.get_experiment(eid)
    assert e["status"] == "COMPLETED" and e["summary"]["duration_s"] == 1.5 and e["environment"] == {"a": 1}
    assert repo.get_job("j1")[0]["verdict"] == "ACCEPTED" and repo.get_job("nope") == []
    files = export_all(repo, tmp_path, eid)
    assert len(files) == 10 and all(f.exists() for f in files)
    assert "summary.network.total_bytes" in (tmp_path / f"{eid}_experiment_summary.csv").read_text()
    assert json.loads((tmp_path / f"{eid}_jobs.json").read_text())[0]["job_id"] == "j1"
    assert rows_to_csv([]) == ""
    with pytest.raises(ValueError):
        repo.table("sqlite_master")


def test_find_baseline_matches_workload(repo):
    eid = new_experiment_id()
    repo.create_experiment(eid, {"name": "b", "kind": "baseline", "algorithm": "Ed25519"}, {})
    repo.update_experiment(eid, status="COMPLETED", workload_id="wl-1", finished_at=time.time(), summary={"duration_s": 2})
    assert repo.find_baseline("wl-1", "Ed25519")["summary"]["duration_s"] == 2
    assert repo.find_baseline("wl-2", "Ed25519") is None


def test_csv_handles_heterogeneous_rows():
    out = rows_to_csv([{"a": 1}, {"a": 2, "b": 3}])
    assert out.splitlines()[0] == "a,b" and out.splitlines()[1] == "1,"
