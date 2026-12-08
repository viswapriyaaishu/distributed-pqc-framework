# Distributed Post-Quantum Cryptographic Transaction Verification Framework

**Capstone Phase 2 — Post-Quantum Cryptography for Solana Transactions**  
Team MVY | CS4999 | Shiv Nadar University Chennai

## Overview

A distributed transaction signature-verification research prototype supporting six classical and post-quantum signature algorithms.

The framework uses a coordinator-worker architecture. The coordinator manages transaction workloads and distributes signature-verification tasks to worker services over HTTP. It collects verification results and records performance and correctness metrics.

The project evaluates cryptographic verification performance, distributed execution overhead, throughput, latency and recovery under selected worker-failure scenarios.

> **Scope:** This is a research prototype, not a modified Solana validator. It uses Solana-style transaction descriptions rather than native serialized Solana transactions. Evaluation includes historical localhost experiments and a final two-laptop deployment with four workers. The measurements are not production Solana TPS.

## Supported Algorithms

| Algorithm | Type |
|---|---|
| Ed25519 | Classical |
| ML-DSA-44 | Post-quantum |
| ML-DSA-65 | Post-quantum |
| ML-DSA-87 | Post-quantum |
| Falcon-512 | Post-quantum |
| Falcon-1024 | Post-quantum |

Falcon is integrated through `falcon-python`, a PQClean-based implementation. This project does not claim final FN-DSA or FIPS 206 compliance.

## Architecture

```text
                Transaction Workload
                        |
                        v
                Coordinator Service
              /       |       |       \
             v        v       v        v
         Worker 1  Worker 2 Worker 3 Worker 4
             \        |       |       /
              \       |       |      /
               v      v       v     v
                Verification Results
                        |
                        v
               Result Aggregation
                        |
                        v
                Metrics and Reports
```

The coordinator handles workload orchestration and task distribution. Workers perform signature verification and return their results.

## Main Components

| Directory | Responsibility |
|---|---|
| `dpqc/crypto/` | Cryptographic provider interface and algorithm adapters |
| `dpqc/coordinator/` | Coordinator service, worker management and task scheduling |
| `dpqc/worker/` | Worker service and signature verification |
| `dpqc/client/` | Client-side workload and request functionality |
| `dpqc/benchmark/` | Benchmark execution and performance measurement |
| `dpqc/storage/` | Experiment result persistence and export |
| `dpqc/dashboard/` | Performance visualization components |
| `scripts/` | Windows PowerShell setup and experiment scripts |
| `tests/` | Automated test suite |
| `docs/` | Architecture, methodology, API, testing and project documentation |
| `results/` | Benchmark outputs, reports and generated figures |
| `phase1/original_source/` | Original Phase 1 source material |

## Experimental Results

Two six-algorithm benchmark suites were completed.

| Parameter | 1,000 transactions | 5,000 transactions |
|---|---:|---:|
| Algorithms | 6 | 6 |
| Configurations | Baseline + 1, 2, 3 workers | Baseline + 1, 2, 3 workers |
| Repetitions | 3 | 3 |
| Raw measurements | 72 | 72 |
| Verdict mismatches | 0 | 0 |
| Failed jobs | 0 | 0 |

Across both suites:

- 144 raw benchmark measurements.
- 432,000 transaction verdicts.
- No recorded failed jobs or verdict mismatches.

Falcon-512 recorded the highest local baseline throughput in both workloads. Distributed throughput varied by algorithm and worker count; adding workers did not consistently improve throughput because of communication and coordination overhead.

Historical localhost fault-injection experiments tested worker crashes, dropped requests and network partitions using ML-DSA-44. The final two-laptop evaluation additionally tested a worker network partition and a worker crash. Each physical fault experiment submitted 5,000 jobs: 5,000 were verified, 30 jobs were recovered through reassignment and retry, and there were zero verdict mismatches or permanently failed jobs.

Final physical multi-laptop evaluation:

- Main benchmark: 36 runs across six algorithms, baseline and distributed configurations, and three repetitions.
- Scheduling evaluation: 90 records, including 54 explicit scheduling-policy comparison runs.
- Deployment: four workers across two Windows laptops.
- Fault evaluation: two 5,000-job experiments covering a worker network partition and a worker crash.
- Both physical fault experiments completed with zero verdict mismatches and zero permanently failed jobs.

The historical localhost measurements above are separate from these final physical experiments. Their results must not be combined as if they were one deployment.

Detailed results:

- `docs/RESULTS_AND_ANALYSIS.md`
- `docs/EXPERIMENTAL_METHODOLOGY.md`
- `docs/TESTING.md`
- `results/fault_injection_summary.md`

## Performance Figures

Final evidence graphs and statistics are stored in `results/final_evidence/figures/`.

They include:

- Six-algorithm baseline versus distributed throughput.
- Scheduling-policy throughput comparison.
- Worker contribution during physical fault experiments.
- Fault-recovery outcomes.
- Throughput under baseline, normal distributed and fault-injected conditions.
- A contact sheet and `final_graph_statistics.csv`.

## Testing

The latest verified automated test execution reported **162 passed, 1 skipped and 0 failed**. The skipped physical test requires `DPQC_PHYSICAL_COORDINATOR` to be configured; the separately recorded two-laptop experiments were independently validated.

| Category | Passed |
|---|---:|
| Unit | 104 |
| Integration | 16 |
| Security | 15 |
| Distributed | 12 |
| Fault tolerance | 15 |
| **Total** | **162** |

Python compilation validation also completed successfully.

Run the test suite from the repository root:

```powershell
.\.venv\Scripts\Activate.ps1
python -m pytest
```

## Running Experiments

Use Windows PowerShell from the repository root.

Activate the virtual environment:

```powershell
.\.venv\Scripts\Activate.ps1
```

Start the coordinator and worker services using the project scripts and configuration described in `docs/DEPLOYMENT_WINDOWS.md`.

### Historical localhost benchmark reproduction

The following commands reproduce the historical single-machine localhost benchmark suites. They do not reproduce the final physical two-laptop benchmark, scheduling evaluation, or fault-injection runs. The final physical results are recorded separately under `results/final_evidence/` and documented in `docs/RESULTS_AND_ANALYSIS.md`.

With the coordinator and required localhost workers running, execute the 1,000-transaction suite:

```powershell
.\scripts\run_experiment.ps1 `
    -N 1000 `
    -Repeats 3 `
    -BatchSize 10 `
    -WorkerCounts @(1,2,3) `
    -SuiteId "phase2_six_algorithms_1000_fixed"
```

Execute the 5,000-transaction suite:

```powershell
.\scripts\run_experiment.ps1 `
    -N 5000 `
    -Repeats 3 `
    -BatchSize 10 `
    -WorkerCounts @(1,2,3) `
    -SuiteId "phase2_six_algorithms_5000_fixed"
```

Use a new suite identifier for a fresh run to avoid conflicting with existing experiment output.

## Requirements

- Windows 11 for the documented PowerShell workflow.
- Python virtual environment.
- Dependencies specified in `requirements.txt`.
- Coordinator and worker services running for distributed experiments.

Refer to `docs/DEPLOYMENT_WINDOWS.md`, `docs/USER_GUIDE.md` and `docs/TROUBLESHOOTING.md` for additional instructions.

## Current Limitations

- The physical evaluation covers two Windows laptops and four workers; larger clusters, geographically distributed deployments and broader hardware diversity remain untested.
- No production Agave or Firedancer validator integration exists.
- Native Solana transaction serialization is not implemented.
- The tested fault scenarios do not establish formal exactly-once execution or Byzantine fault tolerance.
- Mutual TLS and production-grade credential management remain future work.
- Three repetitions per benchmark configuration are insufficient for comprehensive statistical conclusions.

See `docs/LIMITATIONS.md` and `docs/PHASE2_ROADMAP.md`.

## Project Documentation

Start with these documents:

| Document | Purpose |
|---|---|
| `docs/ARCHITECTURE.md` | System architecture |
| `docs/SYSTEM_DESIGN.md` | Component and workflow design |
| `docs/CRYPTOGRAPHIC_DESIGN.md` | Cryptographic algorithms and provider design |
| `docs/API_DOCUMENTATION.md` | Service API reference |
| `docs/EXPERIMENTAL_METHODOLOGY.md` | Experimental procedure |
| `docs/RESULTS_AND_ANALYSIS.md` | Benchmark results and analysis |
| `docs/TESTING.md` | Automated testing and validation |
| `docs/LIMITATIONS.md` | Research and implementation limitations |
| `docs/PHASE2_ROADMAP.md` | Completed and pending work |
| `docs/HANDOVER_REPORT.md` | Implementation handover |

## Research Scope

The project investigates how classical and post-quantum signature verification can be incorporated into a distributed transaction-verification prototype.

It includes both historical localhost experiments and a completed two-laptop, four-worker evaluation. Future research includes larger and geographically distributed deployments, hybrid signatures, native Solana transaction integration and validator-side research.
