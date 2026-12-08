"""Fault tolerance with REAL worker processes that are killed, restarted and
partitioned. Localhost only (one machine) - proves the recovery logic, not
physical-network behaviour."""
import time

import pytest

from dpqc.crypto import ALGORITHMS

pytestmark = pytest.mark.fault_tolerance


def cfg(**kw):
    base = {"name": "ft", "kind": "distributed", "algorithm": "Ed25519", "n_transactions": 3000, "invalid_pct": 10,
            "num_signers": 4, "num_workers": 2, "batch_size": 3, "scheduling_policy": "round_robin",
            "request_timeout_s": 5}
    base.update(kw)
    return base


def two(cluster, **kw):
    cluster.start_worker("w1", **kw)
    cluster.start_worker("w2", **kw)
    cluster.wait_active(2)


def assert_exactly_once(s, n):
    assert s["accepted"] + s["rejected"] + s["failed_jobs"] + s["verification_errors"] == n
    assert s["verdict_mismatches"] == 0


def test_worker_crash_mid_experiment_jobs_recovered(cluster):
    two(cluster)
    e = cluster.run(cfg(fault={"worker_id": "w1", "mode": "crash", "after_completed_jobs": 150}))
    s, ft = e["summary"], e["summary"]["fault_tolerance"]
    assert e["status"] == "COMPLETED", e.get("error")
    assert_exactly_once(s, 3000)
    assert s["failed_jobs"] == 0 and s["verified"] == 3000                      # nothing lost
    assert ft["jobs_requiring_reassignment"] >= 1 and ft["jobs_recovered"] == ft["jobs_requiring_reassignment"]
    assert ft["jobs_permanently_failed"] == 0 and ft["recovery_time_s"] is not None
    assert "w1" in ft["workers_with_failed_batches"] and ft["per_worker"]["w1"]["jobs_completed_before_failure"] >= 1
    w2 = next(w for w in s["per_worker"] if w["worker_id"] == "w2")
    assert w2["jobs_completed"] > 1500                                           # survivor absorbed the load
    assert cluster.workers()["w1"]["status"] == "UNAVAILABLE"
    kinds = {x["kind"] for x in cluster.http.get(f"/api/v1/experiments/{e['experiment_id']}/results").json()["failure_events"]}
    assert {"fault_injected", "batch_failure", "jobs_reassigned"} <= kinds


def test_external_kill_of_worker_process_during_run(cluster):
    two(cluster)
    r = cluster.http.post("/api/v1/experiments", json=cfg(n_transactions=4000))
    eid = r.json()["experiment_id"]
    end = time.time() + 60
    while time.time() < end:
        c = cluster.http.get(f"/api/v1/experiments/{eid}").json().get("progress", {}).get("counts", {})
        if c.get("COMPLETED", 0) >= 200:
            break
        time.sleep(0.02)
    cluster.kill_worker("w2")                                                     # SIGKILL the process
    while time.time() < end:
        e = cluster.http.get(f"/api/v1/experiments/{eid}").json()
        if e["status"] in ("COMPLETED", "FAILED"):
            break
        time.sleep(0.2)
    s = e["summary"]
    assert e["status"] == "COMPLETED"
    assert_ok(s, 4000)


def assert_ok(s, n):
    assert_exactly_once(s, n)
    assert s["failed_jobs"] == 0


def test_heartbeat_timeout_detects_dead_worker_then_reconnect_after_restart(cluster):
    two(cluster, calibrate=False)
    cluster.kill_worker("w1")
    t0 = time.time()
    w = cluster.wait_status("w1", "UNAVAILABLE", timeout=10)
    assert w["unavailable_reason"] == "heartbeat_timeout" and time.time() - t0 < 6      # 1.5s timeout + slack
    cluster.start_worker("w1")                                                    # same port, new process
    w = cluster.wait_status("w1", "ACTIVE", timeout=15)
    assert w["registrations"] == 2                                                # re-registered
    e = cluster.run(cfg(n_transactions=600, worker_ids=["w1", "w2"], num_workers=None))
    s = e["summary"]
    assert e["status"] == "COMPLETED"
    assert_ok(s, 600)
    assert next(x for x in s["per_worker"] if x["worker_id"] == "w1")["jobs_completed"] > 100   # recovered worker used again


def test_all_workers_lost_gives_permanent_failures_not_hangs_or_false_success(cluster):
    cluster.start_worker("w1")
    cluster.wait_active(1)
    e = cluster.run(cfg(num_workers=1, n_transactions=3000, worker_wait_timeout_s=3, max_attempts=2,
                        fault={"worker_id": "w1", "mode": "crash", "after_completed_jobs": 100}), timeout=90)
    s = e["summary"]
    assert e["status"] == "COMPLETED"
    assert_exactly_once(s, 3000)
    assert s["failed_jobs"] > 0 and s["verified"] < 3000                         # reported honestly
    assert s["fault_tolerance"]["jobs_permanently_failed"] == s["failed_jobs"]
    assert s["accepted"] + s["rejected"] == s["verified"]                         # failures never become verdicts


def test_transient_http_errors_are_retried_on_other_worker(cluster):
    two(cluster)
    e = cluster.run(cfg(fault={"worker_id": "w1", "mode": "drop", "after_completed_jobs": 30, "count": 4}))
    s = e["summary"]
    assert e["status"] == "COMPLETED"
    assert_ok(s, 3000)
    assert s["retry_attempts"] >= 1 and s["fault_tolerance"]["failed_batches"] >= 1
    assert s["fault_tolerance"]["jobs_recovered"] >= 1


def test_request_timeouts_are_classified_and_retried(cluster):
    two(cluster)
    e = cluster.run(cfg(request_timeout_s=1, fault={"worker_id": "w1", "mode": "hang", "after_completed_jobs": 30,
                                                     "count": 2, "delay_ms": 4000}), timeout=120)
    s = e["summary"]
    assert e["status"] == "COMPLETED"
    assert_ok(s, 3000)
    batches = cluster.http.get(f"/api/v1/experiments/{e['experiment_id']}/export?table=batches&format=json").json()
    assert any(b["failure_class"] == "network_timeout" for b in batches)


def test_partition_then_heal_worker_returns_to_service(cluster):
    two(cluster)
    e = cluster.run(cfg(fault={"worker_id": "w1", "mode": "partition", "after_completed_jobs": 100, "duration_s": 3}))
    assert e["status"] == "COMPLETED"
    assert_ok(e["summary"], 3000)
    w = cluster.wait_status("w1", "ACTIVE", timeout=25)                           # recovered without a restart
    assert w["status"] == "ACTIVE"


def test_duplicate_results_never_double_counted_end_to_end(cluster):
    two(cluster)
    e = cluster.run(cfg(n_transactions=500, request_timeout_s=1, fault={"worker_id": "w1", "mode": "hang",
                    "after_completed_jobs": 20, "count": 1, "delay_ms": 3000}), timeout=60)
    s = e["summary"]
    jobs = cluster.http.get(f"/api/v1/experiments/{e['experiment_id']}/export?table=jobs&format=json").json()
    assert len(jobs) == len({j["job_id"] for j in jobs}) == 500
    assert_exactly_once(s, 500)


def test_worker_unavailable_after_dispatch_failures_recovers_between_experiments(cluster):
    """Regression: a worker tripped by dispatch failures must be readmitted by
    heartbeat + health check even when no experiment is running."""
    two(cluster)
    e = cluster.run(cfg(n_transactions=1500, fault={"worker_id": "w1", "mode": "drop", "after_completed_jobs": 10,
                                                     "count": 10_000}))
    assert e["status"] == "COMPLETED"
    assert_ok(e["summary"], 1500)
    assert cluster.workers()["w1"]["status"] == "UNAVAILABLE"
    import httpx
    from conftest import HDR
    httpx.post(cluster.worker_url("w1") + "/api/v1/admin/fault", json={"mode": "clear"}, headers=HDR)
    cluster.wait_status("w1", "ACTIVE", timeout=15)


@pytest.mark.parametrize("alg", ALGORITHMS)
def test_each_algorithm_recovers_after_transient_worker_failure(cluster, alg):
    """Verify transient worker-failure recovery for every signature algorithm."""
    two(cluster)

    e = cluster.run(cfg(
        algorithm=alg,
        n_transactions=600,
        batch_size=10,
        fault={
            "worker_id": "w1",
            "mode": "drop",
            "after_completed_jobs": 30,
            "count": 4,
        },
    ))

    s = e["summary"]
    ft = s["fault_tolerance"]

    assert e["status"] == "COMPLETED", e.get("error")
    assert_ok(s, 600)
    assert s["accepted"] == 540
    assert s["rejected"] == 60
    assert s["retry_attempts"] >= 1
    assert ft["failed_batches"] >= 1
    assert ft["jobs_recovered"] >= 1
    assert ft["jobs_permanently_failed"] == 0
