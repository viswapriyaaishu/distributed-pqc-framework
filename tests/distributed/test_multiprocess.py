import pytest

from dpqc.crypto import ALGORITHMS

pytestmark = pytest.mark.distributed


@pytest.mark.parametrize("alg", ALGORITHMS)
def test_three_independent_worker_processes_share_load(cluster, alg):
    """Three separate OS processes on ONE machine. Proves the protocol/scheduling
    with real HTTP; it is NOT evidence of multi-machine performance."""
    for w in ("w1", "w2", "w3"):
        cluster.start_worker(w, calibrate=True)
    cluster.wait_active(3)
    assert len({p.pid for p in cluster.procs.values()}) == 3
    e = cluster.run({"name": "t", "kind": "distributed", "algorithm": alg, "n_transactions": 600,
                     "invalid_pct": 5, "num_signers": 3, "num_workers": 3, "scheduling_policy": "round_robin",
                     "batch_size": 10})
    s = e["summary"]
    assert e["status"] == "COMPLETED" and s["verified"] == 600 and s["verdict_mismatches"] == 0
    shares = [w["jobs_completed"] for w in s["per_worker"]]
    assert all(150 <= x <= 250 for x in shares), shares                  # round robin ~ even split
    assert s["participating_workers"] == 3
    assert e["environment"]["deployment_classification"].startswith("localhost_multi_process")
    assert s["rejected"] == 30 and s["accepted"] == 570


@pytest.mark.parametrize("alg", ALGORITHMS)
def test_aggregation_counts_each_job_once(cluster, alg):
    for w in ("w1", "w2"):
        cluster.start_worker(w)
    cluster.wait_active(2)
    e = cluster.run({"name": "t", "kind": "distributed", "algorithm": alg, "n_transactions": 400,
                     "invalid_pct": 25, "num_signers": 2, "num_workers": 2, "batch_size": 7})
    s = e["summary"]
    assert s["accepted"] + s["rejected"] + s["failed_jobs"] + s["verification_errors"] == 400
    jobs = cluster.http.get(f"/api/v1/experiments/{e['experiment_id']}/export?table=jobs&format=json").json()
    assert len(jobs) == len({j["job_id"] for j in jobs}) == 400
