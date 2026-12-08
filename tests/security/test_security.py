import httpx
import pytest

from conftest import HDR
from dpqc.crypto import ALGORITHMS, get_provider
from dpqc.distributed.models import VerifyJob
from dpqc.distributed.serialization import b64e

pytestmark = pytest.mark.security


def good_job(alg="Ed25519", jid="s1", msg=b"m"):
    p = get_provider(alg)
    pk, sk = p.generate_keypair()
    return {"job_id": jid, "experiment_id": "e", "tx_id": "t", "algorithm": alg, "public_key_b64": b64e(pk),
            "message_b64": b64e(msg), "signature_b64": b64e(p.sign(msg, sk))}


def batch(*jobs, bid="b"):
    return {"protocol_version": 1, "batch_id": bid, "experiment_id": "e", "jobs": list(jobs)}


@pytest.fixture()
def w(cluster):
    cluster.start_worker("w1", fault=False)
    cluster.wait_active(1)
    return cluster.worker_url("w1") + "/api/v1/jobs/verify"


def test_missing_and_wrong_token_rejected_everywhere(cluster, w):
    for url in (w, cluster.worker_url("w1") + "/api/v1/status", cluster.url + "/api/v1/workers",
                cluster.url + "/api/v1/experiments"):
        assert httpx.request("POST" if "verify" in url else "GET", url, json=batch(good_job()) if "verify" in url else None).status_code == 401
        assert httpx.request("GET" if "verify" not in url else "POST", url, headers={"X-DPQC-Token": "wrong"},
                             json=batch(good_job()) if "verify" in url else None).status_code == 401
    r = httpx.post(cluster.url + "/api/v1/workers/register", json={}, headers={"X-DPQC-Token": "bad"})
    assert r.status_code == 401


def test_wrong_token_cannot_register_fake_worker(cluster):
    r = httpx.post(cluster.url + "/api/v1/workers/heartbeat", json={"worker_id": "x"}, headers={"X-DPQC-Token": "bad"})
    assert r.status_code == 401 and cluster.workers() == {}


def test_malformed_json_and_missing_fields_422(w):
    assert httpx.post(w, content=b"{not json", headers={**HDR, "Content-Type": "application/json"}).status_code == 422
    job = good_job()
    del job["signature_b64"]
    assert httpx.post(w, json=batch(job), headers=HDR).status_code == 422
    assert httpx.post(w, json={"jobs": []}, headers=HDR).status_code == 422
    assert httpx.post(w, json=batch(), headers=HDR).status_code == 422            # empty batch
    assert httpx.post(w, json={**batch(good_job()), "protocol_version": 99}, headers=HDR).status_code == 400


def test_secret_key_fields_cannot_be_smuggled_in(w):
    job = {**good_job(), "secret_key_b64": "AAAA"}
    assert httpx.post(w, json=batch(job), headers=HDR).status_code == 422          # extra="forbid"
    assert not any("secret" in f or "private" in f for f in VerifyJob.model_fields)


def test_invalid_algorithm_identifier_is_error_not_accepted(w):
    for alg in ("RSA-2048", "ml-dsa-44", "", "ML-DSA-44; DROP TABLE"):
        job = {**good_job(), "algorithm": alg or "x"}
        r = httpx.post(w, json=batch(job), headers=HDR).json()["results"][0]
        assert r["status"] == "ERROR" and r["reason"] == "unknown_algorithm"


@pytest.mark.parametrize("alg", ALGORITHMS)
def test_invalid_public_key_and_tampered_signature(w, alg):
    job = good_job(alg, "bad-key")
    job["public_key_b64"] = b64e(bytes(100))
    result = httpx.post(w, json=batch(job), headers=HDR).json()["results"][0]
    assert result["status"] == "ERROR"

    job = good_job(alg, "tampered-signature")
    sig = bytearray(__import__("base64").b64decode(job["signature_b64"]))
    sig[10] ^= 1
    job["signature_b64"] = b64e(bytes(sig))
    result = httpx.post(w, json=batch(job), headers=HDR).json()["results"][0]
    assert result["status"] == "REJECTED"

def test_malformed_base64_and_empty_message(w):
    job = {**good_job(jid="s3"), "message_b64": "!!!not-base64!!!"}
    r = httpx.post(w, json=batch(job), headers=HDR).json()["results"][0]
    assert r["status"] == "ERROR" and r["reason"] == "malformed_base64"
    assert httpx.post(w, json=batch(good_job(jid="s4", msg=b"")), headers=HDR).json()["results"][0]["status"] == "ACCEPTED"


def test_one_bad_job_does_not_poison_the_batch_or_crash_worker(cluster, w):
    bad = {**good_job(jid="bad"), "signature_b64": "###"}
    ok = good_job(jid="ok")
    res = httpx.post(w, json=batch(bad, ok), headers=HDR).json()["results"]
    assert [r["status"] for r in res] == ["ERROR", "ACCEPTED"]
    assert httpx.get(cluster.worker_url("w1") + "/health").status_code == 200


def test_oversized_batch_rejected(w):
    jobs = [good_job(jid=f"x{i}") for i in range(1)] * 1001
    assert httpx.post(w, json=batch(*jobs), headers=HDR, timeout=30).status_code == 422


def test_fault_injection_forbidden_unless_enabled(cluster, w):
    r = httpx.post(cluster.worker_url("w1") + "/api/v1/admin/fault", json={"mode": "crash"}, headers=HDR)
    assert r.status_code == 403 and httpx.get(cluster.worker_url("w1") + "/health").status_code == 200
