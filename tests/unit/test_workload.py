import gzip

import pytest

from dpqc.crypto import ALGORITHMS
from dpqc.benchmark.experiment_config import ExperimentConfig
from dpqc.benchmark.workload_generator import generate_workload, load_workload, save_workload, workload_id_for
from dpqc.distributed.serialization import b64e
from dpqc.worker.verification_engine import verify_job

pytestmark = pytest.mark.unit


def run(wl):
    out = []
    for t in wl.transactions:
        r = verify_job({"job_id": "x", "tx_id": t.tx_id, "algorithm": t.algorithm, "public_key_b64": b64e(t.public_key),
                        "message_b64": b64e(t.message), "signature_b64": b64e(t.signature)})
        out.append((t, r["status"]))
    return out


@pytest.mark.parametrize("alg", ALGORITHMS)
@pytest.mark.parametrize("pct", [0, 5, 10])
def test_valid_accepted_invalid_rejected_exact_counts(alg, pct):
    cfg = ExperimentConfig(algorithm=alg, n_transactions=100, invalid_pct=pct, num_signers=3, seed=5)
    wl = generate_workload(cfg, signing_processes=1)
    assert sum(1 for t in wl.transactions if not t.expected_valid) == pct
    assert len({t.tx_id for t in wl.transactions}) == 100
    for t, status in run(wl):
        assert status == ("ACCEPTED" if t.expected_valid else "REJECTED")


def test_both_tamper_modes_used_and_message_is_canonical_json():
    wl = generate_workload(ExperimentConfig(algorithm="Ed25519", n_transactions=40, invalid_pct=50, seed=1), 1)
    modes = {t.tamper for t in wl.transactions if not t.expected_valid}
    assert modes == {"message", "signature"}
    import json
    for t in wl.transactions:
        if t.tamper != "message":     # untampered bytes must be exactly the canonical serialization
            assert t.message == json.dumps(json.loads(t.message), sort_keys=True, separators=(",", ":")).encode()


def test_cache_roundtrip_contains_no_secret_keys(tmp_path):
    cfg = ExperimentConfig(algorithm="Ed25519", n_transactions=20, invalid_pct=10, seed=9, num_signers=2)
    wl = generate_workload(cfg, 1)
    path = save_workload(wl, tmp_path)
    text = gzip.open(path, "rt").read()
    assert '"sk"' not in text and "secret" not in text.lower()
    wl2 = load_workload(path)
    assert [t.message for t in wl2.transactions] == [t.message for t in wl.transactions]
    assert [t.expected_valid for t in wl2.transactions] == [t.expected_valid for t in wl.transactions]


def test_workload_id_is_deterministic_function_of_config():
    a = ExperimentConfig(algorithm="Ed25519", n_transactions=10, seed=1)
    b = ExperimentConfig(algorithm="Ed25519", n_transactions=10, seed=1, scheduling_policy="random", batch_size=3)
    c = ExperimentConfig(algorithm="Ed25519", n_transactions=10, seed=2)
    assert workload_id_for(a.workload_key()) == workload_id_for(b.workload_key()) != workload_id_for(c.workload_key())


def test_config_validation():
    with pytest.raises(ValueError):
        ExperimentConfig(algorithm="RSA")
    with pytest.raises(ValueError):
        ExperimentConfig(scheduling_policy="fastest")
    with pytest.raises(ValueError):
        ExperimentConfig(invalid_pct=101)
    with pytest.raises(ValueError):
        ExperimentConfig(n_transactions=0)
