# Architecture

> **Scope statement.** This is a *Solana-inspired distributed signature-verification testbed*. It is **not** a modified Solana validator, uses **no** native Solana transaction format, and its throughput numbers are **not** blockchain TPS. It evaluates only the digital-signature verification workload: spreading it over several machines and measuring cost.

## 1. Components

| Component | Process | Responsibility |
|---|---|---|
| **Coordinator / client** (`dpqc/coordinator`, `dpqc/client`) | 1 per experiment network | Generates synthetic transactions, holds **all private keys**, signs, builds jobs, registers/monitors workers, schedules, retries, aggregates, persists (SQLite), serves REST API |
| **Worker** (`dpqc/worker`) | One or more per laptop | Registers, heartbeats, receives jobs, performs *real* verification, returns ACCEPTED/REJECTED/ERROR + latency. Never sees a private key |
| **Dashboard** (`dpqc/dashboard`) | optional | Streamlit/Plotly reader of the coordinator API |
| **Experiment CLI** (`dpqc/benchmark`) | on any machine | Submits experiment suites over HTTP; local baseline; microbenchmark; report generator |

Transport: HTTP/1.1 + JSON over FastAPI/Uvicorn; client `httpx`. Binary fields are Base64 (RFC 4648). Auth: shared token header `X-DPQC-Token`.

## 2. Overall system architecture

> **Reference topology:** The following diagram reflects the completed physical evaluation topology: Laptop A hosted the coordinator and three workers, while Laptop B hosted one additional worker. The diagram is illustrative; worker placement can be changed through deployment configuration.

```mermaid
flowchart LR
  subgraph A["Laptop A - Coordinator + Workers 1-3"]
    CLI["Experiment CLI / Dashboard"] -->|REST| API["Coordinator API (FastAPI)"]
    API --> RUN["Experiment runner"]
    RUN --> WG["Workload generator + signer"]
    RUN --> JM["Job manager (retries, dedup)"]
    RUN --> SCH["Scheduler (RR / random / least-outstanding / capability)"]
    RUN --> REG["Worker registry + heartbeat monitor"]
    RUN --> DB[("SQLite results")]
    W1["Worker 1 API + verification"]
    W2["Worker 2 API + verification"]
    W3["Worker 3 API + verification"]
  end
  subgraph B["Laptop B - Worker 4"]
    W4["Worker 4 API + verification"]
  end
  SCH -->|"POST /api/v1/jobs/verify (batch: pk, msg, sig)"| W1 & W2 & W3 & W4
  W1 & W2 & W3 & W4 -->|"register, heartbeat"| API
```

## 3. Transaction signing and verification sequence

```mermaid
sequenceDiagram
    participant G as Workload Generator
    participant K as Key Pool
    participant S as Scheduler
    participant W as Worker
    participant J as Job Manager

    G->>G: Build transaction dictionary
    G->>G: Generate canonical JSON bytes M
    G->>K: Sign M using private key
    Note over G,K: Private keys remain on the coordinator
    K-->>G: Return signature
    G->>G: Optionally tamper with message or signature
    G->>J: Submit job with job ID, transaction ID, algorithm, public key, message and signature
    Note over G,J: Ground truth is retained locally
    S->>W: POST batch of verification jobs
    W->>W: Decode Base64 fields
    W->>W: Execute provider.verify
    W-->>S: Return ACCEPTED, REJECTED or ERROR
    Note over W,S: Response includes verification and worker timings
    S->>J: Complete job with verification result
    J->>J: Apply first-verdict-wins rule
    J->>J: Compare result against ground truth
```

## 4. Worker registration and heartbeat

```mermaid
sequenceDiagram
  participant W as Worker
  participant C as Coordinator
  W->>W: start API, warm-up, calibrate (verifies/s per algorithm)
  loop until accepted
    W->>C: POST /api/v1/workers/register {id, host, port, capabilities, machine}
    C->>W: GET /health (reverse reachability test: firewall check)
    C-->>W: {accepted, reachable, heartbeat_interval}
  end
  loop every heartbeat_interval
    W->>C: POST /api/v1/workers/heartbeat {cpu, mem, outstanding, processed}
    C-->>W: {known}
  end
  Note over W,C: known=false (coordinator restarted) -> worker re-registers
```

## 5. Job scheduling and execution

```mermaid
flowchart TD
  P["Pending queue"] --> L{"eligible workers with free slots?"}
  L -- no --> WAIT["wait (capacity event / 200 ms)"] --> L
  L -- yes --> POL["scheduler.select(candidates)"]
  POL --> NB["job_manager.next_batch(batch_size, prefer not previously-failed worker)"]
  NB --> SEND["HTTP POST batch (timeout)"]
  SEND -- 200 + valid body --> DONE["complete() each job; first verdict wins"]
  SEND -- timeout / connect error / 5xx / worker_down --> FAIL["fail_batch(): requeue or mark FAILED if attempts exhausted"]
  FAIL --> P
  DONE --> END{"all jobs terminal?"}
  END -- no --> L
  END -- yes --> AGG["aggregate + persist"]
```

## 6. Failure detection and recovery

```mermaid
stateDiagram-v2
    [*] --> ACTIVE: Worker registers and is reachable

    ACTIVE --> UNAVAILABLE: Heartbeat timeout
    ACTIVE --> UNAVAILABLE: Consecutive dispatch failures

    UNAVAILABLE --> ACTIVE: Worker re-registers
    UNAVAILABLE --> ACTIVE: Heartbeat resumes and health check succeeds
    UNAVAILABLE --> ACTIVE: Cooldown expires and worker probe succeeds
```

When a worker becomes UNAVAILABLE, in-flight requests to it are cancelled rather than waiting for the HTTP timeout. The affected batch is failed through the job manager: jobs with retry attempts remaining are re-queued for dispatch, while jobs that have exhausted their attempts are marked FAILED.

## 7. Distributed experiment workflow

```mermaid
flowchart LR
  S1["Start coordinator"] --> S2["Start workers (other laptops)"] --> S3["Workers register; verify with check_network"]
  S3 --> S4["A: baseline (sequential, same workload)"] --> S5["C: 1..N workers, same workload bytes"]
  S5 --> S6["D: repeat per algorithm"] --> S7["G: scheduling policies"] --> S8["F: fault injection"]
  S8 --> S9["Export CSV/JSON; dashboard; report.py tables"]
```

## 8. Data flow summary

1. `workload_generator` -> `Transaction` list (public data + ground truth) -> cached `.jsonl.gz` (no secret keys).
2. `payloads_from_workload` -> wire jobs (`VerifyJob` has `extra="forbid"`: a secret-key field cannot be added).
3. Runner dispatches batches; worker returns `VerifyBatchResponse`.
4. `JobManager` + `result_aggregator` -> summary; `Repository` persists experiments, jobs, batches, failure events, worker stats.
5. Dashboard/exports read the persisted data only.

