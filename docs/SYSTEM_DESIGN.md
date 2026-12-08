# System Design

## 1. Job lifecycle (`coordinator/job_manager.py`)

```
PENDING --mark_in_flight--> IN_FLIGHT --complete--> COMPLETED (terminal)
   ^                            |
   |  fail_batch (attempts < max_attempts, retryable)
   +----------------------------+
                                |  fail_batch (attempts exhausted / non-retryable) or fail_pending
                                v
                             FAILED (terminal)
```
* A **job** = one transaction verification (`job_id = <experiment_id>-<index>`). A **batch** = up to `batch_size` jobs in one HTTP request (default 10; `1` = one request per transaction). Scheduling decisions are per batch; retries/results are per job.
* **First verdict wins.** `complete()` on an already-terminal job is ignored and counted in `duplicates_ignored`. A result arriving for a job that was already re-queued (slow worker answering after we gave up) is accepted once (`late_results_accepted`) and the retry's result is then ignored. Hence a retried job is **never counted twice**.
* Worker-side idempotency: the worker caches `job_id -> result` (bounded LRU, 200k entries); a re-sent job is *not re-verified* and is flagged `duplicate=true`.
* Retries are bounded by `max_attempts` (default 3, includes the first attempt). A retried job avoids the worker it failed on if another is available; if no alternative exists the exclusion is relaxed (single-worker recovery).
* If no eligible worker exists for `worker_wait_timeout_s` the remaining pending jobs are marked FAILED (`no_available_workers`) - the experiment ends instead of hanging, and reports them as failed.

## 2. Failure taxonomy - these are different things

| Concept | Meaning | Where recorded | Counts as verdict? |
|---|---|---|---|
| **Invalid transaction signature** | Crypto says the signature does not match message/key. *Expected behaviour for tampered transactions.* | job `status=REJECTED` | **Yes** - a correct rejection |
| **Cryptographic verification failure** | Same as above (verify returned False). Never "worker failure" | `rejected` | Yes |
| **Verification error (malformed input)** | Undecodable Base64, unknown algorithm, wrong-length public key, missing field. Not a judgement on the signature; **never ACCEPTED** | job `status=ERROR`, `verification_errors` | No (terminal, not retried: deterministic) |
| **Network timeout** | Request exceeded `request_timeout_s`; worker may be alive | batch `failure_class=network_timeout` | No - retried |
| **Connection error** | TCP connect/reset/read failure | `connection_error` | No - retried |
| **HTTP error** | Worker answered non-2xx (e.g. injected 503) | `http_error` | No - retried |
| **Worker failure** | Coordinator declared the worker UNAVAILABLE (heartbeat timeout / repeated dispatch failures) | `worker_unavailable` events | n/a |
| **Job failure (permanent)** | Retries exhausted or no worker available | job `state=FAILED`, `failed_jobs` | **No** - failures never become verdicts |

Invariant checked in tests: `accepted + rejected + failed_jobs + verification_errors == total_submitted` and `verdict_mismatches == 0` after every experiment.

## 3. Scheduling policies (`coordinator/scheduler.py`)

Only workers that are *eligible* (ACTIVE with a free in-flight slot; or one probe slot for a circuit-broken worker) are passed to the policy, so unavailable workers never get jobs.

| Policy | Rule |
|---|---|
| `round_robin` | next worker id after the last chosen (stable under membership change) |
| `random` | seeded `random.Random(seed)` choice (reproducible) |
| `least_outstanding` | fewest in-flight jobs; ties by id |
| `capability_aware` | minimise `(outstanding + batch) / capability`; capability = measured EWMA jobs/s, else the worker's start-up calibration (verifies/s for the algorithm x `verify_processes`), else 1 |

Per-worker `max_inflight_batches_per_worker` (default 2) pipelines requests so network latency does not idle a worker.

## 4. Availability state machine

See `ARCHITECTURE.md` section 6. Parameters (`config/default.yaml`): `heartbeat_interval_s=2`, `heartbeat_timeout_s=6`, `failure_threshold=2`, `probe_cooldown_s=4`. A re-registering worker (restart) keeps its lifetime counters but resets availability.
The worker's heartbeat client re-registers if the coordinator forgets it (coordinator restart) and keeps retrying while the coordinator is unreachable.

## 5. Failure injection (testing only)

Workers started with `--enable-fault-injection` accept authenticated `POST /api/v1/admin/fault`:
`crash` (process exits), `drop` (HTTP 503 for N requests), `hang`/`delay` (sleep before answering), `partition` (503 + heartbeats paused for D seconds), `clear`. Without the flag the endpoint returns 403. The coordinator can trigger a fault during an experiment (`fault` in the experiment config, triggered after N completed jobs or T seconds). You can also inject a real fault by closing a worker window, killing its process or unplugging its network.

## 6. Metric definitions (also `benchmark/metrics.py`)

| Metric | Definition |
|---|---|
| duration | first dispatch -> last job terminal. **Excludes** workload generation and signing |
| throughput | jobs with a cryptographic verdict (ACCEPTED+REJECTED) / duration |
| crypto latency | worker-measured time inside `provider.verify` (public-key parse included; Base64 decode, JSON and network excluded) |
| end-to-end (service) latency | per job: batch dispatch -> response received at coordinator (network + serialisation + worker queue + verify). Baseline: decode+verify call |
| queue wait | coordinator enqueue -> first dispatch (all jobs are enqueued at t0, so this grows with backlog by construction) |
| network overhead | batch RTT - worker handler time (derived: wire + (de)serialisation + HTTP stack). Payload bytes only, no headers/TCP |
| speedup | baseline duration / distributed duration, matched on `workload_id` + algorithm, **measured both ways** |
| parallel efficiency | speedup / number of workers (also reported per *participating* worker) |
| worker utilisation | sum of worker crypto time / (duration x verify_processes) |
| percentiles | linear interpolation between closest ranks (NumPy default) |

## 7. Concurrency model

Coordinator: one asyncio loop (all registry/job state mutated on it, so no locks); CPU-heavy work (workload generation, baseline, SQLite bulk inserts) runs in threads; one experiment at a time (a lock) so measurements are not contaminated. Worker: asyncio server; verification in a single dedicated thread (`--verify-processes 1`) or a process pool (`N>1`).


## 8. Physical deployment and validation scope

The completed physical evaluation used two Windows 11 laptops:

- Laptop A hosted the coordinator and three worker processes.
- Laptop B hosted one additional worker process.
- Four worker processes participated across the two machines.

The physical benchmark evaluation included 36 main runs across six
algorithms, baseline and distributed configurations, and three repeats.
The scheduling evaluation recorded 90 runs, including 54 explicit
scheduling-policy comparison runs.

Physical fault-injection validation covered two scenarios, each submitting
5,000 jobs:

- Worker network partition.
- Worker crash.

Both physical fault experiments completed with zero verdict mismatches
and zero permanently failed jobs. Each recorded 30 recovered jobs.

The historical localhost fault-injection evaluation separately covered
worker crash, dropped requests and network partition.

The fault-injection mechanisms described in Section 5 are supported
testing capabilities; they should not be interpreted as proof that every
fault type was exercised in the final physical deployment.

First-verdict-wins and worker-side idempotency prevent duplicate result
accounting in the tested implementation. They do not establish formal
exactly-once execution, Byzantine fault tolerance or production-grade
availability.

See `TESTING.md`, `RESULTS_AND_ANALYSIS.md` and
`EXPERIMENTAL_METHODOLOGY.md` for detailed evidence and limitations.
