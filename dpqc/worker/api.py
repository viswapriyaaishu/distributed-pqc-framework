"""Worker HTTP API.

GET  /health                    liveness (no auth; reveals nothing sensitive)
GET  /api/v1/status             metrics + capabilities (auth)
POST /api/v1/jobs/verify        verify a batch of jobs (auth)
POST /api/v1/admin/fault        controlled failure injection (auth + --enable-fault-injection)
"""
from __future__ import annotations

import asyncio
import hmac
import os
import time
from collections import OrderedDict
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse

from .. import PROTOCOL_VERSION, __version__
from ..distributed.models import (Capabilities, FaultRequest, MachineInfo, VerifyBatchRequest,
                                  VerifyBatchResponse)
from ..distributed.protocol import (AUTH_HEADER, EP_WORKER_FAULT, EP_WORKER_STATUS, EP_WORKER_VERIFY,
                                    MAX_BODY_BYTES)
from ..sysinfo import detect_local_ip, machine_info
from .heartbeat import HeartbeatClient
from .metrics import WorkerMetrics
from .verification_engine import calibrate, verify_batch, warm_up

IDEMPOTENCY_CACHE_SIZE = 200_000


class WorkerState:
    def __init__(self, worker_id, token, coordinator_url, port, advertise_host, verify_processes,
                 enable_fault_injection, do_calibration=True):
        self.worker_id, self.token, self.coordinator_url = worker_id, token, coordinator_url.rstrip("/")
        self.port, self.advertise_host = port, advertise_host
        self.verify_processes = max(1, verify_processes)
        self.enable_fault_injection = enable_fault_injection
        self.do_calibration = do_calibration
        self.metrics = WorkerMetrics()
        self.cache: "OrderedDict[str, dict]" = OrderedDict()
        self.executor = None
        self.heartbeat = HeartbeatClient(self)
        self.hb_task = None
        self.calibration: dict[str, float] = {}
        self.machine = machine_info()
        # fault-injection state
        self.fault = {"mode": None, "remaining": 0, "delay_ms": 0}
        self.partition_until = 0.0

    # --- payload builders -------------------------------------------------
    def capabilities(self) -> Capabilities:
        from ..crypto import ALGORITHMS
        return Capabilities(
            algorithms=list(ALGORITHMS),
            cpu_count_logical=self.machine["cpu_count_logical"],
            cpu_count_physical=self.machine["cpu_count_physical"],
            verify_processes=self.verify_processes,
            calibration_verifies_per_sec=self.calibration,
            fault_injection_enabled=self.enable_fault_injection)

    def register_payload(self) -> dict:
        m = self.machine
        return {"protocol_version": PROTOCOL_VERSION, "worker_id": self.worker_id,
                "host": self.advertise_host, "port": self.port,
                "capabilities": self.capabilities().model_dump(),
                "machine": MachineInfo(hostname=m["hostname"], os=m["os"], cpu_model=m["cpu_model"],
                                       ram_total_mb=m["ram_total_mb"], python=m["python"],
                                       libraries=m["libraries"]).model_dump()}

    def heartbeat_payload(self) -> dict:
        snap = self.metrics.snapshot()
        return {"worker_id": self.worker_id, "cpu_percent": snap["cpu_percent"],
                "mem_percent": snap["mem_percent"], "mem_rss_mb": snap["mem_rss_mb"],
                "outstanding_jobs": snap["outstanding_jobs"], "jobs_processed": snap["jobs_processed"],
                "uptime_s": snap["uptime_s"]}


def create_app(state: WorkerState) -> FastAPI:
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if state.verify_processes > 1:
            state.executor = ProcessPoolExecutor(max_workers=state.verify_processes, initializer=warm_up)
        else:
            state.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="verify")
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, warm_up)
        if state.do_calibration:
            state.calibration = await loop.run_in_executor(None, calibrate)
        state.hb_task = asyncio.create_task(state.heartbeat.run())
        yield
        state.hb_task.cancel()
        state.executor.shutdown(wait=False, cancel_futures=True)

    app = FastAPI(title=f"DPQC worker {state.worker_id}", version=__version__, lifespan=lifespan)
    app.state.w = state

    def require_auth(x_dpqc_token: str | None = Header(default=None, alias=AUTH_HEADER)):
        if not x_dpqc_token or not hmac.compare_digest(x_dpqc_token.encode(), state.token.encode()):
            raise HTTPException(status_code=401, detail="invalid or missing auth token")

    @app.middleware("http")
    async def limit_body(request: Request, call_next):
        cl = request.headers.get("content-length")
        if cl and cl.isdigit() and int(cl) > MAX_BODY_BYTES:
            return JSONResponse({"detail": "request body too large"}, status_code=413)
        return await call_next(request)

    @app.get("/health")
    async def health():
        return {"status": "ok", "worker_id": state.worker_id, "protocol_version": PROTOCOL_VERSION}

    @app.get(EP_WORKER_STATUS, dependencies=[Depends(require_auth)])
    async def status():
        return {"worker_id": state.worker_id, "version": __version__,
                "capabilities": state.capabilities().model_dump(), "machine": state.machine,
                "metrics": state.metrics.snapshot(), "idempotency_cache_entries": len(state.cache),
                "fault": state.fault}

    @app.post(EP_WORKER_VERIFY, dependencies=[Depends(require_auth)])
    async def verify(req: VerifyBatchRequest, request: Request):
        t_arrive = time.perf_counter_ns()
        m = state.metrics
        # ---- injected faults (only if explicitly enabled at startup) ----
        if time.monotonic() < state.partition_until:
            raise HTTPException(status_code=503, detail="injected partition")
        if state.fault["mode"] and state.fault["remaining"] > 0:
            mode = state.fault["mode"]
            state.fault["remaining"] -= 1
            if mode == "drop":
                raise HTTPException(status_code=503, detail="injected drop")
            if mode in ("hang", "delay"):
                await asyncio.sleep(state.fault["delay_ms"] / 1000.0)
        if req.protocol_version != PROTOCOL_VERSION:
            raise HTTPException(status_code=400, detail="unsupported protocol_version")
        m.batches_received += 1
        m.bytes_received += int(request.headers.get("content-length") or 0)

        # ---- idempotency: serve duplicates from cache, verify only new jobs ----
        results: dict[str, dict] = {}
        fresh = []
        for job in req.jobs:
            cached = state.cache.get(job.job_id)
            if cached is not None:
                results[job.job_id] = {**cached, "duplicate": True}
                m.duplicates_served += 1
            else:
                fresh.append(job.model_dump())
        verify_total = 0
        queue_ns = 0
        if fresh:
            m.outstanding_jobs += len(fresh)
            loop = asyncio.get_running_loop()
            t_submit = time.perf_counter_ns()
            try:
                out = await loop.run_in_executor(state.executor, verify_batch, fresh)
            finally:
                m.outstanding_jobs -= len(fresh)
            t_done = time.perf_counter_ns()
            for r in out:
                verify_total += r["verify_ns"]
                state.cache[r["job_id"]] = {**r, "duplicate": False}
                results[r["job_id"]] = r
                m.jobs_processed += 1
                m.verify_ns_total += r["verify_ns"]
                if r["status"] == "ACCEPTED":
                    m.jobs_accepted += 1
                elif r["status"] == "REJECTED":
                    m.jobs_rejected += 1
                else:
                    m.jobs_error += 1
            queue_ns = max(0, (t_done - t_submit) - verify_total) if state.verify_processes == 1 else 0
            while len(state.cache) > IDEMPOTENCY_CACHE_SIZE:
                state.cache.popitem(last=False)
        ordered = [results[j.job_id] for j in req.jobs]
        resp = VerifyBatchResponse(batch_id=req.batch_id, worker_id=state.worker_id, results=ordered,
                                   worker_queue_ns=queue_ns,
                                   worker_handle_ns=time.perf_counter_ns() - t_arrive,
                                   worker_verify_total_ns=verify_total)
        m.bytes_sent += len(resp.model_dump_json())
        return resp

    @app.post(EP_WORKER_FAULT, dependencies=[Depends(require_auth)])
    async def inject_fault(req: FaultRequest):
        if not state.enable_fault_injection:
            raise HTTPException(status_code=403, detail="fault injection disabled (start worker with --enable-fault-injection)")
        if req.mode == "clear":
            state.fault = {"mode": None, "remaining": 0, "delay_ms": 0}
            state.partition_until = 0.0
            state.heartbeat.paused_until = 0.0
            return {"ok": True, "fault": "cleared"}
        if req.mode == "crash":
            asyncio.get_running_loop().call_later(0.2, lambda: os._exit(137))
            return {"ok": True, "fault": "crash in 0.2s"}
        if req.mode == "partition":
            until = time.monotonic() + req.duration_s
            state.partition_until = until
            state.heartbeat.paused_until = asyncio.get_running_loop().time() + req.duration_s
            return {"ok": True, "fault": f"partition for {req.duration_s}s"}
        state.fault = {"mode": req.mode, "remaining": req.count, "delay_ms": req.delay_ms}
        return {"ok": True, "fault": state.fault}

    return app
