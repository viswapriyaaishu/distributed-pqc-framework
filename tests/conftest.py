"""Shared fixtures. Integration/fault tests start REAL OS processes (uvicorn)
on localhost. These prove protocol/logic correctness; they are NOT multi-machine."""
from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parent.parent
TOKEN = "unit-test-token-0123456789"
HDR = {"X-DPQC-Token": TOKEN}


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_http(url: str, timeout: float = 30.0):
    end = time.time() + timeout
    while time.time() < end:
        try:
            if httpx.get(url, timeout=1.0).status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.15)
    raise TimeoutError(url)


class Cluster:
    def __init__(self, tmp: Path, hb_interval="0.4", hb_timeout="1.5", extra_env=None):
        self.tmp = tmp
        self.port = free_port()
        self.url = f"http://127.0.0.1:{self.port}"
        self.env = {**os.environ, "DPQC_AUTH_TOKEN": TOKEN, "DPQC_HEARTBEAT_INTERVAL_S": hb_interval,
                    "DPQC_HEARTBEAT_TIMEOUT_S": hb_timeout, "DPQC_PROBE_COOLDOWN_S": "1.0",
                    "PYTHONPATH": str(ROOT), **(extra_env or {})}
        self.procs: dict[str, subprocess.Popen] = {}
        self.ports: dict[str, int] = {}
        self.coord = subprocess.Popen(
            [sys.executable, "-m", "dpqc.coordinator.main", "--port", str(self.port),
             "--db", str(tmp / "t.sqlite3"), "--results-dir", str(tmp)],
            env=self.env, cwd=ROOT, stdout=open(tmp / "coord.log", "w"), stderr=subprocess.STDOUT)
        wait_http(self.url + "/health")
        self.http = httpx.Client(base_url=self.url, headers=HDR, timeout=30.0)

    def start_worker(self, wid: str, port: int | None = None, fault=True, calibrate=False, procs=1):
        port = port or self.ports.get(wid) or free_port()
        self.ports[wid] = port
        args = [sys.executable, "-m", "dpqc.worker.main", "--coordinator-url", self.url, "--port", str(port),
                "--worker-id", wid, "--advertise-host", "127.0.0.1", "--verify-processes", str(procs)]
        if fault:
            args.append("--enable-fault-injection")
        if not calibrate:
            args.append("--no-calibration")
        self.procs[wid] = subprocess.Popen(args, env=self.env, cwd=ROOT,
                                           stdout=open(self.tmp / f"{wid}.log", "a"), stderr=subprocess.STDOUT)
        wait_http(f"http://127.0.0.1:{port}/health")
        return port

    def kill_worker(self, wid: str):
        p = self.procs.pop(wid, None)
        if p:
            p.kill()
            p.wait(timeout=10)

    def worker_url(self, wid: str) -> str:
        return f"http://127.0.0.1:{self.ports[wid]}"

    def workers(self) -> dict[str, dict]:
        return {w["worker_id"]: w for w in self.http.get("/api/v1/workers").json()["workers"]}

    def wait_status(self, wid: str, status: str, timeout=20.0):
        end = time.time() + timeout
        while time.time() < end:
            w = self.workers().get(wid)
            if w and w["status"] == status:
                return w
            time.sleep(0.2)
        raise TimeoutError(f"{wid} did not reach {status}: {self.workers().get(wid)}")

    def wait_active(self, n: int, timeout=40.0):
        end = time.time() + timeout
        while time.time() < end:
            if sum(1 for w in self.workers().values() if w["status"] == "ACTIVE") >= n:
                return
            time.sleep(0.2)
        raise TimeoutError("workers did not register")

    def run(self, cfg: dict, timeout=180.0) -> dict:
        r = self.http.post("/api/v1/experiments", json=cfg)
        assert r.status_code == 200, r.text
        eid = r.json()["experiment_id"]
        end = time.time() + timeout
        while time.time() < end:
            e = self.http.get(f"/api/v1/experiments/{eid}").json()
            if e["status"] in ("COMPLETED", "FAILED"):
                return e
            time.sleep(0.2)
        raise TimeoutError(eid)

    def stop(self):
        for wid in list(self.procs):
            self.kill_worker(wid)
        self.coord.kill()
        self.coord.wait(timeout=10)


@pytest.fixture()
def cluster(tmp_path):
    c = Cluster(tmp_path)
    yield c
    c.stop()
