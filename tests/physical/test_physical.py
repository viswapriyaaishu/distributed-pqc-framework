"""PHYSICAL multi-laptop acceptance test.

NOT run automatically. It requires a coordinator already running on one laptop
and workers already running on OTHER laptops. Set:
    $env:DPQC_PHYSICAL_COORDINATOR = "http://<coordinator-ip>:8000"
    $env:DPQC_AUTH_TOKEN = "<token>"
    $env:DPQC_PHYSICAL_MIN_MACHINES = "2"      # distinct worker laptops required
    python -m pytest tests/physical -m physical -v
If the variable is not set the tests are SKIPPED - they are never reported as passed.
"""
import os

import pytest

from dpqc.crypto import ALGORITHMS

pytestmark = pytest.mark.physical
URL = os.environ.get("DPQC_PHYSICAL_COORDINATOR")
pytestmark = [pytest.mark.physical, pytest.mark.skipif(not URL, reason="DPQC_PHYSICAL_COORDINATOR not set: no physical laptops available")]


def test_workers_on_distinct_physical_machines():
    from dpqc.client.workload_submitter import CoordinatorClient
    c = CoordinatorClient(URL, os.environ["DPQC_AUTH_TOKEN"])
    need = int(os.environ.get("DPQC_PHYSICAL_MIN_MACHINES", "2"))
    ws = c.wait_for_workers(need, timeout=30)
    hostnames = {w["machine"]["hostname"] for w in ws}
    coord_host = c.get("/api/v1/overview")["coordinator"]["machine"]["hostname"]
    assert len(hostnames - {coord_host}) >= need, f"workers are not on {need} machines distinct from the coordinator: {hostnames}"
    for algorithm in ALGORITHMS:
        e = c.run({"name": "physical-acceptance", "kind": "distributed", "algorithm": algorithm,
                   "n_transactions": 1000, "invalid_pct": 5, "num_workers": need, "batch_size": 10})
        s = e["summary"]
        assert e["status"] == "COMPLETED" and s["verdict_mismatches"] == 0 and s["failed_jobs"] == 0
        assert e["environment"]["deployment_classification"].startswith("multi_host")
