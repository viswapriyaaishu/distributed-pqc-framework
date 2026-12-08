"""Client-side helper: submits an experiment to a running coordinator and
waits for it. Used by the CLI runner, dashboard and tests."""
from __future__ import annotations

import time

import httpx

from ..distributed.network_client import make_client


class CoordinatorClient:
    def __init__(self, base_url: str, token: str, timeout: float = 15.0):
        self.http: httpx.Client = make_client(base_url, token, timeout)

    def get(self, path: str, **kw):
        r = self.http.get(path, **kw)
        r.raise_for_status()
        return r.json()

    def post(self, path: str, body: dict | None = None):
        r = self.http.post(path, json=body or {})
        r.raise_for_status()
        return r.json()

    def workers(self) -> list[dict]:
        return self.get("/api/v1/workers")["workers"]

    def wait_for_workers(self, n: int, timeout: float = 60.0) -> list[dict]:
        end = time.time() + timeout
        while time.time() < end:
            ws = [w for w in self.workers() if w["status"] == "ACTIVE"]
            if len(ws) >= n:
                return ws
            time.sleep(0.5)
        raise TimeoutError(f"only {len(ws)} of {n} workers registered within {timeout}s")

    def submit(self, config: dict) -> str:
        return self.post("/api/v1/experiments", config)["experiment_id"]

    def wait(self, experiment_id: str, timeout: float = 3600.0, poll: float = 0.5, on_progress=None) -> dict:
        end = time.time() + timeout
        while time.time() < end:
            info = self.get(f"/api/v1/experiments/{experiment_id}")
            if on_progress:
                on_progress(info)
            if info["status"] in ("COMPLETED", "FAILED"):
                return info
            time.sleep(poll)
        raise TimeoutError(f"experiment {experiment_id} did not finish within {timeout}s")

    def run(self, config: dict, **kw) -> dict:
        return self.wait(self.submit(config), **kw)
