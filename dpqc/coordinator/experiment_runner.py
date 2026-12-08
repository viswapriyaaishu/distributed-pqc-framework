"""Runs experiments on the coordinator: workload -> jobs -> scheduler ->
HTTP dispatch -> retries -> aggregation -> persistence."""
from __future__ import annotations

import asyncio
import statistics
import time
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import httpx

from ..benchmark.experiment_config import ExperimentConfig
from ..benchmark.local_baseline import payloads_from_workload, run_sequential
from ..benchmark.metrics import (ResourceSampler, latency_stats, parallel_efficiency, speedup, throughput,
                                 worker_utilization)
from ..benchmark.workload_generator import get_workload
from ..config import Settings
from ..distributed.models import VerifyBatchResponse
from ..distributed.network_client import auth_headers, make_async_client
from ..distributed.protocol import EP_WORKER_FAULT, EP_WORKER_VERIFY
from ..distributed.retry import classify_exception
from ..distributed.serialization import dumps_body
from ..storage.repository import Repository
from ..sysinfo import machine_info
from .job_manager import COMPLETED, FAILED, Job, JobManager
from .result_aggregator import aggregate
from .scheduler import make_scheduler
from .worker_registry import ACTIVE, UNAVAILABLE, WorkerRecord, WorkerRegistry


class WorkerDownError(Exception):
    pass


@dataclass
class LiveExperiment:
    experiment_id: str
    cfg: ExperimentConfig
    phase: str = "PENDING"
    jm: Optional[JobManager] = None
    started_wall: float = field(default_factory=time.time)
    t_start_ns: int = 0
    pool_ids: list = field(default_factory=list)
    batches: list = field(default_factory=list)
    events: list = field(default_factory=list)
    first_failure_ns: dict = field(default_factory=dict)
    hb_samples: dict = field(default_factory=dict)
    down: dict = field(default_factory=dict)
    capacity: Optional[asyncio.Event] = None
    batch_counter: int = 0

    def progress(self) -> dict:
        c = self.jm.counts() if self.jm else {}
        return {"experiment_id": self.experiment_id, "phase": self.phase, "counts": c,
                "elapsed_s": round(time.time() - self.started_wall, 2),
                "batches": len(self.batches), "pool": self.pool_ids}

    def event(self, kind: str, worker_id: str = "", detail: str = ""):
        self.events.append({"ts": time.time(), "kind": kind, "worker_id": worker_id, "detail": detail})


class ExperimentRunner:
    def __init__(self, settings: Settings, registry: WorkerRegistry, repo: Repository):
        self.s, self.registry, self.repo = settings, registry, repo
        self.live: dict[str, LiveExperiment] = {}
        self._lock = asyncio.Lock()      # one experiment at a time: clean measurements

    # ------------------------------------------------------------------ API
    async def run(self, experiment_id: str, cfg: ExperimentConfig) -> None:
        ctx = LiveExperiment(experiment_id, cfg)
        self.live[experiment_id] = ctx
        async with self._lock:
            try:
                await self._run(ctx)
            except Exception as exc:      # noqa: BLE001 - record any failure
                ctx.phase = "FAILED"
                self.repo.update_experiment(experiment_id, status="FAILED", finished_at=time.time(),
                                            error=f"{type(exc).__name__}: {exc}")

    # ------------------------------------------------------------ main flow
    async def _run(self, ctx: LiveExperiment) -> None:
        cfg, eid = ctx.cfg, ctx.experiment_id
        ctx.phase = "GENERATING_WORKLOAD"
        wl, cached = await asyncio.to_thread(get_workload, cfg, Path(self.s.results_dir) / "workloads")
        payloads = await asyncio.to_thread(payloads_from_workload, wl, eid)
        jobs = [Job(job_id=p["job_id"], index=i, tx_id=p["tx_id"], algorithm=p["algorithm"],
                    expected_valid=wl.transactions[i].expected_valid, payload=p) for i, p in enumerate(payloads)]
        jm = JobManager(cfg.max_attempts)
        jm.add_jobs(jobs)
        ctx.jm = jm
        pool: list[WorkerRecord] = []
        if cfg.kind == "distributed":
            pool = self._select_pool(cfg)
            ctx.pool_ids = [w.worker_id for w in pool]
        env = {"coordinator": machine_info(), "workload": wl.stats(), "workload_cached": cached,
               "workers": {w.worker_id: {"host": w.host, "port": w.port, "machine": w.machine,
                                         "capabilities": w.capabilities} for w in pool},
               "deployment_classification": self._classify(pool)}
        self.repo.update_experiment(eid, status="RUNNING", started_at=time.time(), workload_id=wl.workload_id,
                                    environment=env)
        ctx.phase = "RUNNING"
        if cfg.kind == "baseline":
            duration_s, extra = await self._run_baseline(ctx, payloads)
        else:
            duration_s, extra = await self._run_distributed(ctx, pool)
        ctx.phase = "AGGREGATING"
        summary = self._summarise(ctx, wl.workload_id, duration_s, pool, extra)
        await asyncio.to_thread(self._persist, ctx, summary, pool)
        ctx.phase = "COMPLETED"

    # ---------------------------------------------------------- baseline
    async def _run_baseline(self, ctx: LiveExperiment, payloads: list[dict]):
        out = await asyncio.to_thread(run_sequential, payloads)
        for job, r, svc in zip(ctx.jm.jobs.values(), out["results"], out["per_job_service_ns"]):
            job.attempts = 1
            ctx.jm.complete(job.job_id, "local", r["status"], r["reason"], r["verify_ns"], svc)
        return out["duration_s"], {"resources": out["resources"]}

    # --------------------------------------------------------- distributed
    def _select_pool(self, cfg: ExperimentConfig) -> list[WorkerRecord]:
        active = [w for w in self.registry.list() if w.status == ACTIVE]
        if cfg.worker_ids:
            by_id = {w.worker_id: w for w in active}
            missing = [i for i in cfg.worker_ids if i not in by_id]
            if missing:
                raise RuntimeError(f"requested workers not ACTIVE: {missing}")
            return [by_id[i] for i in cfg.worker_ids]
        n = cfg.num_workers or len(active)
        if len(active) < n:
            raise RuntimeError(f"need {n} ACTIVE workers, only {len(active)} registered")
        return active[:n]

    def _classify(self, pool: list[WorkerRecord]) -> str:
        if not pool:
            return "local_only"
        me = machine_info()["hostname"]
        loop = {"127.0.0.1", "localhost", "::1"}
        if all(w.host in loop or w.machine.get("hostname") == me for w in pool):
            return "localhost_multi_process (workers share the coordinator's machine - NOT a multi-machine measurement)"
        hosts = sorted({w.machine.get("hostname", w.host) for w in pool})
        return f"multi_host ({len(hosts)} distinct worker hostnames: {', '.join(hosts)})"

    async def _run_distributed(self, ctx: LiveExperiment, pool: list[WorkerRecord]):
        cfg, jm, reg = ctx.cfg, ctx.jm, self.registry
        sched = make_scheduler(cfg.scheduling_policy, seed=cfg.seed)
        ctx.capacity = asyncio.Event()
        ctx.down = {w.worker_id: asyncio.Event() for w in pool}
        pool_ids = {w.worker_id for w in pool}
        events_from = time.time()

        def on_status(worker_id: str, status: str, reason: str):
            if worker_id not in pool_ids:
                return
            if status == UNAVAILABLE:
                ctx.down[worker_id].set()
                ctx.first_failure_ns.setdefault(worker_id, time.perf_counter_ns())
            else:
                ctx.down[worker_id] = asyncio.Event()
            ctx.capacity.set()

        reg.add_listener(on_status)
        tasks: set[asyncio.Task] = set()
        sampler_task = asyncio.create_task(self._hb_sampler(ctx, pool))
        fault_task = asyncio.create_task(self._fault_injector(ctx, pool)) if cfg.fault else None
        client = make_async_client(cfg.request_timeout_s)
        proc = ResourceSampler()
        proc.__enter__()
        ctx.t_start_ns = t_start = time.perf_counter_ns()
        no_worker_since: float | None = None
        try:
            while not jm.all_done():
                now = time.time()
                eligible = [w for w in pool if reg.is_eligible(w, now)]
                candidates = [w for w in eligible
                              if w.outstanding_batches < (cfg.max_inflight_batches_per_worker if w.status == ACTIVE else 1)]
                if jm.pending_count() > 0 and not eligible:
                    no_worker_since = no_worker_since or now
                    if now - no_worker_since > cfg.worker_wait_timeout_s:
                        failed = jm.fail_pending("no_available_workers")
                        ctx.event("job_permanent_failure", "", f"{len(failed)} pending jobs: no available workers")
                        continue
                else:
                    no_worker_since = None
                batch, chosen = [], None
                if candidates and jm.pending_count() > 0:
                    first = sched.select(candidates, cfg.batch_size, cfg.algorithm)
                    for w in [first] + [c for c in candidates if c is not first]:
                        batch = jm.next_batch(cfg.batch_size, w.worker_id)
                        if batch:
                            chosen = w
                            break
                    if not batch and len(eligible) == len(candidates):
                        jm.relax_exclusions()         # nobody else can take them
                        continue
                if batch:
                    if chosen.status != ACTIVE:       # circuit-breaker probe
                        ctx.down[chosen.worker_id] = asyncio.Event()
                        ctx.event("probe_batch", chosen.worker_id, "probing worker after dispatch failures")
                    jm.mark_in_flight(batch, chosen.worker_id)
                    chosen.assigned_jobs += len(batch)
                    chosen.outstanding_jobs += len(batch)
                    chosen.outstanding_batches += 1
                    t = asyncio.create_task(self._send(ctx, client, chosen, batch))
                    tasks.add(t)
                    t.add_done_callback(tasks.discard)
                    await asyncio.sleep(0)
                    continue
                ctx.capacity.clear()
                with suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(ctx.capacity.wait(), timeout=0.2)
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
            duration_s = (time.perf_counter_ns() - t_start) / 1e9
        finally:
            proc.__exit__(None, None, None)
            reg.remove_listener(on_status)
            sampler_task.cancel()
            if fault_task:
                fault_task.cancel()
            for t in tasks:
                t.cancel()
            await client.aclose()
        ctx.events.extend(e for e in reg.events if e["ts"] >= events_from and e["worker_id"] in pool_ids)
        return duration_s, {"resources": proc.summary()}

    async def _send(self, ctx: LiveExperiment, client: httpx.AsyncClient, w: WorkerRecord, batch: list[Job]):
        cfg, jm, reg = ctx.cfg, ctx.jm, self.registry
        ctx.batch_counter += 1
        batch_id = f"{ctx.experiment_id}-b{ctx.batch_counter:05d}"
        body = dumps_body({"protocol_version": 1, "batch_id": batch_id, "experiment_id": ctx.experiment_id,
                           "jobs": [j.payload for j in batch]})
        sent_ns = time.perf_counter_ns()
        failure, parsed, resp_bytes, rtt = None, None, 0, 0
        try:
            post = asyncio.ensure_future(client.post(w.base_url + EP_WORKER_VERIFY, content=body,
                                                     headers=auth_headers(self.s.auth_token)))
            down = asyncio.ensure_future(ctx.down[w.worker_id].wait())
            done, _ = await asyncio.wait({post, down}, return_when=asyncio.FIRST_COMPLETED)
            if post in done:
                down.cancel()
                r = post.result()
                rtt = time.perf_counter_ns() - sent_ns
                resp_bytes = len(r.content)
                if r.status_code != 200:
                    failure = "http_error"
                else:
                    try:
                        parsed = VerifyBatchResponse.model_validate_json(r.content)
                        if [x.job_id for x in parsed.results] != [j.job_id for j in batch]:
                            failure, parsed = "invalid_response", None
                    except Exception:
                        failure = "invalid_response"
            else:
                post.cancel()
                await asyncio.gather(post, return_exceptions=True)
                raise WorkerDownError()
        except WorkerDownError:
            failure = "worker_down"
            rtt = time.perf_counter_ns() - sent_ns
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            failure = classify_exception(exc)
            rtt = time.perf_counter_ns() - sent_ns
        finally:
            w.outstanding_jobs = max(0, w.outstanding_jobs - len(batch))
            w.outstanding_batches = max(0, w.outstanding_batches - 1)
            w.bytes_tx += len(body)
            w.bytes_rx += resp_bytes

        rec = {"batch_id": batch_id, "worker_id": w.worker_id, "n_jobs": len(batch), "request_bytes": len(body),
               "response_bytes": resp_bytes, "rtt_ns": rtt, "sent_at_ns": sent_ns, "worker_handle_ns": 0,
               "worker_queue_ns": 0, "worker_verify_ns": 0, "network_overhead_ns": 0,
               "outcome": "ok", "failure_class": None}
        if failure is None and parsed is not None:
            rec.update(worker_handle_ns=parsed.worker_handle_ns, worker_queue_ns=parsed.worker_queue_ns,
                       worker_verify_ns=parsed.worker_verify_total_ns,
                       network_overhead_ns=max(0, rtt - parsed.worker_handle_ns))
            new = 0
            for res in parsed.results:
                if jm.complete(res.job_id, w.worker_id, res.status, res.reason, res.verify_ns, rtt):
                    new += 1
                    w.verify_ns_total += res.verify_ns
                    w.verify_count += 1
            w.completed_jobs += new
            rate = len(batch) / (rtt / 1e9) if rtt else 0.0
            w.ewma_jobs_per_s = rate if not w.ewma_jobs_per_s else 0.7 * w.ewma_jobs_per_s + 0.3 * rate
            reg.record_dispatch_success(w.worker_id)
        else:
            rec.update(outcome="failed", failure_class=failure)
            ctx.first_failure_ns.setdefault(w.worker_id, time.perf_counter_ns())
            w.failed_jobs += len(batch)
            if failure != "worker_down":
                reg.record_dispatch_failure(w.worker_id, failure)
            requeued, failed = jm.fail_batch(batch, w.worker_id, failure)
            ctx.event("batch_failure", w.worker_id, f"{failure}: {len(batch)} jobs, {len(requeued)} requeued, {len(failed)} failed")
            if requeued:
                ctx.event("jobs_reassigned", w.worker_id, f"{len(requeued)} jobs requeued for another attempt")
            if failed:
                ctx.event("job_permanent_failure", w.worker_id, f"{len(failed)} jobs exhausted {cfg.max_attempts} attempts")
        ctx.batches.append(rec)
        ctx.capacity.set()

    async def _hb_sampler(self, ctx: LiveExperiment, pool: list[WorkerRecord]):
        while True:
            for w in pool:
                if w.status == ACTIVE:
                    ctx.hb_samples.setdefault(w.worker_id, []).append((w.cpu_percent, w.mem_percent, w.mem_rss_mb))
            await asyncio.sleep(1.0)

    async def _fault_injector(self, ctx: LiveExperiment, pool: list[WorkerRecord]):
        f = ctx.cfg.fault
        target = next((w for w in pool if w.worker_id == f.worker_id), None) if f.worker_id else pool[0]
        if target is None:
            ctx.event("fault_error", f.worker_id or "", "target worker is not in the participating pool")
            return
        t0 = time.time()
        while True:
            done = ctx.jm.counts()[COMPLETED]
            if f.after_seconds is not None and time.time() - t0 >= f.after_seconds:
                break
            if f.after_seconds is None and done >= (f.after_completed_jobs or 0):
                break
            await asyncio.sleep(0.02)
        body = {"mode": f.mode, "count": f.count, "delay_ms": f.delay_ms, "duration_s": f.duration_s}
        try:
            async with httpx.AsyncClient(timeout=5.0) as c:
                r = await c.post(target.base_url + EP_WORKER_FAULT, json=body, headers=auth_headers(self.s.auth_token))
            ctx.event("fault_injected", target.worker_id,
                      f"mode={f.mode} at {done} completed jobs -> HTTP {r.status_code}")
            ctx.first_failure_ns.setdefault(target.worker_id + ":injected", time.perf_counter_ns())
        except Exception as exc:  # noqa: BLE001
            ctx.event("fault_error", target.worker_id, f"{type(exc).__name__}: {exc}")

    # ------------------------------------------------------------- summary
    def _summarise(self, ctx: LiveExperiment, workload_id: str, duration_s: float, pool, extra: dict) -> dict:
        cfg, jm = ctx.cfg, ctx.jm
        s = aggregate(jm)
        ok_batches = [b for b in ctx.batches if b["outcome"] == "ok"]
        n_workers = len(pool)
        summary = {**s, "duration_s": duration_s, "throughput_tps": throughput(s["verified"], duration_s),
                   "workload_id": workload_id, "algorithm": cfg.algorithm, "kind": cfg.kind,
                   "num_workers": n_workers, "scheduling_policy": cfg.scheduling_policy if cfg.kind == "distributed" else None,
                   "batch_size": cfg.batch_size if cfg.kind == "distributed" else None,
                   "invalid_pct": cfg.invalid_pct, "coordinator_resources": extra.get("resources"),
                   "timing_definitions": {
                       "duration_s": "first dispatch -> last job terminal; excludes workload generation/signing",
                       "crypto_latency_ms": "worker-side crypto verify only (key parse included, base64 decode and network excluded)",
                       "service_latency_ms": "per-job dispatch->response time (HTTP batch RTT incl. network, serialization, worker queue+verify); baseline: decode+verify call",
                       "queue_wait_ms": "enqueue -> first dispatch (coordinator-side backlog)"}}
        waits = [(j.first_dispatch_ns - j.enqueue_ns) / 1e6 for j in jm.jobs.values() if j.first_dispatch_ns]
        summary["queue_wait_ms"] = latency_stats(waits) if cfg.kind == "distributed" else None
        # network
        if cfg.kind == "distributed":
            req = sum(b["request_bytes"] for b in ctx.batches)
            resp = sum(b["response_bytes"] for b in ctx.batches)
            net_ns = sum(b["network_overhead_ns"] for b in ok_batches)
            summary["network"] = {
                "batches_sent": len(ctx.batches), "batches_ok": len(ok_batches),
                "request_bytes_total": req, "response_bytes_total": resp, "total_bytes": req + resp,
                "request_bytes_per_tx": req / max(s["total_submitted"], 1),
                "response_bytes_per_tx": resp / max(len(ok_batches) and sum(b["n_jobs"] for b in ok_batches), 1),
                "avg_rtt_ms": statistics.fmean([b["rtt_ns"] / 1e6 for b in ok_batches]) if ok_batches else None,
                "avg_worker_handle_ms": statistics.fmean([b["worker_handle_ns"] / 1e6 for b in ok_batches]) if ok_batches else None,
                "network_overhead_ms_total": net_ns / 1e6,
                "network_overhead_ms_per_tx": net_ns / 1e6 / max(sum(b["n_jobs"] for b in ok_batches), 1),
                "cumulative_rtt_s": sum(b["rtt_ns"] for b in ok_batches) / 1e9,
                "note": "payload bytes only (HTTP body); headers/TCP/TLS not included. Overhead = RTT - worker handler time (network + (de)serialisation + HTTP stack). RTTs of concurrent batches overlap, so cumulative_rtt_s can exceed duration_s."}
        # per worker
        per_worker = []
        for w in pool:
            bs = [b for b in ctx.batches if b["worker_id"] == w.worker_id]
            ok = [b for b in bs if b["outcome"] == "ok"]
            done_jobs = sum(1 for j in jm.jobs.values() if j.worker_id == w.worker_id and j.state == COMPLETED)
            verify_ns = sum(b["worker_verify_ns"] for b in ok)
            hb = ctx.hb_samples.get(w.worker_id, [])
            procs = (w.capabilities or {}).get("verify_processes", 1)
            per_worker.append({
                "worker_id": w.worker_id, "host": w.host, "hostname": w.machine.get("hostname"),
                "jobs_assigned": sum(b["n_jobs"] for b in bs), "jobs_completed": done_jobs,
                "batches_ok": len(ok), "batches_failed": len(bs) - len(ok),
                "failed_job_attempts": sum(b["n_jobs"] for b in bs if b["outcome"] != "ok"),
                "request_bytes": sum(b["request_bytes"] for b in bs), "response_bytes": sum(b["response_bytes"] for b in bs),
                "avg_rtt_ms": statistics.fmean([b["rtt_ns"] / 1e6 for b in ok]) if ok else None,
                "avg_verify_ms": verify_ns / 1e6 / max(sum(b["n_jobs"] for b in ok), 1),
                "verify_seconds": verify_ns / 1e9,
                "utilization": worker_utilization(verify_ns, duration_s, procs),
                "share_of_jobs": done_jobs / max(s["total_submitted"], 1),
                "cpu_percent_mean": statistics.fmean([x[0] for x in hb]) if hb else None,
                "mem_percent_mean": statistics.fmean([x[1] for x in hb]) if hb else None,
                "mem_rss_mb_mean": statistics.fmean([x[2] for x in hb]) if hb else None,
                "verify_processes": procs})
        summary["per_worker"] = per_worker
        participating = sum(1 for p in per_worker if p["jobs_completed"] > 0)
        summary["participating_workers"] = participating
        # speedup vs matching sequential baseline
        if cfg.kind == "distributed":
            base = self.repo.find_baseline(workload_id, cfg.algorithm)
            if base and base.get("summary"):
                bd = base["summary"]["duration_s"]
                sp = speedup(bd, duration_s)
                summary.update(baseline_experiment_id=base["experiment_id"], baseline_duration_s=bd, speedup=sp,
                               parallel_efficiency=parallel_efficiency(sp, n_workers),
                               parallel_efficiency_participating=parallel_efficiency(sp, participating))
            else:
                summary.update(baseline_experiment_id=None, speedup=None, parallel_efficiency=None)
        # fault tolerance
        summary["fault_tolerance"] = self._fault_summary(ctx, summary)
        return summary

    def _fault_summary(self, ctx: LiveExperiment, summary: dict) -> dict:
        jm = ctx.jm
        failed_workers = sorted({b["worker_id"] for b in ctx.batches if b["outcome"] == "failed"})
        out = {"worker_failures_detected": len([e for e in ctx.events if e["kind"] == "worker_unavailable"]),
               "failed_batches": sum(1 for b in ctx.batches if b["outcome"] == "failed"),
               "workers_with_failed_batches": failed_workers,
               "jobs_requiring_reassignment": len(jm.reassigned_job_ids),
               "retry_attempts": jm.retry_attempts, "jobs_recovered": summary["recovered_jobs"],
               "jobs_permanently_failed": summary["failed_jobs"], "duplicates_ignored": jm.duplicates_ignored,
               "per_worker": {}}
        recovered_done = [j.done_ns for j in jm.jobs.values() if j.recovered]
        for wid in failed_workers:
            t_fail = ctx.first_failure_ns.get(wid)
            bs = [b for b in ctx.batches if b["worker_id"] == wid]
            out["per_worker"][wid] = {
                "jobs_assigned_before_failure": sum(b["n_jobs"] for b in bs if b["sent_at_ns"] < t_fail),
                "jobs_completed_before_failure": sum(b["n_jobs"] for b in bs
                                                     if b["outcome"] == "ok" and b["sent_at_ns"] + b["rtt_ns"] < t_fail)}
            if t_fail and recovered_done:
                out["recovery_time_s"] = max(0.0, (max(recovered_done) - t_fail) / 1e9)
        out.setdefault("recovery_time_s", None)
        return out

    # ------------------------------------------------------------ persist
    def _persist(self, ctx: LiveExperiment, summary: dict, pool) -> None:
        eid = ctx.experiment_id
        self.repo.save_jobs(eid, ctx.jm.jobs.values())
        if ctx.batches:
            self.repo.save_batches(eid, ctx.batches)
        if ctx.events:
            self.repo.save_failure_events(eid, ctx.events)
        if summary.get("per_worker"):
            self.repo.save_worker_stats(eid, summary["per_worker"])
        self.repo.update_experiment(eid, status="COMPLETED", finished_at=time.time(), summary=summary)
