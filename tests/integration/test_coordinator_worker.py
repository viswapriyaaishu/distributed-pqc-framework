import httpx
import pytest

from conftest import HDR, TOKEN
from dpqc.crypto import ALGORITHMS

pytestmark = pytest.mark.integration


def cfg(**kw):
    base = {"name": "t", "kind": "distributed", "algorithm": "Ed25519", "n_transactions": 200, "invalid_pct": 10,
            "num_signers": 4, "num_workers": 2, "batch_size": 10}
    base.update(kw)
    return base


def test_coordinator_open_health_and_closed_api(cluster):
    assert httpx.get(cluster.url + "/health").json()["role"] == "coordinator"
    assert httpx.get(cluster.url + "/api/v1/workers").status_code == 401


def test_workers_register_with_capabilities(cluster):
    cluster.start_worker("w1", calibrate=True)
    cluster.start_worker("w2")
    cluster.wait_active(2)
    ws = cluster.workers()
    assert set(ws) == {"w1", "w2"} and all(w["status"] == "ACTIVE" for w in ws.values())
    caps = ws["w1"]["capabilities"]
    assert "ML-DSA-65" in caps["algorithms"] and caps["calibration_verifies_per_sec"]["Ed25519"] > 0
    assert ws["w1"]["host"] == "127.0.0.1" and ws["w1"]["machine"]["hostname"]
    assert cluster.http.get("/api/v1/workers/check").json()["results"][0]["reachable"] is True


@pytest.mark.parametrize("alg", ALGORITHMS)
def test_all_algorithms_distributed_correctness(cluster, alg):
    cluster.start_worker("w1")
    cluster.start_worker("w2")
    cluster.wait_active(2)
    e = cluster.run(cfg(algorithm=alg, n_transactions=120, num_signers=2))
    s = e["summary"]
    assert e["status"] == "COMPLETED", e.get("error")
    assert s["total_submitted"] == s["verified"] + s["failed_jobs"] + s["verification_errors"] == 120
    assert s["accepted"] == 108 and s["rejected"] == 12                 # 10% deliberately invalid
    assert s["verdict_mismatches"] == 0 and s["failed_jobs"] == 0 and s["verification_errors"] == 0
    assert {w["worker_id"] for w in s["per_worker"] if w["jobs_completed"] > 0} == {"w1", "w2"}
    assert s["network"]["request_bytes_total"] > 120 * 100 and s["network"]["response_bytes_total"] > 0
    assert s["crypto_latency_ms"]["median"] > 0 and s["service_latency_ms"]["median"] > s["crypto_latency_ms"]["median"]


@pytest.mark.parametrize("policy", ["round_robin", "random", "least_outstanding", "capability_aware"])
def test_every_scheduling_policy_completes(cluster, policy):
    for w in ("w1", "w2"):
        cluster.start_worker(w, calibrate=True)
    cluster.wait_active(2)
    e = cluster.run(cfg(scheduling_policy=policy, n_transactions=300))
    s = e["summary"]
    assert e["status"] == "COMPLETED" and s["verified"] == 300 and s["verdict_mismatches"] == 0
    assert s["scheduling_policy"] == policy and sum(w["jobs_completed"] for w in s["per_worker"]) == 300


def test_baseline_then_speedup_is_measured_not_computed(cluster):
    cluster.start_worker("w1")
    cluster.wait_active(1)
    b = cluster.run(cfg(kind="baseline", n_transactions=300))
    d = cluster.run(cfg(num_workers=1, n_transactions=300))
    assert b["status"] == d["status"] == "COMPLETED"
    bs, ds = b["summary"], d["summary"]
    assert bs["verified"] == 300 and bs["verdict_mismatches"] == 0 and bs["network"] if "network" in bs else True
    assert ds["baseline_experiment_id"] == b["experiment_id"]
    assert ds["speedup"] == pytest.approx(bs["duration_s"] / ds["duration_s"])
    assert ds["parallel_efficiency"] == pytest.approx(ds["speedup"] / 1)
    assert b["workload_id"] == d["workload_id"]                           # identical workload bytes


def test_insufficient_workers_conflict_and_persistence(cluster):
    cluster.start_worker("w1")
    cluster.wait_active(1)
    r = cluster.http.post("/api/v1/experiments", json=cfg(num_workers=3))
    assert r.status_code == 409
    e = cluster.run(cfg(num_workers=1))
    exps = cluster.http.get("/api/v1/experiments").json()["experiments"]
    assert any(x["experiment_id"] == e["experiment_id"] and x["status"] == "COMPLETED" for x in exps)
    assert cluster.http.get(f"/api/v1/experiments/{e['experiment_id']}/results").json()["worker_stats"]


def test_job_lookup_unknown_ids_and_export(cluster):
    cluster.start_worker("w1")
    cluster.wait_active(1)
    e = cluster.run(cfg(num_workers=1, n_transactions=50))
    eid = e["experiment_id"]
    job = cluster.http.get(f"/api/v1/jobs/{eid}-000000").json()
    assert job["verdict"] in ("ACCEPTED", "REJECTED") and job["state"] == "COMPLETED"
    assert cluster.http.get("/api/v1/jobs/does-not-exist").status_code == 404           # unknown transaction/job id
    assert cluster.http.get("/api/v1/experiments/exp-nope").status_code == 404
    csv_text = cluster.http.get(f"/api/v1/experiments/{eid}/export?table=jobs&format=csv").text
    assert csv_text.count("\n") == 51 and "verdict" in csv_text.splitlines()[0]
    assert len(cluster.http.get(f"/api/v1/experiments/{eid}/export?table=batches&format=json").json()) >= 5
    assert cluster.http.get(f"/api/v1/experiments/{eid}/export?table=bogus").status_code == 400


def test_duplicate_job_submission_to_worker_is_idempotent(cluster):
    from dpqc.crypto import get_provider
    from dpqc.distributed.serialization import b64e
    cluster.start_worker("w1")
    p = get_provider("Ed25519")
    pk, sk = p.generate_keypair()
    sig = p.sign(b"m", sk)
    job = {"job_id": "dup-1", "experiment_id": "e", "tx_id": "t", "algorithm": "Ed25519",
           "public_key_b64": b64e(pk), "message_b64": b64e(b"m"), "signature_b64": b64e(sig)}
    body = {"protocol_version": 1, "batch_id": "b1", "experiment_id": "e", "jobs": [job]}
    url = cluster.worker_url("w1") + "/api/v1/jobs/verify"
    r1 = httpx.post(url, json=body, headers=HDR).json()
    r2 = httpx.post(url, json={**body, "batch_id": "b2"}, headers=HDR).json()
    assert r1["results"][0]["duplicate"] is False and r2["results"][0]["duplicate"] is True
    assert r1["results"][0]["status"] == r2["results"][0]["status"] == "ACCEPTED"
    st = httpx.get(cluster.worker_url("w1") + "/api/v1/status", headers=HDR).json()["metrics"]
    assert st["jobs_processed"] == 1 and st["duplicates_served"] == 1
