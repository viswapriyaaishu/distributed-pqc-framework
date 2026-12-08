# User Guide

## 1. Project overview

The Distributed Post-Quantum Cryptographic Transaction Verification Framework is a Solana-inspired testbed for evaluating signature-verification workloads across coordinator and worker processes.

It supports six cryptographic algorithms:

- Ed25519
- ML-DSA-44
- ML-DSA-65
- ML-DSA-87
- Falcon-512
- Falcon-1024

The project measures verification throughput, latency, scheduling behaviour, worker performance, and fault recovery.

It does not modify a Solana validator, use native Solana transaction wire encoding, or measure blockchain TPS.

## 2. Main components

| Component | Responsibility |
|---|---|
| Coordinator | Generates and signs synthetic transactions, schedules verification jobs, aggregates results |
| Worker | Verifies signatures and returns verification results |
| Experiment runner | Submits individual experiments and benchmark suites |
| Dashboard | Displays worker status, experiments, and performance results |
| SQLite storage | Persists experiment and worker information |
| Report generator | Produces Markdown reports from experiment results |

The coordinator retains signing private keys. Workers receive verification data and public keys, not private signing keys.

## 3. Environment setup

Open PowerShell in the repository root.

For a new installation:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\scripts\setup_windows.ps1
```

The setup script creates `.venv`, installs dependencies, installs the project in editable mode, and creates `.env` if needed.

The authentication token is stored in:

```text
.env
```

Do not commit this file.

## 4. Quick start on one machine

This configuration runs the coordinator and multiple worker processes on one Windows machine. It is useful for protocol, correctness, and localhost performance experiments.

First ensure `.env` exists and contains `DPQC_AUTH_TOKEN`.

### Terminal 1: Coordinator

```powershell
.\scripts\start_coordinator.ps1
```

### Terminal 2: Worker 1

```powershell
.\scripts\start_worker.ps1 `
    -CoordinatorUrl "http://127.0.0.1:8000" `
    -WorkerId worker-1 `
    -AdvertiseHost "127.0.0.1"
```

### Terminal 3: Worker 2

```powershell
.\scripts\start_worker.ps1 `
    -CoordinatorUrl "http://127.0.0.1:8000" `
    -Port 9002 `
    -WorkerId worker-2 `
    -AdvertiseHost "127.0.0.1"
```

### Terminal 4: Worker 3

```powershell
.\scripts\start_worker.ps1 `
    -CoordinatorUrl "http://127.0.0.1:8000" `
    -Port 9003 `
    -WorkerId worker-3 `
    -AdvertiseHost "127.0.0.1"
```

Keep all service terminals running.

## 5. Verify workers

Open:

```text
http://127.0.0.1:8000/docs
```

Use the configured `X-DPQC-Token` for authenticated API requests.

Useful endpoints:

| Endpoint | Purpose |
|---|---|
| `GET /health` | Coordinator liveness |
| `GET /api/v1/workers` | Registered worker information |
| `GET /api/v1/workers/check` | Coordinator-to-worker reachability |
| `GET /api/v1/experiments` | Experiment listing |
| `GET /api/v1/experiments/{id}` | Experiment details and progress |
| `GET /api/v1/jobs/{job_id}` | Job lookup |

See `API_DOCUMENTATION.md` for request and response schemas.

## 6. Run benchmark suites

The project's PowerShell runner is:

```text
scripts/run_experiment.ps1
```

Example for 1,000 transactions:

```powershell
.\scripts\run_experiment.ps1 `
    -N 1000 `
    -Repeats 3 `
    -BatchSize 10 `
    -WorkerCounts @(1,2,3) `
    -SuiteId "my_six_algorithm_1000"
```

Example for 5,000 transactions:

```powershell
.\scripts\run_experiment.ps1 `
    -N 5000 `
    -Repeats 3 `
    -BatchSize 10 `
    -WorkerCounts @(1,2,3) `
    -SuiteId "my_six_algorithm_5000"
```

The default algorithm configuration contains all six supported algorithms.

The commands above are illustrative benchmark examples. They do not reproduce the recorded historical localhost suites or the final physical multi-laptop evaluation.

The suite runner performs baseline and distributed configurations and saves the resulting suite files under:

```text
results/suites/
```

Do not start a suite until the required workers are registered and healthy.

## 7. Cryptographic microbenchmark

Run:

```powershell
.\.venv\Scripts\python.exe -m dpqc.benchmark.crypto_microbench
```

This measures cryptographic key generation, signing, and verification independently of the distributed HTTP workflow.

Keep microbenchmark results separate from distributed throughput measurements.

## 8. Dashboard

Start the dashboard:

```powershell
.\scripts\start_dashboard.ps1
```

Open:

```text
http://localhost:8501
```

Configure the coordinator URL and authentication token in the sidebar.

The dashboard provides access to experiment information, worker status, performance information, and fault-tolerance results.

## 9. Export and reporting

Export the coordinator database:

```powershell
.\.venv\Scripts\python.exe -m dpqc.storage.export `
    --db results\dpqc.sqlite3 `
    --out results\exports
```

Generate a Markdown report:

```powershell
.\.venv\Scripts\python.exe -m dpqc.benchmark.report `
    --results results `
    --out results\REPORT.md
```

Historical localhost benchmark artifacts are stored under `results/suites/`,
with historical figures under `results/figures/`. These are separate from
the final physical evaluation evidence.

The final physical evaluation graphs and statistics are stored under:

```text
results/
    final_evidence/
        figures/
            final_algorithm_throughput.png
            final_fault_recovery_outcomes.png
            final_fault_throughput_comparison.png
            final_fault_worker_contribution.png
            final_graph_contact_sheet.png
            final_scheduling_policy_comparison.png
            final_graph_statistics.csv
```

See `RESULTS_AND_ANALYSIS.md` for detailed results and interpretation.

## 10. Understanding performance metrics

| Metric | Meaning |
|---|---|
| `duration_s` | Experiment execution duration |
| `throughput_tps` | Verified transactions per second in this testbed |
| `crypto_median_ms` | Median cryptographic verification time |
| `service_median_ms` | Median worker service time |
| `avg_rtt_ms` | Average request round-trip time |
| `network_overhead_ms_per_tx` | Estimated communication overhead per transaction |
| `speedup` | Baseline duration divided by distributed duration |
| `parallel_efficiency` | Speedup relative to the number of workers |
| `verdict_mismatches` | Difference between expected and actual verification verdicts |
| `failed_jobs` | Jobs that did not complete successfully |

Do not interpret cryptographic verification latency as total distributed service latency.

A speedup below 1 means the distributed configuration was slower than the measured baseline.

## 11. Historical localhost experiment reference

The historical Phase 2 localhost benchmark evaluation included:

- Six cryptographic algorithms.
- 1,000-transaction and 5,000-transaction workloads.
- Three repeats per configuration.
- Batch size 10.
- Worker counts 1, 2, and 3.
- Baseline and distributed measurements.

The two historical benchmark suites contain 72 runs each, giving
144 raw run records and 48 combined median records. The workloads
cover 432,000 transaction verdicts. These historical benchmark runs
recorded zero verdict mismatches and failed jobs.

Historical localhost fault-injection experiments separately evaluated
worker crash, dropped requests and network partition scenarios.

These results used separate processes on one machine. They are not
physical multi-machine measurements. The final physical evaluation
is documented separately in Section 12.

## 12. Completed physical multi-laptop evaluation

The final physical evaluation used two Windows 11 laptops:

- Laptop A hosted the coordinator and three worker processes.
- Laptop B hosted one additional worker process.
- Four worker processes participated across the two physical machines.

### Physical benchmark evaluation

- 36 main benchmark runs across six algorithms, baseline and distributed
  configurations, and three repeats.
- Workload size: 1,000 transactions per run.
- Scheduling suite: 90 records, including 54 explicit policy-comparison
  runs.
- All recorded runs completed without verdict mismatches or failed jobs.

### Physical fault-injection evaluation

Two physical fault scenarios were tested, each with 5,000 submitted jobs:

- Worker network partition.
- Worker crash.

Both experiments verified all 5,000 jobs, with zero verdict mismatches
and zero permanently failed jobs. Each experiment recorded 30 recovered
jobs.

The framework-reported recovery-time metric is not the full duration
of a worker outage.

For deployment instructions and additional experiments, see:

- `DEPLOYMENT_WINDOWS.md`
- `MULTI_LAPTOP_SETUP.md`

The results describe the tested two-laptop configuration. They do not
establish performance at larger cluster sizes or production Solana
transaction throughput.

## 13. Shutdown

Press `Ctrl+C` in the coordinator, worker, and dashboard terminals.

Alternatively, run:

```powershell
.\scripts\stop_services.ps1
```

This stops matching coordinator, worker, and Streamlit processes started on the current laptop.

## 14. Related documentation

| Document | Contents |
|---|---|
| `API_DOCUMENTATION.md` | REST API endpoints and schemas |
| `ARCHITECTURE.md` | Components and architecture |
| `SYSTEM_DESIGN.md` | Job lifecycle, scheduling, and recovery |
| `CRYPTOGRAPHIC_DESIGN.md` | Algorithms and cryptographic design |
| `EXPERIMENTAL_METHODOLOGY.md` | Benchmark configuration and methodology |
| `RESULTS_AND_ANALYSIS.md` | Completed performance results |
| `TESTING.md` | Test coverage and validation |
| `LIMITATIONS.md` | Known limitations |
| `MULTI_LAPTOP_SETUP.md` | Physical deployment and acceptance procedure |
| `TROUBLESHOOTING.md` | Common setup and runtime problems |
