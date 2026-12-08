# Experimental Methodology

## 1. Objective

This document describes the methodology used to evaluate the Distributed Post-Quantum Cryptographic Transaction Verification Framework in Phase 2.

The experiments compare six signature algorithms under local cryptographic baseline and coordinator-worker configurations. They measure throughput, execution duration, latency-related metrics, distributed overhead and verification correctness.

The original Phase 2 benchmark workloads contain 1,000 and 5,000 transaction descriptions and were performed using a Windows localhost multi-process deployment. The final evaluation subsequently extended the experiments to two physical laptops on the same local network. Those additional experiments are documented separately in Sections 14?16.

## 2. Experimental Environment

### 2.1 Deployment architecture

The framework uses a coordinator-worker architecture.

The coordinator exposes the HTTP API, manages worker registration and health, schedules verification jobs, dispatches batches and aggregates worker results.

Three worker services can be started independently. The experiments use configurations with one, two or three active workers.

For the original Phase 2 benchmark suites described in Sections 1?13, the coordinator and workers ran as separate local processes on the same Windows machine.

This localhost setup evaluates the application-level coordinator-worker workflow but does not measure communication between physical machines. The subsequent two-laptop deployment used a coordinator and three workers on the first laptop, together with an additional worker on a second laptop. Its environment and procedures are documented in Section 14.

### 2.2 Service endpoints

| Component | Local endpoint |
|---|---|
| Coordinator | `http://127.0.0.1:8000` |
| Worker 1 | `http://127.0.0.1:9001` |
| Worker 2 | `http://127.0.0.1:9002` |
| Worker 3 | `http://127.0.0.1:9003` |

The coordinator and worker processes must be running and reachable before executing the distributed benchmark suite.

Authentication credentials are supplied through the project's configured environment rather than being embedded in this document.

## 3. Algorithms Evaluated

Six algorithms are included:

| Algorithm | Category |
|---|---|
| Ed25519 | Classical elliptic-curve signature |
| ML-DSA-44 | Post-quantum lattice-based signature |
| ML-DSA-65 | Post-quantum lattice-based signature |
| ML-DSA-87 | Post-quantum lattice-based signature |
| Falcon-512 | Post-quantum lattice-based signature |
| Falcon-1024 | Post-quantum lattice-based signature |

Falcon is provided through `falcon-python`, a PQClean-based implementation. Its inclusion does not imply final FN-DSA or FIPS 206 compliance.

The algorithms are accessed through the framework's common cryptographic provider interface.

## 4. Workload Design

### 4.1 Workload sizes

Two workload sizes were evaluated:

- 1,000 transactions.
- 5,000 transactions.

### 4.2 Workload parameters

| Parameter | Value |
|---|---:|
| Invalid transaction percentage | 5% |
| Signer pool size | 16 |
| Batch size | 10 |
| Random seed | 12345 |
| Request timeout | 30 seconds |
| Repetitions | 3 |
| Scheduling policy | `least_outstanding` |
| Fault injection during benchmark suites | Disabled |

The same random seed and workload-generation parameters were used for both benchmark suites to support repeatable workload generation.

The benchmark includes valid and invalid transaction descriptions. The framework is expected to produce the appropriate verification verdict for each input.

These are Solana-style transaction descriptions, not native serialized Solana transactions.

## 5. Benchmark Configurations

Each algorithm is evaluated under four configurations.

| Configuration | Description |
|---|---|
| Baseline | Local verification without coordinator-worker distribution |
| 1 worker | Coordinator dispatches work to one worker |
| 2 workers | Coordinator dispatches work across two workers |
| 3 workers | Coordinator dispatches work across three workers |

The baseline is included in the generated suite measurements. The worker-count argument specifies the distributed configurations.

For six algorithms and four configurations:

\[
6 \times 4 = 24
\]

There are 24 algorithm/configuration combinations per workload.

Each combination is repeated three times:

\[
24 \times 3 = 72
\]

Therefore, each workload produces 72 raw measurements.

Across both workloads:

- 144 raw measurements.
- 48 median summary records.

## 6. Scheduling Policy

The benchmark uses the `least_outstanding` scheduling policy.

The coordinator uses the outstanding-work state of registered workers when selecting a worker for dispatch.

The benchmark suite configuration records the default policy as `least_outstanding`. No additional policy list was supplied for the two reported benchmark suites.

The reported measurements therefore should not be interpreted as a comparison of multiple scheduling policies.

## 7. Execution Procedure

### 7.1 Prerequisites

Before starting the benchmark:

1. Navigate to the project root.
2. Activate the project's Python virtual environment.
3. Ensure the required dependencies are installed.
4. Configure the coordinator URL and authentication settings using the project's environment configuration.
5. Start the coordinator.
6. Start the required worker services.
7. Confirm that the coordinator can communicate with the registered workers.
8. Ensure the services remain running throughout the benchmark.

The benchmark script uses the project's shared PowerShell setup helper and Python virtual environment.

### 7.2 Reproducing the 1,000-transaction suite

Run:

```powershell
.\scripts\run_experiment.ps1 `
    -N 1000 `
    -Repeats 3 `
    -BatchSize 10 `
    -WorkerCounts @(1,2,3) `
    -SuiteId "phase2_six_algorithms_1000_fixed"
```

### 7.3 Reproducing the 5,000-transaction suite

Run:

```powershell
.\scripts\run_experiment.ps1 `
    -N 5000 `
    -Repeats 3 `
    -BatchSize 10 `
    -WorkerCounts @(1,2,3) `
    -SuiteId "phase2_six_algorithms_5000_fixed"
```

The script's default algorithm list contains all six supported algorithms. Its default invalid percentage is 5%, and its default repetition count is three.

The suite configuration files record the effective settings used for the completed experiments.

### 7.4 Output locations

The experiment suite writes its results under `results/suites/`.

The completed suites are:

- `results/suites/phase2_six_algorithms_1000_fixed/`
- `results/suites/phase2_six_algorithms_5000_fixed/`

Each suite contains:

- `suite_args.json`: recorded experiment configuration.
- `suite_runs.csv`: individual raw measurements.
- `suite_medians.csv`: median summary measurements.

The combined summary file is:

`results/six_algorithm_combined_results.csv`

It combines the median records from both workloads.

## 8. Measurements and Metrics

The experiment records the following metrics where applicable.

| Metric | Description |
|---|---|
| `duration_s` | Total execution duration in seconds |
| `throughput_tps` | Completed transaction verdicts per second |
| `speedup` | Performance relative to the local baseline |
| `parallel_efficiency` | Speedup relative to the number of workers |
| `crypto_median_ms` | Median cryptographic operation time |
| `crypto_p95_ms` | 95th-percentile cryptographic operation time |
| `crypto_p99_ms` | 99th-percentile cryptographic operation time |
| `service_median_ms` | Median service-level processing time |
| `service_p95_ms` | 95th-percentile service-level processing time |
| `avg_rtt_ms` | Average recorded request round-trip time |
| `network_overhead_ms_per_tx` | Recorded network-overhead estimate per transaction |
| `total_bytes` | Recorded communication payload size |
| `verified` | Number of completed verification verdicts |
| `failed_jobs` | Number of jobs that remained failed |
| `verdict_mismatches` | Number of incorrect final verdicts |

The median summary file also records the standard deviation of duration across repetitions.

Baseline configurations do not have distributed speedup, parallel-efficiency or network-overhead values because no distributed workers are involved.

### 8.1 Throughput

Throughput is measured in transactions per second:

\[
Throughput = \frac{N}{T}
\]

where:

- \(N\) is the number of transactions.
- \(T\) is the measured execution duration in seconds.

### 8.2 Speedup

Distributed speedup compares the baseline duration with the distributed execution duration:

\[
Speedup = \frac{T_{baseline}}{T_{distributed}}
\]

A value greater than one indicates that the measured distributed execution completed faster than its baseline reference.

A value below one indicates that the distributed configuration took longer.

### 8.3 Parallel efficiency

Parallel efficiency relates speedup to the number of workers:

\[
Efficiency = \frac{Speedup}{W}
\]

where \(W\) is the number of workers.

This metric is interpreted alongside throughput and duration. It does not independently establish scalability across physical machines.

## 9. Result Aggregation

Each algorithm/configuration combination is executed three times.

The summary CSV reports the median duration and throughput across the repetitions, together with the recorded standard deviation and other available metrics.

Median values are used for the main comparison to reduce the influence of individual unusually fast or slow runs.

The raw CSV files are retained so individual repetitions can be inspected independently.

The benchmark results should be interpreted in the context of the local machine, software environment, workload parameters and process deployment.

## 10. Correctness Validation

Performance measurements are considered valid only when the recorded correctness fields are consistent with the expected workload.

The following conditions were checked for every raw benchmark run:

1. The number of completed verification verdicts equals the configured transaction count.
2. `failed_jobs` equals zero.
3. `verdict_mismatches` equals zero.

For the completed benchmark suites:

| Validation | 1,000-transaction suite | 5,000-transaction suite |
|---|---:|---:|
| Raw runs | 72 | 72 |
| Completed verdicts per run | 1,000 | 5,000 |
| Runs with failed jobs | 0 | 0 |
| Runs with verdict mismatches | 0 | 0 |

The total number of transaction verdicts across both suites is:

\[
(72 \times 1000) + (72 \times 5000) = 432000
\]

No failed jobs or verdict mismatches were recorded in these benchmark runs.

The separate automated test suite also reported 162 passing tests in the latest verified execution. Python compilation checks completed successfully.

## 11. Fault-Injection Experiments

Fault injection was evaluated separately from the normal performance benchmark suites.

The fault-injection evaluation covered:

- Worker crash.
- Dropped requests.
- Network partition.

Each scenario used 1,000 transactions, ML-DSA-44 and three workers.

The experiments recorded 3,000 final verdicts across the three scenarios, with zero verdict mismatches and zero remaining failed jobs.

The detailed results are documented in:

`results/fault_injection_summary.md`

Fault-injection results are not included in the normal benchmark throughput tables because they use a different experimental objective and execution configuration.

## 12. Reproducibility and Limitations

The suite configuration files record the principal benchmark parameters, including workload size, algorithm list, random seed, invalid percentage, signer count, batch size, worker counts, repetition count, scheduling policy and timeout.

The raw measurements and median summaries are retained to support inspection and reproducibility.

The following limitations apply:

1. **Historical localhost configuration:** The original benchmark suites in Sections 1?13 ran the coordinator and workers as separate processes on one physical machine. The later two-laptop evaluation is reported separately in Sections 14?16.
2. **Limited physical deployment scale:** The final distributed evaluation used two laptops and four workers on the same local network. It does not establish performance across geographically distributed machines, cloud regions or large clusters.
3. **Synthetic transaction descriptions:** The benchmark uses canonical JSON transaction descriptions rather than native Solana transaction serialization.
4. **No validator integration:** The framework is not integrated into an Agave or Firedancer validator. Its measurements must not be interpreted as production Solana transaction throughput.
5. **Limited repetitions:** Three repetitions provide initial comparative measurements, not a comprehensive statistical evaluation. The reported sample variation does not replace confidence intervals or formal significance testing.
6. **Hardware and network dependence:** Results depend on CPU, memory, operating system, Python runtime, service configuration and local network conditions. The two laptops also have different hardware capabilities.
7. **Transport and coordination overhead:** HTTP communication, JSON processing, encoding, scheduling, retries and result aggregation contribute to distributed execution time.
8. **Bounded fault-injection scope:** The experiments cover controlled worker-crash and network-partition scenarios. They do not establish resilience against arbitrary failures, malicious workers or Byzantine behavior.
9. **No formal exactly-once or Byzantine fault-tolerance proof:** Correct final verdicts and recovered jobs in the tested runs do not establish exactly-once execution or Byzantine fault tolerance under all possible failure conditions.

Future evaluation should extend the physical deployment to more machines and heterogeneous network environments, increase repetitions, report confidence intervals and effect sizes, and evaluate larger workloads under controlled network conditions.

## 13. Summary

The original Phase 2 localhost methodology evaluates six signature algorithms using two workload sizes, four execution configurations and three repetitions per configuration. Those completed suites contain 144 raw measurements and 48 median summary records.

The final evaluation extended this work with a two-laptop, four-worker deployment. It included a six-algorithm multi-laptop benchmark, an explicit scheduling-policy comparison and controlled worker-failure experiments. The additional procedures are described in Sections 14?16.

The localhost and physical multi-laptop results represent different experimental configurations and should be interpreted separately. Neither configuration represents production Solana validator performance.


## 14. Final Multi-Laptop Experimental Environment

The final evaluation, conducted on 9 December 2026, extended the original localhost experiments to a physical two-laptop deployment.

### 14.1 Deployment arrangement

The deployment consisted of:

- **Laptop A:** Hosted the coordinator and three worker services.
- **Laptop B:** Hosted one additional worker service.
- **Total workers:** Four active workers across two physical laptops.
- **Network:** Both laptops communicated over the same local network.
- **Scheduling:** The coordinator dispatched verification batches to registered workers.

The coordinator and worker services communicated through the framework's HTTP API. Worker authentication was supplied through the configured environment. Credentials and machine-specific network addresses are intentionally excluded from this document.

### 14.2 Six-algorithm multi-laptop benchmark

The main physical deployment benchmark used the following configuration:

| Parameter | Configuration |
|---|---|
| Suite | `suite-20261209-164015` |
| Algorithms | Ed25519, ML-DSA-44, ML-DSA-65, ML-DSA-87, Falcon-512, Falcon-1024 |
| Transactions per experiment | 1,000 |
| Invalid transaction percentage | 5% |
| Batch size | 10 |
| Active workers | 4 |
| Repetitions | 3 |
| Execution modes | Local cryptographic baseline and distributed coordinator-worker execution |

The experiment design therefore contained 36 runs: six algorithms, two execution modes and three repetitions. The run records were checked for completion, verification mismatches and failed jobs.

### 14.3 Scheduling-policy evaluation workload

A separate suite, `suite-20261209-165245`, evaluated scheduling behavior in the same two-laptop, four-worker deployment.

This suite contained 90 experiment records. The explicit policy comparison consisted of 54 runs: six algorithms, three scheduling policies and three repetitions per policy.

The policies compared were:

- `least_outstanding`
- `random`
- `round_robin`

The suite also contained baseline and default distributed configuration runs. Default distributed runs were not treated as additional explicit policy-comparison runs.

## 15. Scheduling-Policy Experimental Procedure

The scheduling-policy experiment used the same six signature algorithms and three repetitions for each explicit policy.

For each algorithm and policy combination, the coordinator dispatched verification batches across the four registered workers. The resulting measurements were grouped by algorithm and policy for comparison.

The evaluation considered the observed throughput and variation across repetitions. It did not assume that one scheduling policy would be optimal for every algorithm.

The experiment was designed to compare the three implemented scheduling policies under the tested two-laptop workload. Its findings should not be generalized to other cluster sizes, network conditions or hardware configurations without further evaluation.

## 16. Multi-Laptop Fault-Injection Experiments

The final fault-injection evaluation tested controlled worker failures in the physical two-laptop deployment.

### 16.1 Common workload configuration

| Parameter | Configuration |
|---|---|
| Algorithms | Ed25519 |
| Transactions per experiment | 5,000 |
| Invalid transaction percentage | 5% |
| Batch size | 10 |
| Active workers | 4 |
| Deployment | Two physical laptops |
| Fault scenarios | Worker crash and network partition |

### 16.2 Network-partition experiment

The partition experiment used suite `suite-20261209-170622`.

The coordinator and workers executed the verification workload while a controlled network-partition scenario affected a worker. The experiment recorded worker failure detection, batch reassignment, retries, recovered jobs and final verification correctness.

### 16.3 Worker-crash experiment

The crash experiment used suite `suite-20261209-171510`.

A worker was deliberately stopped during execution. The coordinator's recovery behavior was evaluated using the recorded batch failures, reassignment attempts, retries and recovered jobs.

### 16.4 Recovery measurements

For both scenarios, the evaluation inspected:

- Submitted and verified transaction counts.
- Accepted and rejected verdict counts.
- Verification mismatches and errors.
- Failed batches and worker-failure detection.
- Reassigned, retried and recovered jobs.
- Worker-level contribution records.
- The recovery-time metric reported by the framework.

The framework-reported recovery-time value is treated as an implementation measurement, not as a complete measurement of the duration of the network outage or the entire recovery process.

These controlled experiments evaluate the tested crash and partition scenarios only. They do not establish resilience against malicious workers, Byzantine behavior or every possible failure mode.
