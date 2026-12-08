"""Coordinator REST API (versioned under /api/v1). All /api/v1 routes need the
shared token in the X-DPQC-Token header; only /health is open."""
from __future__ import annotations

import asyncio
import csv
import hmac
import time
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response

from .. import PROTOCOL_VERSION, __version__
from ..benchmark.experiment_config import ExperimentConfig
from ..config import Settings
from ..distributed.models import (HeartbeatRequest, HeartbeatResponse, RegisterRequest, RegisterResponse)
from ..distributed.protocol import API_PREFIX, AUTH_HEADER, SCHEDULING_POLICIES
from ..storage.database import Database
from ..storage.export import (experiment_summary_rows, flatten, rows_to_csv, worker_performance_rows)
from ..storage.repository import Repository, new_experiment_id
from ..sysinfo import machine_info
from .experiment_runner import ExperimentRunner
from .heartbeat_monitor import HeartbeatMonitor
from .worker_registry import ACTIVE, UNAVAILABLE, WorkerRegistry


class CoordinatorState:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.registry = WorkerRegistry(settings.heartbeat_timeout_s, settings.probe_cooldown_s, settings.failure_threshold)
        self.db = Database(settings.db_path)
        self.repo = Repository(self.db)
        self.repo.seed_algorithm_configs()
        self.runner = ExperimentRunner(settings, self.registry, self.repo)
        self.monitor = HeartbeatMonitor(self.registry)
        self.tasks: set[asyncio.Task] = set()
        self.started = time.time()
        self.machine = machine_info()


async def check_reachable(base_url: str, token: str) -> tuple[bool, str]:
    try:
        async with httpx.AsyncClient(timeout=3.0) as c:
            r = await c.get(base_url + "/health")
        return (r.status_code == 200, "" if r.status_code == 200 else f"HTTP {r.status_code}")
    except Exception as exc:  # noqa: BLE001
        return False, f"{type(exc).__name__}: {exc}"


def create_app(settings: Settings) -> FastAPI:
    state = CoordinatorState(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        state.monitor.start()
        yield
        await state.monitor.stop()
        for t in list(state.tasks):
            t.cancel()

    app = FastAPI(title="DPQC coordinator", version=__version__, lifespan=lifespan)
    app.state.c = state
    app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_methods=["GET", "POST"],
                       allow_headers=["*"])

    def auth(x_dpqc_token: str | None = Header(default=None, alias=AUTH_HEADER)):
        if not x_dpqc_token or not hmac.compare_digest(x_dpqc_token.encode(), settings.auth_token.encode()):
            raise HTTPException(status_code=401, detail="invalid or missing auth token")

    api = dict(dependencies=[Depends(auth)])

    @app.get("/health")
    async def health():
        return {"status": "ok", "role": "coordinator", "version": __version__, "protocol_version": PROTOCOL_VERSION}

    # ------------------------------------------------------------- workers
    @app.post(f"{API_PREFIX}/workers/register", **api)
    async def register(req: RegisterRequest, request: Request) -> RegisterResponse:
        if req.protocol_version != PROTOCOL_VERSION:
            raise HTTPException(400, "unsupported protocol_version")
        host = req.host or (request.client.host if request.client else "127.0.0.1")
        caps, machine = req.capabilities.model_dump(), req.machine.model_dump()
        reachable, detail = await check_reachable(f"http://{host}:{req.port}", settings.auth_token)
        rec, rereg = state.registry.register(req.worker_id, host, req.port, caps, machine)
        if not reachable:
            state.registry.set_status(rec, UNAVAILABLE, "not_reachable")
            detail = f"coordinator could not reach http://{host}:{req.port}/health ({detail})"
        await asyncio.to_thread(state.repo.record_registration, req.worker_id, host, req.port, caps, machine, rereg)
        return RegisterResponse(accepted=True, worker_id=req.worker_id, status=rec.status, reachable=reachable,
                                detail=detail, heartbeat_interval_s=settings.heartbeat_interval_s,
                                coordinator_time=time.time())

    @app.post(f"{API_PREFIX}/workers/heartbeat", **api)
    async def heartbeat(req: HeartbeatRequest) -> HeartbeatResponse:
        w = state.registry.heartbeat(req.worker_id, req.cpu_percent, req.mem_percent, req.mem_rss_mb)
        if w is None:
            return HeartbeatResponse(known=False)
        if w.status == UNAVAILABLE and w.unavailable_reason in ("heartbeat_timeout", "not_reachable"):
            ok, _ = await check_reachable(w.base_url, settings.auth_token)
            if ok:
                state.registry.set_status(w, ACTIVE, "heartbeat_resumed")
        elif (w.status == UNAVAILABLE and w.unavailable_reason == "dispatch_failures"
              and time.time() >= w.probe_after and w.outstanding_batches == 0):
            # half-open circuit breaker: still heartbeating + healthy after the cooldown -> readmit,
            # but one more failure trips it again immediately.
            ok, _ = await check_reachable(w.base_url, settings.auth_token)
            if ok:
                state.registry.set_status(w, ACTIVE, "cooldown_elapsed_health_ok")
                w.consecutive_failures = max(0, settings.failure_threshold - 1)
        return HeartbeatResponse(known=True, status=w.status, coordinator_time=time.time())

    @app.get(f"{API_PREFIX}/workers", **api)
    async def workers():
        return {"workers": [w.public() for w in state.registry.list()], "events": state.registry.events[-100:]}

    @app.get(f"{API_PREFIX}/workers/check", **api)
    async def check_workers():
        async def one(w):
            ok, detail = await check_reachable(w.base_url, settings.auth_token)
            return {"worker_id": w.worker_id, "url": w.base_url, "reachable": ok, "detail": detail, "status": w.status}
        return {"results": await asyncio.gather(*[one(w) for w in state.registry.list()])}

    # --------------------------------------------------------- experiments
    @app.post(f"{API_PREFIX}/experiments", **api)
    async def create_experiment(cfg: ExperimentConfig):
        if cfg.kind == "distributed":
            try:
                state.runner._select_pool(cfg)
            except RuntimeError as exc:
                raise HTTPException(409, str(exc))
        eid = new_experiment_id()
        state.repo.create_experiment(eid, cfg.model_dump(), {})
        t = asyncio.create_task(state.runner.run(eid, cfg))
        state.tasks.add(t)
        t.add_done_callback(state.tasks.discard)
        return {"experiment_id": eid, "status": "PENDING"}

    @app.get(f"{API_PREFIX}/experiments", **api)
    async def list_experiments(kind: str | None = None, suite_id: str | None = None, limit: int = 500):
        return {"experiments": state.repo.list_experiments(kind, suite_id, limit)}

    @app.get(f"{API_PREFIX}/experiments/{{experiment_id}}", **api)
    async def get_experiment(experiment_id: str):
        e = state.repo.get_experiment(experiment_id)
        if not e:
            raise HTTPException(404, "unknown experiment")
        live = state.runner.live.get(experiment_id)
        if live and e["status"] in ("PENDING", "RUNNING"):
            e["progress"] = live.progress()
        return e

    @app.get(f"{API_PREFIX}/experiments/{{experiment_id}}/progress", **api)
    async def progress(experiment_id: str):
        live = state.runner.live.get(experiment_id)
        if not live:
            raise HTTPException(404, "no live state for this experiment")
        return live.progress()

    @app.get(f"{API_PREFIX}/experiments/{{experiment_id}}/results", **api)
    async def results(experiment_id: str):
        e = state.repo.get_experiment(experiment_id)
        if not e:
            raise HTTPException(404, "unknown experiment")
        return {"experiment": e, "failure_events": state.repo.table("failure_events", experiment_id),
                "worker_stats": (e.get("summary") or {}).get("per_worker", [])}

    @app.get(f"{API_PREFIX}/experiments/{{experiment_id}}/export", **api)
    async def export(experiment_id: str, table: str = Query("summary"), format: str = Query("csv")):
        if not state.repo.get_experiment(experiment_id):
            raise HTTPException(404, "unknown experiment")
        if table == "summary":
            rows = experiment_summary_rows(state.repo, experiment_id)
        elif table == "worker_performance":
            rows = worker_performance_rows(state.repo, experiment_id)
        elif table in ("jobs", "batches", "failure_events"):
            rows = state.repo.table(table, experiment_id)
        else:
            raise HTTPException(400, "table must be summary|worker_performance|jobs|batches|failure_events")
        if format == "json":
            import json
            return Response(json.dumps(rows, indent=2, default=str), media_type="application/json")
        if format != "csv":
            raise HTTPException(400, "format must be csv|json")
        return Response(rows_to_csv(rows), media_type="text/csv")

    @app.get(f"{API_PREFIX}/jobs/{{job_id}}", **api)
    async def get_job(job_id: str):
        rows = state.repo.get_job(job_id)
        if not rows:
            raise HTTPException(404, "unknown job_id")
        return rows[0]

    # -------------------------------------------------------------- misc
    @app.get(f"{API_PREFIX}/overview", **api)
    async def overview():
        ws = state.registry.list()
        exps = state.repo.list_experiments(limit=10_000)
        running = [state.runner.live[e["experiment_id"]].progress() for e in exps
                   if e["status"] in ("PENDING", "RUNNING") and e["experiment_id"] in state.runner.live]
        tot = {"submitted": 0, "completed": 0, "failed": 0}
        for e in exps:
            s = e.get("summary") or {}
            tot["submitted"] += s.get("total_submitted", 0)
            tot["completed"] += s.get("verified", 0)
            tot["failed"] += s.get("failed_jobs", 0)
        return {"coordinator": {"status": "ok", "uptime_s": round(time.time() - state.started, 1),
                                "machine": state.machine, "version": __version__},
                "workers_active": sum(1 for w in ws if w.status == ACTIVE),
                "workers_unavailable": sum(1 for w in ws if w.status != ACTIVE),
                "running_experiments": running, "experiments_total": len(exps), "totals": tot}

    @app.get(f"{API_PREFIX}/config", **api)
    async def config():
        return {"scheduling_policies": list(SCHEDULING_POLICIES), "defaults": {
            k: getattr(settings, k) for k in ("scheduling_policy", "batch_size", "max_inflight_batches_per_worker",
                                              "max_attempts", "request_timeout_s", "heartbeat_interval_s",
                                              "heartbeat_timeout_s")}}

    @app.get(f"{API_PREFIX}/benchmarks/local", **api)
    async def local_benchmarks():
        """Local crypto microbenchmark CSVs (Phase 1 reproduction + Phase 2 re-runs), if present."""
        out = {}
        for p in sorted(Path(settings.results_dir).glob("**/benchmark_results*.csv")) + \
                sorted(Path(settings.results_dir).glob("**/microbench_*.csv")):
            with p.open(encoding="utf-8-sig") as f:
                out[str(p.relative_to(settings.results_dir))] = list(csv.DictReader(f))
        return out

    return app
