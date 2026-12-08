import pytest

from dpqc.distributed.serialization import DecodeError, b64d, b64e
from dpqc.crypto import get_provider
from dpqc.worker.verification_engine import verify_job, verify_batch

pytestmark = pytest.mark.unit


def make_job(alg="ML-DSA-44", msg=b"hello"):
    p = get_provider(alg)
    pk, sk = p.generate_keypair()
    return {"job_id": "j1", "tx_id": "t1", "algorithm": alg, "public_key_b64": b64e(pk),
            "message_b64": b64e(msg), "signature_b64": b64e(p.sign(msg, sk))}


def test_b64_roundtrip_and_strictness():
    assert b64d(b64e(b"\x00\xffabc")) == b"\x00\xffabc"
    for bad in ("not base64!!", "abc", "ab=c", "é"):
        with pytest.raises(DecodeError):
            b64d(bad)
    with pytest.raises(DecodeError):
        b64d(None)


def test_engine_accepts_valid_and_reports_latency():
    r = verify_job(make_job())
    assert r["status"] == "ACCEPTED" and r["verify_ns"] > 0 and r["reason"] is None


def test_engine_rejects_tampered_message():
    j = make_job()
    j["message_b64"] = b64e(b"hellO")
    r = verify_job(j)
    assert r["status"] == "REJECTED" and r["reason"] == "signature_invalid"


def test_engine_malformed_base64_is_error_never_accepted():
    j = make_job()
    j["signature_b64"] = "***"
    assert verify_job(j)["status"] == "ERROR" and verify_job(j)["reason"] == "malformed_base64"


def test_engine_missing_fields_error():
    j = make_job()
    del j["public_key_b64"]
    r = verify_job(j)
    assert r["status"] == "ERROR" and r["reason"] == "missing_field"
    assert verify_job({})["status"] == "ERROR"


def test_engine_unknown_algorithm_and_wrong_algorithm():
    j = make_job()
    j["algorithm"] = "FOO"
    assert verify_job(j)["reason"] == "unknown_algorithm"
    j = make_job("ML-DSA-44")
    j["algorithm"] = "ML-DSA-65"                      # wrong algorithm label
    r = verify_job(j)
    assert r["status"] == "ERROR" and r["status"] != "ACCEPTED"


def test_engine_empty_message_handled():
    r = verify_job(make_job(msg=b""))
    assert r["status"] == "ACCEPTED"


def test_engine_garbage_public_key_of_correct_length_rejected():
    j = make_job("Ed25519")
    j["public_key_b64"] = b64e(b"\x01" * 32)
    assert verify_job(j)["status"] in ("REJECTED", "ERROR")
    assert verify_job(j)["status"] != "ACCEPTED"


def test_batch_preserves_order():
    jobs = [make_job() for _ in range(3)]
    for i, j in enumerate(jobs):
        j["job_id"] = f"j{i}"
    assert [r["job_id"] for r in verify_batch(jobs)] == ["j0", "j1", "j2"]
