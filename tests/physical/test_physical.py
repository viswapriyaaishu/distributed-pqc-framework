"""PHYSICAL multi-laptop acceptance test.

Requires a coordinator on Laptop A and an ACTIVE worker on another laptop.

Set on Laptop A:
    $env:DPQC_PHYSICAL_COORDINATOR = "http://<coordinator-ip>:8000"
    $env:DPQC_AUTH_TOKEN = "<distributed-framework-token>"

Then, only when ready and explicitly approved:
    python -m pytest tests/physical -m physical -v

The test explicitly targets a worker whose reported hostname differs from
the coordinator. It verifies that this worker actually completes jobs.
"""
import os
import time

import pytest

from dpqc.crypto import ALGORITHMS

URL = os.environ.get("DPQC_PHYSICAL_COORDINATOR")

pytestmark = [
    pytest.mark.physical,
    pytest.mark.skipif(
        not URL,
        reason="DPQC_PHYSICAL_COORDINATOR not set: physical test not configured",
    ),
]


def test_workers_on_distinct_physical_machines():
    from dpqc.client.workload_submitter import CoordinatorClient

    token = os.environ.get("DPQC_AUTH_TOKEN")
    assert token, "DPQC_AUTH_TOKEN is required when the physical coordinator is configured"

    c = CoordinatorClient(URL, token)

    coord_host = c.get("/api/v1/overview")["coordinator"]["machine"]["hostname"]

    # Wait specifically for an ACTIVE worker on a different reported hostname.
    deadline = time.monotonic() + 120
    remote_worker = None
    observed_workers = []

    while time.monotonic() < deadline:
        observed_workers = c.workers()
        remote_workers = [
            w for w in observed_workers
            if w["status"] == "ACTIVE"
            and w.get("machine", {}).get("hostname")
            and w["machine"]["hostname"] != coord_host
        ]
        if remote_workers:
            remote_worker = sorted(remote_workers, key=lambda w: w["worker_id"])[0]
            break
        time.sleep(1)

    assert remote_worker is not None, (
        "No ACTIVE worker on a different reported hostname registered within "
        f"120 seconds. Coordinator hostname: {coord_host}; "
        f"observed workers: {observed_workers}"
    )

    remote_id = remote_worker["worker_id"]
    remote_host = remote_worker["machine"]["hostname"]

    for algorithm in ALGORITHMS:
        e = c.run({
            "name": f"physical-acceptance-{algorithm}",
            "kind": "distributed",
            "algorithm": algorithm,
            "n_transactions": 1000,
            "invalid_pct": 5,
            "num_workers": 1,
            "worker_ids": [remote_id],
            "batch_size": 10,
            "reuse_workload": False,
        })

        assert e["status"] == "COMPLETED", (
            f"{algorithm}: experiment status was {e['status']}"
        )

        s = e["summary"]
        assert s["verdict_mismatches"] == 0, (
            f"{algorithm}: found verdict mismatches"
        )
        assert s["failed_jobs"] == 0, (
            f"{algorithm}: found failed jobs"
        )

        environment = e["environment"]
        assert environment["deployment_classification"].startswith("multi_host"), (
            f"{algorithm}: execution was not classified as multi_host"
        )

        per_worker = s.get("per_worker", [])
        remote_stats = [
            w for w in per_worker
            if w.get("worker_id") == remote_id
        ]
        assert remote_stats, (
            f"{algorithm}: selected remote worker {remote_id} "
            "was absent from per_worker results"
        )
        assert remote_stats[0].get("jobs_completed", 0) > 0, (
            f"{algorithm}: remote worker {remote_id} completed no jobs"
        )
        assert remote_stats[0].get("host") == remote_host, (
            f"{algorithm}: reported worker host did not match the selected remote host"
        )
