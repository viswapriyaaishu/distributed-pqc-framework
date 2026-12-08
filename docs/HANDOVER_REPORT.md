# Phase 2 Implementation and Handover Report

**Project:** Post-Quantum Cryptography for Solana Transactions  
**Framework:** Distributed Post-Quantum Cryptographic Transaction Verification Framework  
**Team:** MVY  
**Course:** CS4999 Capstone  
**Institution:** Shiv Nadar University Chennai

## 1. Executive Summary

Phase 2 implements a distributed transaction signature-verification prototype supporting six signature algorithms.

The system follows a coordinator-worker architecture. The coordinator manages transaction workloads and distributes verification tasks to worker services. Workers perform cryptographic verification and return results for aggregation.

The completed implementation includes cryptographic provider integration, coordinator and worker services, benchmark execution, performance reporting, automated testing and selected fault-injection experiments.

The original experimental evaluation includes two six-algorithm localhost benchmark suites with 1,000- and 5,000-transaction workloads. A final evaluation on 9 December 2026 extended the experiments to two physical laptops and four workers. It included a six-algorithm benchmark, a scheduling-policy comparison and controlled worker-failure experiments.

The historical localhost results and final physical multi-laptop results are separate experimental configurations. Neither represents production Solana validator performance.

## 2. Implemented Functionality

### 2.1 Cryptographic Provider Integration

Six algorithms are integrated through the framework's common provider interface:

| Algorithm | Classification |
|---|---|
| Ed25519 | Classical |
| ML-DSA-44 | Post-quantum |
| ML-DSA-65 | Post-quantum |
| ML-DSA-87 | Post-quantum |
| Falcon-512 | Post-quantum |
| Falcon-1024 | Post-quantum |

Falcon uses `falcon-python`, a PQClean-based Falcon implementation. The integration is not represented as final FN-DSA or FIPS 206 compliance.

The cryptographic provider layer supports key generation, signing and signature verification through the integrated library interfaces.

### 2.2 Coordinator Service

The coordinator provides the central orchestration layer.

Implemented responsibilities include:

- Worker registration and status management.
- Worker health and heartbeat handling.
- Verification task scheduling.
- Batch dispatch.
- Result collection and aggregation.
- Retry and recovery handling.
- Experiment execution and metrics collection.

The current benchmark configuration uses the `least_outstanding` scheduling policy.

### 2.3 Worker Service

Worker services provide distributed verification execution.

Implemented responsibilities include:

- Registration with the coordinator.
- Health and heartbeat reporting.
- Receiving verification requests.
- Cryptographic signature verification.
- Returning verification results.
- Handling the tested retry and fault-injection scenarios.

### 2.4 Benchmarking and Reporting

The benchmark implementation supports:

- Local cryptographic baseline measurements.
- Coordinator-worker measurements.
- Multiple algorithms.
- Multiple worker configurations.
- Repeated experiments.
- Throughput and execution-duration measurement.
- Speedup and parallel-efficiency calculation.
- Network-overhead measurements.
- CSV result generation.
- Performance graph generation.

### 2.5 Persistence and Visualization

The project includes result persistence and export functionality and dashboard components for presenting experimental data.

The benchmark CSV files and generated figures are retained under `results/`.

## 3. Experimental Evaluation

### 3.1 Benchmark Configuration

| Parameter | Value |
|---|---|
| Algorithms | 6 |
| Workloads | 1,000 and 5,000 transactions |
| Invalid transaction percentage | 5% |
| Signer pool | 16 |
| Batch size | 10 |
| Repetitions | 3 |
| Worker configurations | Baseline, 1, 2 and 3 workers |
| Scheduling policy | `least_outstanding` |
| Random seed | 12345 |
| Deployment | Windows localhost multi-process |

### 3.2 Benchmark Completion

| Measurement | 1,000 workload | 5,000 workload |
|---|---:|---:|
| Algorithm/configuration combinations | 24 | 24 |
| Repetitions per combination | 3 | 3 |
| Raw measurements | 72 | 72 |
| Failed jobs | 0 | 0 |
| Verdict mismatches | 0 | 0 |

Combined results:

- 144 raw benchmark measurements.
- 432,000 transaction verdicts.
- Zero recorded failed jobs.
- Zero recorded verdict mismatches.
- 48 median summary records.

### 3.3 Performance Observations

Falcon-512 achieved the highest local baseline throughput in both workload sizes.

Distributed rankings varied by algorithm and worker count:

- For 1,000 transactions, Ed25519 led the distributed configurations.
- For 5,000 transactions, ML-DSA-87 led the one- and two-worker configurations, while Ed25519 led the three-worker configuration.

Adding workers did not consistently improve throughput over the local baseline.

HTTP communication, serialization, coordinator scheduling, queueing and result aggregation contribute to the distributed pipeline's overhead.

These findings characterize the historical localhost implementation. The final two-laptop evaluation is reported separately below and in `docs/RESULTS_AND_ANALYSIS.md`. Distributed throughput was lower than the local cryptographic baseline in the tested configurations; HTTP communication, serialization, coordination and aggregation overhead outweighed the benefit of distributing verification across the available workers.

Detailed values and graphs are documented in `docs/RESULTS_AND_ANALYSIS.md`.

## 4. Fault-Injection Evaluation

Three fault scenarios were tested:

1. Worker crash.
2. Dropped requests.
3. Network partition.

The scenarios used ML-DSA-44, three workers and 1,000 transactions per scenario.

| Measure | Result |
|---|---:|
| Total final verdicts | 3,000 |
| Verdict mismatches | 0 |
| Remaining failed jobs | 0 |
| Crash-scenario retries/recoveries | 30 |
| Drop-scenario retries/recoveries | 30 |
| Partition-scenario retries/recoveries | 20 |

The original localhost fault-injection tests demonstrate recovery for the tested crash, dropped-request and partition scenarios. Their results are separate from the final physical multi-laptop fault experiments described below.

### 4.1 Final two-laptop fault-injection evaluation

The final fault evaluation used Ed25519, 5,000 transaction descriptions, a 5% invalid workload, batch size 10 and four workers across two physical laptops.

| Scenario | Suite | Submitted / verified | Reassigned / retried / recovered | Reported recovery time |
|---|---|---:|---:|---:|
| Network partition | `suite-20261209-170622` | 5,000 / 5,000 | 30 / 30 / 30 | 0.075264 s |
| Worker crash | `suite-20261209-171510` | 5,000 / 5,000 | 30 / 30 / 30 | 2.070177 s |

Both experiments recorded 4,750 accepted verdicts, 250 rejected verdicts, zero verification mismatches and zero final failed jobs. One worker failure was detected in each scenario, with zero permanently failed jobs and zero ignored duplicate results.

The recovery-time values are framework-reported measurements. They should not be interpreted as complete measurements of the network outage duration or the entire recovery process. These tests do not establish formal exactly-once execution, Byzantine fault tolerance or production-grade availability.

Detailed evidence for the original fault tests remains in `results/fault_injection_summary.md`; final multi-laptop exports and figures are retained under `results/final_evidence/`.

## 5. Automated Testing

The latest verified automated test execution reported 162 passing tests.

| Category | Passed |
|---|---:|
| Unit | 104 |
| Integration | 16 |
| Security | 15 |
| Distributed | 12 |
| Fault tolerance | 15 |
| **Total** | **162** |

Python compilation validation using `compileall` also completed successfully for the project source and test directories.

These results provide evidence for the tested functionality. They do not constitute a formal correctness proof, complete security audit or cryptographic certification.

## 6. Project Artifacts

### 6.1 Benchmark Data

| Artifact | Description |
|---|---|
| `results/suites/phase2_six_algorithms_1000_fixed/suite_runs.csv` | Raw 1,000-transaction measurements |
| `results/suites/phase2_six_algorithms_1000_fixed/suite_medians.csv` | Median 1,000-transaction measurements |
| `results/suites/phase2_six_algorithms_5000_fixed/suite_runs.csv` | Raw 5,000-transaction measurements |
| `results/suites/phase2_six_algorithms_5000_fixed/suite_medians.csv` | Median 5,000-transaction measurements |
| `results/six_algorithm_combined_results.csv` | Combined median data |

### 6.2 Performance Figures

The nine historical localhost figures are stored in `results/figures/`:

- `throughput_1000.png`
- `duration_1000.png`
- `speedup_1000.png`
- `efficiency_1000.png`
- `throughput_5000.png`
- `duration_5000.png`
- `speedup_5000.png`
- `efficiency_5000.png`
- `throughput_workload_comparison.png`

The final two-laptop evaluation figures are stored in `results/final_evidence/figures/`:

- `final_algorithm_throughput.png`
- `final_scheduling_policy_comparison.png`
- `final_fault_worker_contribution.png`
- `final_fault_recovery_outcomes.png`
- `final_fault_throughput_comparison.png`

The corresponding graph statistics are stored in `results/final_evidence/figures/final_graph_statistics.csv`.

### 6.3 Main Documentation

- `README.md`
- `docs/ARCHITECTURE.md`
- `docs/SYSTEM_DESIGN.md`
- `docs/API_DOCUMENTATION.md`
- `docs/CRYPTOGRAPHIC_DESIGN.md`
- `docs/EXPERIMENTAL_METHODOLOGY.md`
- `docs/RESULTS_AND_ANALYSIS.md`
- `docs/TESTING.md`
- `docs/LIMITATIONS.md`
- `docs/PHASE2_ROADMAP.md`
- `docs/TROUBLESHOOTING.md`
- `docs/USER_GUIDE.md`

## 7. Deployment and Reproducibility

The historical localhost benchmark environment used Windows PowerShell and a Python virtual environment. The original reproduction commands below reproduce those localhost suites; they do not reproduce the final two-laptop runs by themselves.

The final physical deployment placed the coordinator and three workers on Laptop A and one additional worker on Laptop B. Both laptops communicated over the same local network. Worker authentication was provided through configured environment variables; machine-specific addresses and credentials are intentionally excluded.

The main historical benchmark runner is:

` scripts/run_experiment.ps1 `

The two completed suites used the following commands from the repository root.

### 1,000 Transactions

```powershell
.\scripts\run_experiment.ps1 `
    -N 1000 `
    -Repeats 3 `
    -BatchSize 10 `
    -WorkerCounts @(1,2,3) `
    -SuiteId "phase2_six_algorithms_1000_fixed"
```

### 5,000 Transactions

```powershell
.\scripts\run_experiment.ps1 `
    -N 5000 `
    -Repeats 3 `
    -BatchSize 10 `
    -WorkerCounts @(1,2,3) `
    -SuiteId "phase2_six_algorithms_5000_fixed"
```

The coordinator and worker services must be running before executing distributed suites.

Use a new suite identifier for new experiments to avoid conflicts with existing result directories.

## 8. Scope and Limitations

The following items remain incomplete or unverified:

| Item | Current status |
|---|---|
| Six-algorithm integration | Completed |
| Coordinator-worker prototype | Implemented |
| Automated tests | Latest verified: 162 passed |
| 1,000-transaction benchmark | Completed |
| 5,000-transaction benchmark | Completed |
| Performance graph generation | Completed |
| Selected fault-injection scenarios | Completed |
| Physical two-laptop, four-worker benchmark | Completed; final six-algorithm suite recorded |
| Scheduling-policy comparison on two laptops | Completed; 54 explicit policy-comparison runs |
| Two-laptop worker-crash and network-partition tests | Completed; two 5,000-transaction experiments |
| Native Solana transaction integration | Pending |
| Agave/Firedancer validator prototype | Pending |
| Mutual TLS deployment | Pending |
| Hybrid signature evaluation | Pending |
| SLH-DSA integration | Pending |
| Heterogeneous worker evaluation | Pending |
| Confidence intervals and effect sizes | Further evaluation required |
| Formal exactly-once guarantee | Not established |
| Byzantine fault tolerance | Not implemented or established |

### Important Interpretation

The original Phase 2 benchmark suites used localhost multi-process deployment. The final evaluation additionally used two physical laptops and four workers over a local network. This demonstrates operation across independent physical machines under the tested configuration, but does not establish scalability across larger clusters or geographically distributed networks.

The project uses Solana-style canonical transaction descriptions rather than native serialized Solana transactions. It is not integrated into a production Solana validator.

## 9. Recommended Future Work

1. Expand the physical deployment beyond two laptops and evaluate larger worker clusters.
2. Record and compare hardware specifications and network conditions across more machines.
3. Repeat benchmark suites across additional physical deployment configurations and controlled network conditions.
4. Evaluate heterogeneous worker capacities.
5. Integrate a validator-side verification prototype using Agave or Firedancer.
6. Evaluate native Solana transaction serialization and packet-size constraints.
7. Measure hybrid Ed25519 and ML-DSA signature overhead.
8. Add mutual TLS and stronger credential management.
9. Expand statistical evaluation with confidence intervals and effect sizes.
10. Investigate stronger coordinator availability and Byzantine fault tolerance.
11. Evaluate additional post-quantum algorithms such as SLH-DSA.

## 10. Handover Notes

The repository contains the current Phase 2 source, historical localhost benchmark outputs, final two-laptop evidence, performance figures, test suite and project documentation.

The final physical evaluation includes:
- Six-algorithm benchmark suite: `suite-20261209-164015` (36 runs).
- Scheduling-policy suite: `suite-20261209-165245` (90 experiment records, including 54 explicit policy-comparison runs).
- Network-partition suite: `suite-20261209-170622`.
- Worker-crash suite: `suite-20261209-171510`.

Recommended reading order for a new team member:

1. `README.md`
2. `docs/ARCHITECTURE.md`
3. `docs/CRYPTOGRAPHIC_DESIGN.md`
4. `docs/EXPERIMENTAL_METHODOLOGY.md`
5. `docs/RESULTS_AND_ANALYSIS.md`
6. `docs/TESTING.md`
7. `docs/LIMITATIONS.md`
8. `docs/PHASE2_ROADMAP.md`

The next major research milestones are larger-scale physical deployment, native transaction-format evaluation and validator-side integration.

## 11. Final Handover Statement

Phase 2 delivers a six-algorithm distributed post-quantum transaction-verification prototype with coordinator-worker execution, automated testing, benchmark reporting and selected fault-recovery experiments.

The historical localhost benchmark suites cover 144 raw measurements and 432,000 transaction verdicts, with no recorded failed jobs or verdict mismatches. The final physical evaluation adds a two-laptop, four-worker six-algorithm benchmark (36 runs), a scheduling-policy suite (90 experiment records, including 54 explicit policy-comparison runs) and two 5,000-transaction fault-injection experiments.

The framework is an experimental research implementation. Its current results do not establish production Solana validator performance, large-scale cluster scalability, formal exactly-once execution, Byzantine fault tolerance or complete security assurance.
