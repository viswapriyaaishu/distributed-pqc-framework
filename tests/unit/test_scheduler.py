import time
from collections import Counter

import pytest

from dpqc.coordinator.scheduler import (CapabilityAware, LeastOutstanding, RandomAssignment, RoundRobin,
                                         make_scheduler)
from dpqc.coordinator.worker_registry import ACTIVE, UNAVAILABLE, WorkerRecord, WorkerRegistry

pytestmark = pytest.mark.unit


def W(i, out=0, cal=None, ewma=0.0):
    return WorkerRecord(f"w{i}", "127.0.0.1", 9000 + i, {"calibration_verifies_per_sec": cal or {}, "verify_processes": 1},
                        {}, time.time(), time.time(), outstanding_jobs=out, ewma_jobs_per_s=ewma)


def test_round_robin_cycles_evenly():
    ws, s = [W(1), W(2), W(3)], RoundRobin()
    picks = [s.select(ws, 10, "Ed25519").worker_id for _ in range(9)]
    assert picks == ["w1", "w2", "w3"] * 3


def test_round_robin_handles_changing_candidates():
    s = RoundRobin()
    assert s.select([W(1), W(2), W(3)], 1, "x").worker_id == "w1"
    assert s.select([W(1), W(3)], 1, "x").worker_id == "w3"
    assert s.select([W(1), W(3)], 1, "x").worker_id == "w1"


def test_random_is_seeded_and_uses_all():
    ws = [W(1), W(2), W(3)]
    a = [RandomAssignment(7).select(ws, 1, "x").worker_id for _ in range(1)]
    s1, s2 = RandomAssignment(7), RandomAssignment(7)
    assert [s1.select(ws, 1, "x").worker_id for _ in range(20)] == [s2.select(ws, 1, "x").worker_id for _ in range(20)]
    assert len(Counter(s1.select(ws, 1, "x").worker_id for _ in range(200))) == 3


def test_least_outstanding():
    assert LeastOutstanding().select([W(1, 30), W(2, 5), W(3, 12)], 10, "x").worker_id == "w2"
    assert LeastOutstanding().select([W(2, 5), W(1, 5)], 10, "x").worker_id == "w1"      # tie -> id


def test_capability_aware_prefers_faster_worker():
    fast, slow = W(1, cal={"ML-DSA-44": 4000}), W(2, cal={"ML-DSA-44": 1000})
    s = CapabilityAware()
    picks = Counter()
    for _ in range(100):
        w = s.select([fast, slow], 10, "ML-DSA-44")
        w.outstanding_jobs += 10
        picks[w.worker_id] += 1
    assert picks["w1"] > 3 * picks["w2"]


def test_capability_prefers_measured_over_calibration():
    a, b = W(1, cal={"x": 100}, ewma=10.0), W(2, cal={"x": 1}, ewma=1000.0)
    assert CapabilityAware().select([a, b], 10, "x").worker_id == "w2"


def test_factory_and_unknown_policy():
    for name in ("round_robin", "random", "least_outstanding", "capability_aware"):
        assert make_scheduler(name).name == name
    with pytest.raises(ValueError):
        make_scheduler("fastest")


def test_unavailable_workers_are_not_eligible():
    reg = WorkerRegistry(heartbeat_timeout_s=5, probe_cooldown_s=1, failure_threshold=2)
    w, _ = reg.register("a", "h", 1, {}, {})
    assert reg.is_eligible(w)
    reg.set_status(w, UNAVAILABLE, "heartbeat_timeout")
    assert not reg.is_eligible(w)
    reg.set_status(w, ACTIVE, "x")
    reg.record_dispatch_failure("a", "http_error")
    reg.record_dispatch_failure("a", "http_error")
    assert w.status == UNAVAILABLE and not reg.is_eligible(w)          # cooldown not elapsed
    assert reg.is_eligible(w, now=time.time() + 1.5)                   # probe allowed after cooldown (heartbeat still fresh)
    assert not reg.is_eligible(w, now=time.time() + 60)                # ...but not if it stopped heartbeating
