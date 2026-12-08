# API Documentation — Protocol Version 1

## 1. Overview

The framework exposes two FastAPI services:

- **Coordinator:** worker registration, heartbeat handling, experiment management, result retrieval and exports.
- **Worker:** health reporting, capability reporting, batch signature verification and controlled fault injection.

Base API prefix: `/api/v1`

Interactive OpenAPI documentation:
- Coordinator: `http://<coordinator-host>:8000/docs`
- Worker: `http://<worker-host>:9001/docs`

### Authentication

All `/api/v1/*` endpoints require the shared authentication token:

```http
X-DPQC-Token: <shared-token>
```

The coordinator and worker compare the supplied token using constant-time comparison.

The `/health` endpoint is unauthenticated on both services.

### Common response codes

| Status | Meaning |
|---|---|
| 200 | Request successfully processed |
| 400 | Unsupported protocol version or invalid endpoint parameter |
| 401 | Missing or invalid authentication token |
| 403 | Fault injection is disabled on the worker |
| 404 | Requested experiment, job or live experiment state not found |
| 409 | Experiment cannot start with the currently available workers |
| 413 | Worker request body exceeds the configured size limit |
| 422 | Request body fails Pydantic validation |
| 503 | Injected worker failure or partition |

The worker enforces a maximum request body size of 32 MiB.

---

## 2. Coordinator API

### 2.1 Health

**GET `/health`**

Authentication: Not required.

Returns coordinator liveness and protocol information.

Example:

```json
{
  "status": "ok",
  "role": "coordinator",
  "version": "1.0.0",
  "protocol_version": 1
}
```

### 2.2 Worker registration

**POST `/api/v1/workers/register`**

Authentication: Required.

Registers a worker with the coordinator.

Request:

```json
{
  "protocol_version": 1,
  "worker_id": "worker-1",
  "host": "<WORKER-IP>",
  "port": 9001,
  "capabilities": {
    "algorithms": ["Ed25519", "ML-DSA-44"],
    "cpu_count_logical": 8,
    "cpu_count_physical": 4,
    "verify_processes": 1,
    "calibration_verifies_per_sec": {},
    "max_batch_jobs": 1000,
    "fault_injection_enabled": false
  },
  "machine": {
    "hostname": "worker-machine",
    "os": "Windows",
    "cpu_model": "CPU model",
    "ram_total_mb": 16384,
    "python": "3.12",
    "libraries": {}
  }
}
```

`host` is optional. If omitted, the coordinator uses the requesting peer's IP address.

The coordinator checks worker reachability using:

`GET http://<worker-host>:<worker-port>/health`

Response fields:

| Field | Description |
|---|---|
| accepted | Whether registration was accepted |
| worker_id | Registered worker identifier |
| status | Current worker status |
| reachable | Whether the coordinator can reach the worker |
| detail | Registration or reachability information |
| heartbeat_interval_s | Configured heartbeat interval |
| coordinator_time | Coordinator timestamp |

An unsupported protocol version returns HTTP 400.

### 2.3 Worker heartbeat

**POST `/api/v1/workers/heartbeat`**

Authentication: Required.

Request:

```json
{
  "worker_id": "worker-1",
  "cpu_percent": 25.0,
  "mem_percent": 40.0,
  "mem_rss_mb": 512.0,
  "outstanding_jobs": 5,
  "jobs_processed": 100,
  "uptime_s": 300.0
}
```

Response for a known worker:

```json
{
  "known": true,
  "status": "ACTIVE",
  "coordinator_time": 1730000000.0
}
```

Response for an unknown worker:

```json
{
  "known": false,
  "status": "",
  "coordinator_time": 0.0
}
```

An unknown worker should register again.

### 2.4 List workers

**GET `/api/v1/workers`**

Authentication: Required.

Returns registered workers and the most recent availability events.

Response structure:

```json
{
  "workers": [],
  "events": []
}
```

Worker information is provided through the registry's public representation.

### 2.5 Check worker reachability

**GET `/api/v1/workers/check`**

Authentication: Required.

The coordinator checks the `/health` endpoint of every registered worker.

Response structure:

```json
{
  "results": [
    {
      "worker_id": "worker-1",
      "url": "http://<WORKER-IP>:9001",
      "reachable": true,
      "detail": "",
      "status": "ACTIVE"
    }
  ]
}
```

### 2.6 Create an experiment

**POST `/api/v1/experiments`**

Authentication: Required.

Accepts an `ExperimentConfig` request.

Example:

```json
{
  "name": "six-algorithm-test",
  "kind": "distributed",
  "algorithm": "ML-DSA-44",
  "n_transactions": 1000,
  "invalid_pct": 5.0,
  "tamper_modes": ["message", "signature"],
  "seed": 12345,
  "num_signers": 16,
  "num_workers": 2,
  "scheduling_policy": "least_outstanding",
  "batch_size": 10,
  "max_inflight_batches_per_worker": 2,
  "max_attempts": 3,
  "request_timeout_s": 30.0,
  "worker_wait_timeout_s": 30.0,
  "suite_id": "example-suite",
  "notes": "Example experiment"
}
```

Successful response:

```json
{
  "experiment_id": "<generated-experiment-id>",
  "status": "PENDING"
}
```

For distributed experiments, the coordinator checks whether the requested worker pool can be selected before creating the experiment.

A worker-selection failure returns HTTP 409.

The experiment is then executed asynchronously.

### 2.7 List experiments

**GET `/api/v1/experiments`**

Authentication: Required.

Optional query parameters:

| Parameter | Description | Default |
|---|---|---|
| kind | Filter by experiment kind | None |
| suite_id | Filter by suite identifier | None |
| limit | Maximum number of returned records | 500 |

Example:

`GET /api/v1/experiments?kind=distributed&limit=20`

### 2.8 Retrieve an experiment

**GET `/api/v1/experiments/{experiment_id}`**

Authentication: Required.

Returns the persisted experiment record.

When an experiment is pending or running and live state exists, the response also includes current progress.

Returns HTTP 404 for an unknown experiment.

### 2.9 Retrieve experiment progress

**GET `/api/v1/experiments/{experiment_id}/progress`**

Authentication: Required.

Returns live experiment progress.

Returns HTTP 404 when no live state exists for the requested experiment.

### 2.10 Retrieve experiment results

**GET `/api/v1/experiments/{experiment_id}/results`**

Authentication: Required.

Response structure:

```json
{
  "experiment": {},
  "failure_events": [],
  "worker_stats": []
}
```

The response includes the experiment record, persisted failure events and per-worker statistics from the experiment summary.

### 2.11 Export experiment data

**GET `/api/v1/experiments/{experiment_id}/export`**

Authentication: Required.

Query parameters:

| Parameter | Supported values | Default |
|---|---|---|
| table | `summary`, `worker_performance`, `jobs`, `batches`, `failure_events` | `summary` |
| format | `csv`, `json` | `csv` |

Examples:

```text
/api/v1/experiments/<id>/export?table=summary&format=csv
/api/v1/experiments/<id>/export?table=jobs&format=json
/api/v1/experiments/<id>/export?table=worker_performance&format=csv
```

An unknown experiment returns HTTP 404.

An unsupported table or format returns HTTP 400.

### 2.12 Retrieve an individual job

**GET `/api/v1/jobs/{job_id}`**

Authentication: Required.

Returns the first persisted matching job record.

Returns HTTP 404 if the job identifier is unknown.

### 2.13 Coordinator overview

**GET `/api/v1/overview`**

Authentication: Required.

Provides dashboard-level information:

- Coordinator status, uptime, machine information and version.
- Active and unavailable worker counts.
- Running experiment progress.
- Total experiment count.
- Aggregated submitted, completed and failed job counts.

### 2.14 Coordinator configuration

**GET `/api/v1/config`**

Authentication: Required.

Returns supported scheduling policies and selected coordinator defaults.

The configuration includes:

- Scheduling policy.
- Batch size.
- Maximum in-flight batches per worker.
- Maximum attempts.
- Request timeout.
- Heartbeat interval.
- Heartbeat timeout.

### 2.15 Local benchmark data

**GET `/api/v1/benchmarks/local`**

Authentication: Required.

Returns discovered local benchmark CSV data under the configured results directory.

The coordinator searches for:

- `benchmark_results*.csv`
- `microbench_*.csv`

The response maps relative file paths to their CSV records.

---

## 3. Experiment Configuration Model

The coordinator validates experiment requests using `ExperimentConfig`.

Unknown fields are rejected.

| Field | Type | Default / constraints |
|---|---|---|
| name | string | `experiment` |
| kind | string | `distributed`; `baseline` or `distributed` |
| algorithm | string | `Ed25519`; must be a supported algorithm |
| n_transactions | integer | 1000; range 1–200000 |
| invalid_pct | float | 0.0; range 0–100 |
| tamper_modes | list | `["message", "signature"]` |
| seed | integer | 12345 |
| num_signers | integer | 16; range 1–10000 |
| num_workers | integer or null | None; minimum 1 |
| worker_ids | list or null | None |
| scheduling_policy | string | `least_outstanding` |
| batch_size | integer | 10; range 1–1000 |
| max_inflight_batches_per_worker | integer | 2; range 1–64 |
| max_attempts | integer | 3; range 1–20 |
| request_timeout_s | float | 30.0; must be greater than 0 |
| worker_wait_timeout_s | float | 30.0; must be greater than 0 |
| fault | object or null | None |
| suite_id | string or null | None |
| notes | string | Empty string |
| reuse_workload | boolean | True |

Supported algorithms:

- Ed25519
- ML-DSA-44
- ML-DSA-65
- ML-DSA-87
- Falcon-512
- Falcon-1024

Supported scheduling policies:

- `round_robin`
- `random`
- `least_outstanding`
- `capability_aware`

Supported tamper modes:

- `message`
- `signature`

### 3.1 Coordinator-triggered fault specification

The optional `fault` object supports:

| Field | Type | Default / constraints |
|---|---|---|
| worker_id | string or null | None |
| mode | string | `crash`; `crash`, `drop`, `hang`, `delay`, `partition` |
| after_completed_jobs | integer or null | None; minimum 0 |
| after_seconds | float or null | None; minimum 0 |
| count | integer | 1000; minimum 0 |
| delay_ms | integer | 0; minimum 0 |
| duration_s | float | 0.0; minimum 0 |

If neither `after_completed_jobs` nor `after_seconds` is provided, `after_completed_jobs` is set to zero.

Coordinator-triggered fault injection requires the participating worker to have been started with fault injection enabled.

---

## 4. Worker API

### 4.1 Health

**GET `/health`**

Authentication: Not required.

Returns worker liveness and protocol information.

Example:

```json
{
  "status": "ok",
  "worker_id": "worker-1",
  "protocol_version": 1
}
```

### 4.2 Worker status

**GET `/api/v1/status`**

Authentication: Required.

Returns:

- Worker identifier and software version.
- Supported algorithm capabilities.
- Machine information.
- Current worker metrics.
- Number of entries in the idempotency cache.
- Current fault-injection state.

### 4.3 Verify a batch of jobs

**POST `/api/v1/jobs/verify`**

Authentication: Required.

Accepts a `VerifyBatchRequest`.

Request:

```json
{
  "protocol_version": 1,
  "batch_id": "batch-001",
  "experiment_id": "experiment-001",
  "jobs": [
    {
      "job_id": "experiment-001-000001",
      "experiment_id": "experiment-001",
      "tx_id": "transaction-001",
      "algorithm": "ML-DSA-44",
      "public_key_b64": "<base64-public-key>",
      "message_b64": "<base64-message>",
      "signature_b64": "<base64-signature>"
    }
  ]
}
```

Each job contains exactly seven fields:

| Field | Description |
|---|---|
| job_id | Unique verification job identifier |
| experiment_id | Associated experiment |
| tx_id | Transaction identifier |
| algorithm | Signature algorithm |
| public_key_b64 | Base64-encoded public key |
| message_b64 | Base64-encoded message bytes |
| signature_b64 | Base64-encoded signature |

The worker receives no private keys and no ground-truth validity labels.

Validation constraints:

- `protocol_version` defaults to the current protocol version.
- `batch_id` and `experiment_id` must contain 1–200 characters.
- At least one job is required.
- A batch can contain at most 1000 jobs.
- Each job's identifiers have a maximum length of 200 characters.
- Algorithm identifiers must contain 1–40 characters.
- Extra request and job fields are rejected.

Response:

```json
{
  "batch_id": "batch-001",
  "worker_id": "worker-1",
  "results": [
    {
      "job_id": "experiment-001-000001",
      "tx_id": "transaction-001",
      "status": "ACCEPTED",
      "reason": null,
      "verify_ns": 187000,
      "duplicate": false
    }
  ],
  "worker_queue_ns": 0,
  "worker_handle_ns": 412000,
  "worker_verify_total_ns": 187000
}
```

Supported per-job statuses:

| Status | Meaning |
|---|---|
| ACCEPTED | Signature verification succeeded |
| REJECTED | Signature verification produced a negative verdict |
| ERROR | Job input could not be processed |

Response timing fields:

- `worker_queue_ns`: time waiting for the verification executor.
- `worker_handle_ns`: total time spent handling the worker request.
- `worker_verify_total_ns`: sum of per-job verification times.

`verify_ns` represents crypto-only verification time; decoding is excluded and key parsing is included.

#### Idempotency behavior

The worker maintains an in-memory cache indexed by `job_id`.

- Previously processed job IDs are served from the cache.
- Cached results are marked `duplicate: true`.
- Newly processed jobs are stored with `duplicate: false`.
- The cache is bounded to 200,000 entries; older entries are evicted when the limit is exceeded.

This is worker-side duplicate-result handling, not a guarantee of exactly-once execution across the entire distributed system.

#### Verification endpoint errors

| Status | Condition |
|---|---|
| 400 | Unsupported protocol version |
| 401 | Missing or invalid token |
| 413 | Request body exceeds 32 MiB |
| 422 | Invalid request structure or model constraints |
| 503 | Injected partition, drop or other unavailable-worker condition |

A structurally valid batch can still contain individual jobs that produce `ERROR`; this is distinct from a request-level HTTP failure.

### 4.4 Worker fault injection

**POST `/api/v1/admin/fault`**

Authentication: Required.

Fault injection must be enabled when starting the worker. Otherwise, the endpoint returns HTTP 403.

Request model:

| Field | Type | Default / constraints |
|---|---|---|
| mode | string | Required; `crash`, `drop`, `hang`, `delay`, `partition`, `clear` |
| count | integer | 1; range 0–1000000 |
| delay_ms | integer | 0; range 0–600000 |
| duration_s | float | 0.0; range 0–3600 |

Examples:

Clear fault state:

```json
{
  "mode": "clear"
}
```

Drop requests:

```json
{
  "mode": "drop",
  "count": 5
}
```

Delay requests:

```json
{
  "mode": "delay",
  "count": 5,
  "delay_ms": 1000
}
```

Hang requests:

```json
{
  "mode": "hang",
  "count": 5,
  "delay_ms": 5000
}
```

Partition a worker:

```json
{
  "mode": "partition",
  "duration_s": 30
}
```

Crash a worker:

```json
{
  "mode": "crash"
}
```

Behavior:

- `clear`: clears injected fault and partition state.
- `crash`: schedules worker process termination.
- `drop`: returns HTTP 503 for the configured number of affected requests.
- `hang`: delays affected requests for the configured duration.
- `delay`: delays affected requests for the configured duration.
- `partition`: temporarily rejects verification requests with HTTP 503 and pauses heartbeat reporting.

This endpoint is intended for controlled testing, not production administration.

---

## 5. Protocol and Security Notes

1. Coordinator and worker services use protocol version 1.
2. All versioned API endpoints require the shared token.
3. Health endpoints are intentionally unauthenticated for liveness checks.
4. Pydantic request models reject unknown fields where strict models are configured.
5. The worker receives public keys, messages and signatures, not private signing keys.
6. The worker verifies exact message bytes supplied in the request.
7. The worker's idempotency cache is in-memory and bounded.
8. Fault injection must be explicitly enabled at worker startup.
9. The 32 MiB request-body limit is enforced by worker middleware.
10. This API implements a Solana-inspired transaction verification testbed; it does not establish native Solana validator integration or production deployment readiness.

---

## 6. Implementation Reference

The API implementation and models are maintained in:

| File | Responsibility |
|---|---|
| `dpqc/coordinator/api.py` | Coordinator REST routes and authentication |
| `dpqc/worker/api.py` | Worker REST routes, verification and fault injection |
| `dpqc/distributed/models.py` | Pydantic protocol request and response models |
| `dpqc/distributed/protocol.py` | API paths, protocol constants and limits |
| `dpqc/benchmark/experiment_config.py` | Experiment and coordinator fault configuration |

