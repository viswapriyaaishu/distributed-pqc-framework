# Results and Performance Analysis

## 1. Overview

This report presents the Phase 2 experimental evaluation of the Distributed Post-Quantum Cryptographic Transaction Verification Framework.

The evaluation covers six signature algorithms, local cryptographic baselines, coordinator-worker verification configurations, workload sizes of 1,000 and 5,000 transactions, and fault-injection scenarios.

The report distinguishes between historical Phase 1 experiments and the current Phase 2 Windows localhost experiments. Results from different environments are not combined as if they were obtained under identical hardware and deployment conditions.

## 2. Experimental Configuration

### 2.1 Supported algorithms

The benchmark evaluates:

1. Ed25519
2. ML-DSA-44
3. ML-DSA-65
4. ML-DSA-87
5. Falcon-512
6. Falcon-1024

Falcon uses the PQClean-based `falcon-python` implementation. This is not a claim of final FN-DSA or FIPS 206 compliance.

### 2.2 Workload and configuration

| Parameter | Configuration |
|---|---|
| Workload sizes | 1,000 and 5,000 transactions |
| Algorithms | 6 |
| Invalid transaction percentage | 5% |
| Batch size | 10 |
| Signer pool | 16 |
| Worker configurations | Local baseline, 1, 2 and 3 workers |
| Repetitions | 3 per algorithm and configuration |
| Scheduling policy | Least outstanding work |
| Deployment | Windows localhost multi-process |

For each workload, six algorithms were evaluated under four configurations: baseline, one worker, two workers and three workers.

This produces:

- 24 algorithm/configuration combinations per workload.
- 3 repetitions per combination.
- 72 raw measurements per workload.
- 144 raw measurements across both workloads.
- 48 median summary records across both workloads.

The configurations in this subsection describe the historical Windows localhost benchmark: coordinator and worker services ran as separate local processes on the same machine. They do not represent communication between independent physical computers. A separate physical two-laptop evaluation was subsequently conducted on 9 December 2026; its configuration and results are reported in Section 11. The localhost and multi-laptop measurements are kept separate because they use different deployment environments.

### 2.3 Result files

The raw and summarized measurements are stored in:

- `results/suites/phase2_six_algorithms_1000_fixed/suite_runs.csv`
- `results/suites/phase2_six_algorithms_1000_fixed/suite_medians.csv`
- `results/suites/phase2_six_algorithms_5000_fixed/suite_runs.csv`
- `results/suites/phase2_six_algorithms_5000_fixed/suite_medians.csv`
- `results/six_algorithm_combined_results.csv`

The median CSV files contain the median duration, throughput, speedup, parallel efficiency and network-overhead measurements where applicable.

Baseline configurations have no distributed speedup or parallel-efficiency value because they do not use distributed workers.

## 3. Throughput Results

Throughput is reported in transactions per second (TPS). The following tables show median throughput across the three repetitions for each configuration.

### 3.1 1,000-transaction workload

| Algorithm | Baseline (0 workers) | 1 worker | 2 workers | 3 workers |
|---|---:|---:|---:|---:|
| Ed25519 | 5,938.105 | 1,913.024 | 1,974.900 | 1,922.528 |
| ML-DSA-44 | 2,821.878 | 739.222 | 767.190 | 687.680 |
| ML-DSA-65 | 1,392.057 | 615.844 | 681.701 | 670.436 |
| ML-DSA-87 | 2,078.960 | 968.605 | 1,644.853 | 1,474.393 |
| Falcon-512 | 12,284.001 | 1,834.386 | 1,739.617 | 1,892.607 |
| Falcon-1024 | 6,323.427 | 1,691.318 | 1,778.138 | 1,765.588 |

### 3.2 5,000-transaction workload

| Algorithm | Baseline (0 workers) | 1 worker | 2 workers | 3 workers |
|---|---:|---:|---:|---:|
| Ed25519 | 3,127.123 | 651.251 | 650.495 | 669.032 |
| ML-DSA-44 | 2,332.598 | 624.623 | 637.785 | 621.908 |
| ML-DSA-65 | 1,447.915 | 626.062 | 623.414 | 618.531 |
| ML-DSA-87 | 1,394.208 | 1,158.458 | 1,126.667 | 606.223 |
| Falcon-512 | 5,922.584 | 622.027 | 638.891 | 623.039 |
| Falcon-1024 | 2,895.476 | 620.135 | 654.105 | 651.858 |

## 4. Performance Analysis

### 4.1 Local baseline performance

Falcon-512 recorded the highest local baseline throughput in both workloads.

For the 1,000-transaction workload, its median baseline throughput was approximately 12,284 TPS.

For the 5,000-transaction workload, its median baseline throughput was approximately 5,923 TPS.

These are measurements from the local benchmark environment and should not be interpreted as universal algorithm performance rankings.

### 4.2 Distributed configurations

The highest-throughput distributed configurations differed by workload:

**1,000 transactions:**
- Ed25519 recorded the highest median throughput with one worker.
- Ed25519 also led the two-worker configuration.
- Ed25519 led the three-worker configuration.

**5,000 transactions:**
- ML-DSA-87 recorded the highest median throughput with one worker.
- ML-DSA-87 also led the two-worker configuration.
- Ed25519 recorded the highest median throughput with three workers.

The relative performance ranking therefore depends on the algorithm, workload size and worker configuration.

### 4.3 Effect of adding workers

Adding workers did not consistently improve throughput over the local baseline.

The distributed pipeline introduces additional operations, including:

- HTTP request and response handling.
- JSON serialization and deserialization.
- Base64 encoding and decoding.
- Coordinator scheduling.
- Queue management.
- Worker dispatch and result aggregation.
- Local inter-process communication.

Consequently, the distributed configurations can have lower throughput than the local baseline, even when verification work is executed by multiple worker processes.

The measurements also show that increasing worker count from one to three does not guarantee monotonically increasing throughput.

This experiment therefore demonstrates the overhead and behaviour of the implemented distributed pipeline on one machine; it does not establish that adding physical machines will reduce performance.

### 4.4 Cryptographic and service latency

The raw measurements distinguish cryptographic verification timing from service-level processing.

For example, in the 1,000-transaction Ed25519, one-worker sample:

- Cryptographic median: approximately 0.168 ms.
- Service median: approximately 9.855 ms.
- Average round-trip time: approximately 10.391 ms.

In the corresponding 5,000-transaction sample:

- Cryptographic median: approximately 0.151 ms.
- Service median: approximately 11.098 ms.
- Average round-trip time: approximately 11.411 ms.

These examples illustrate that service and communication overhead can be substantially larger than the underlying cryptographic verification time.

They are individual raw-run examples, not median values for the complete suite.

## 5. Performance Figures

The benchmark graph-generation script produces nine figures under `results/figures/`.

| Figure | Description |
|---|---|
| `throughput_1000.png` | Throughput by algorithm and worker configuration for 1,000 transactions |
| `duration_1000.png` | Execution duration for 1,000 transactions |
| `speedup_1000.png` | Distributed speedup for 1,000 transactions |
| `efficiency_1000.png` | Parallel efficiency for 1,000 transactions |
| `throughput_5000.png` | Throughput by algorithm and worker configuration for 5,000 transactions |
| `duration_5000.png` | Execution duration for 5,000 transactions |
| `speedup_5000.png` | Distributed speedup for 5,000 transactions |
| `efficiency_5000.png` | Parallel efficiency for 5,000 transactions |
| `throughput_workload_comparison.png` | Throughput comparison across the two workload sizes |

These figures are generated from the corresponding median CSV data.

## 6. Correctness Validation

Both benchmark suites completed all configured measurements.

| Validation | 1,000 transactions | 5,000 transactions |
|---|---:|---:|
| Raw measurements | 72 | 72 |
| Expected transactions per run | 1,000 | 5,000 |
| Runs with complete verification | 72 | 72 |
| Runs with failed jobs | 0 | 0 |
| Runs with verdict mismatches | 0 | 0 |

Across both suites, the experiments processed 432,000 transaction verdicts:

- 72 runs × 1,000 transactions = 72,000 verdicts.
- 72 runs × 5,000 transactions = 360,000 verdicts.
- Total = 432,000 verdicts.

No failed jobs or verdict mismatches were recorded in these benchmark runs.

The latest verified automated test execution also reported 162 passing tests across unit, integration, security, distributed and fault-tolerance testing. Python compilation checks completed successfully.

## 7. Historical Localhost Fault-Injection Evaluation

The following results describe the historical Phase 2 localhost fault-injection experiments. They are separate from the final physical two-laptop fault-injection evaluation in Section 11.4.

Fault-injection experiments evaluated the framework's recovery behaviour under three scenarios:

1. Worker crash.
2. Dropped requests.
3. Network partition.

Each scenario used:

| Parameter | Value |
|---|---:|
| Transactions per scenario | 1,000 |
| Algorithm | ML-DSA-44 |
| Workers | 3 |
| Invalid transaction percentage | 5% |
| Batch size | 10 |

Across the three scenarios:

| Measure | Result |
|---|---:|
| Total final verdicts | 3,000 |
| Verdict mismatches | 0 |
| Failed jobs remaining | 0 |
| Crash-scenario retries/recoveries | 30 |
| Drop-scenario retries/recoveries | 30 |
| Partition-scenario retries/recoveries | 20 |

The fault-injection results are documented in `results/fault_injection_summary.md`.

These experiments demonstrate successful recovery and correct final verdicts for the tested scenarios. They do not prove exactly-once execution, Byzantine fault tolerance or recovery under every possible failure sequence.

## 8. Historical Phase 1 Results

Earlier Phase 1 experiments were performed in a Linux virtual-machine environment and evaluated a smaller algorithm set.

Those measurements belong to a different experimental environment and configuration.

They should be treated as historical results rather than merged directly with the Windows localhost Phase 2 benchmark figures.

The earlier report is retained separately at `results/phase2_localhost_validation/REPORT.md`.

## 9. Limitations

The evaluation includes both the historical Windows localhost experiments and the subsequent physical two-laptop experiments. Their results are reported separately because their deployment configurations differ.

The following limitations apply:

1. **Limited physical deployment scale:** The multi-laptop evaluation used two physical Windows machines connected over a local network. It does not represent geographically distributed or internet-scale deployment.
2. **Historical localhost configuration:** The original 1,000- and 5,000-transaction benchmark suites used separate coordinator and worker processes on one machine. These results are retained as localhost measurements and are not combined with the physical multi-laptop results.
3. **Synthetic transaction descriptions:** The workload uses canonical JSON verification messages with Solana-style transaction descriptions rather than native Solana transaction serialization.
4. **No production validator integration:** The framework is not integrated into or a modification of Agave, Firedancer or a production Solana validator.
5. **Transport and coordination overhead:** HTTP, JSON, Base64 processing, scheduling, job dispatch and result aggregation contribute to service latency and reduce distributed throughput in the tested configurations.
6. **Limited repetitions and configurations:** Three repetitions per benchmark configuration provide comparative evidence but not a comprehensive statistical characterization across hardware and network environments.
7. **Hardware and network dependence:** Throughput and latency depend on the algorithms, worker hardware, software environment and network conditions used during testing.
8. **Scheduling policy dependence:** The best-performing policy varied across algorithms. No universally optimal scheduling policy was established.
9. **Fault-injection scope:** Physical multi-laptop fault tests covered controlled worker crash and network partition scenarios. Earlier localhost tests also covered dropped requests. These tests do not establish Byzantine fault tolerance or formal exactly-once processing under all failure sequences.
10. **Cryptographic library caveats:** External libraries are used; this project does not claim independent cryptographic certification or FIPS 140 validation.
11. **Falcon implementation:** The implementation uses `falcon-python` based on the original Falcon implementation and should not be described as FN-DSA or FIPS 206.
12. **ML-DSA context:** ML-DSA signing uses an empty context in the tested implementation.
13. **Scope of performance claims:** Throughput values are measurements from the specified framework, hardware, software versions and configurations. They are not Solana network TPS and should not be generalized beyond the tested conditions.

## 10. Conclusion

The Phase 2 implementation successfully integrates six signature algorithms into a common distributed verification framework and evaluates them using 1,000- and 5,000-transaction workloads.

Both benchmark suites completed 72 measurements each, with no failed jobs or verdict mismatches in the recorded runs. The framework also passed 162 automated tests in its latest verified test execution.

Falcon-512 achieved the highest local baseline throughput in both benchmark workloads. Distributed performance varied by algorithm and worker count, and the addition of workers did not consistently improve throughput because the distributed pipeline introduces communication and coordination overhead.

Fault-injection experiments further demonstrated recovery under the tested worker crash, dropped-request and network-partition scenarios.

The original benchmark results establish the correctness and measured performance of the localhost implementation under their specified experimental conditions. The subsequent evaluation, reported in Section 11, extends the experimental evidence to two physical laptops and includes repeated six-algorithm benchmarks, scheduling-policy comparisons and controlled worker crash and network partition tests. Native Solana transaction integration, validator-side testing and evaluation across larger and geographically distributed deployments remain important future work.

## 11. Final Multi-Laptop Evaluation (9 December 2026)

### 11.1 Evaluation Objective and Environment

A final evaluation was conducted across two physical Windows 11 laptops to validate the distributed framework beyond a localhost-only configuration.

The evaluation used four worker processes:
- Laptop A: three workers (`worker-01`, `worker-02`, and `worker-03`).
- Laptop B: one worker (`worker-04`).

The coordinator ran on Laptop A. Laptop B connected to the coordinator over the local network.

The six evaluated signature algorithms were Ed25519, ML-DSA-44, ML-DSA-65, ML-DSA-87, Falcon-512, and Falcon-1024.

The principal benchmark configuration used:
- 1,000 verification jobs per experiment.
- 5% intentionally invalid signatures.
- Batch size of 10.
- Four distributed workers.
- Three repetitions for each algorithm and execution mode.

The six-algorithm benchmark contained 36 experiments: six algorithms, two execution modes (local baseline and distributed), and three repetitions. All experiments completed with zero verification mismatches and zero failed jobs.

Laptop B completed 2,420 jobs across the three-repeat six-algorithm benchmark.

### 11.2 Local Baseline Versus Distributed Execution

The following table reports mean throughput across three repetitions. Standard deviation is the sample standard deviation.

| Algorithm | Local baseline mean (TPS) | Baseline SD | Distributed mean (TPS) | Distributed SD | Mean speedup |
|---|---:|---:|---:|---:|---:|
| Ed25519 | 5806.54 | 218.70 | 1883.58 | 175.75 | 0.324x |
| ML-DSA-44 | 5019.46 | 60.58 | 1804.91 | 67.05 | 0.360x |
| ML-DSA-65 | 3122.17 | 43.98 | 1554.15 | 68.72 | 0.498x |
| ML-DSA-87 | 2021.63 | 59.18 | 1524.30 | 84.59 | 0.755x |
| Falcon-512 | 11147.95 | 1299.84 | 1798.65 | 88.57 | 0.163x |
| Falcon-1024 | 6132.85 | 489.47 | 1816.87 | 59.00 | 0.296x |

The distributed configuration did not outperform the local baseline in these experiments. The coordinator, HTTP communication, job dispatch, worker coordination, and result collection introduced overhead that outweighed the benefit of distributing verification across the available machines.

These results are throughput measurements for this framework and test configuration. They should not be interpreted as Solana blockchain transaction throughput.

### 11.3 Scheduling Policy Comparison

A separate three-repeat policy experiment evaluated three scheduling policies across all six algorithms:
- Least outstanding.
- Random.
- Round robin.

The complete suite contained 90 experiments, including baseline and default distributed configurations. The explicit policy comparison uses only the 54 experiments whose names begin with `G-policy-`: six algorithms, three policies, and three repetitions per combination. Default distributed `C-workers-4` runs are excluded from the policy-only comparison.

All 90 experiments completed with zero verification mismatches and zero failed jobs. Laptop B completed all 9,560 jobs assigned to it during this suite.

Mean throughput and sample standard deviation for the explicit policy experiments are shown below.

| Algorithm | Scheduling policy | Mean throughput (TPS) | Sample SD |
|---|---|---:|---:|
| Ed25519 | Least outstanding | 1979.03 | 94.97 |
| Ed25519 | Random | 1899.83 | 69.99 |
| Ed25519 | Round robin | 1774.45 | 254.44 |
| ML-DSA-44 | Least outstanding | 1662.92 | 67.45 |
| ML-DSA-44 | Random | 1599.09 | 104.70 |
| ML-DSA-44 | Round robin | 1686.34 | 14.70 |
| ML-DSA-65 | Least outstanding | 1651.65 | 40.31 |
| ML-DSA-65 | Random | 1687.36 | 69.32 |
| ML-DSA-65 | Round robin | 1553.87 | 47.95 |
| ML-DSA-87 | Least outstanding | 1537.76 | 49.16 |
| ML-DSA-87 | Random | 1497.79 | 90.49 |
| ML-DSA-87 | Round robin | 1566.25 | 143.84 |
| Falcon-512 | Least outstanding | 1810.54 | 79.33 |
| Falcon-512 | Random | 1903.38 | 60.13 |
| Falcon-512 | Round robin | 1872.67 | 86.51 |
| Falcon-1024 | Least outstanding | 1682.13 | 160.94 |
| Falcon-1024 | Random | 1712.75 | 54.73 |
| Falcon-1024 | Round robin | 1754.83 | 67.01 |

The highest-throughput policy varied by algorithm:
- Ed25519: least outstanding.
- ML-DSA-44: round robin.
- ML-DSA-65: random.
- ML-DSA-87: round robin.
- Falcon-512: random.
- Falcon-1024: round robin.

No scheduling policy was universally best. The observed differences are specific to the tested hardware, worker configuration, and workload.

### 11.4 Multi-Laptop Fault-Injection Evaluation

Two additional experiments evaluated worker failure handling across the physical two-laptop configuration. Both used Ed25519, 5,000 jobs, 5% invalid signatures, batch size 10, and four workers.

#### Network partition experiment

The partition experiment completed with:
- 5,000 jobs submitted and 5,000 verified.
- 4,750 accepted signatures and 250 rejected signatures.
- Zero verification mismatches and zero failed jobs.
- 30 jobs reassigned, 30 retry attempts, and 30 jobs recovered.
- Laptop B completed 1,250 jobs.
- System-reported recovery time: 0.075264 seconds.

Throughput measurements were:
- Local baseline: 5,885 TPS.
- Normal distributed execution: 1,712 TPS.
- Partition fault-injection execution: 1,600 TPS.

#### Worker crash experiment

The crash experiment completed with:
- 5,000 jobs submitted and 5,000 verified.
- 4,750 accepted signatures and 250 rejected signatures.
- Zero verification mismatches and zero failed jobs.
- 30 jobs reassigned, 30 retry attempts, and 30 jobs recovered.
- Laptop B completed 1,290 jobs.
- System-reported recovery time: 2.070177 seconds.

Throughput measurements were:
- Local baseline: 5,810 TPS.
- Normal distributed execution: 1,792 TPS.
- Worker-crash execution: 1,584 TPS.

The crash experiment detected one worker failure. Three batches failed on the affected worker, and 30 jobs were requeued and recovered. No permanently failed jobs or duplicate completions were recorded in this experiment.

The recovery-time values are system-reported measurements. They should not be interpreted as complete end-to-end outage durations.

These experiments demonstrate recovery behavior under the tested controlled partition and crash scenarios. They do not establish Byzantine fault tolerance or production-grade exactly-once execution guarantees.

### 11.5 Final Evidence Figures and Exports

The final multi-laptop figures and their supporting statistics are stored under `results/final_evidence/`.

| Evidence file | Description |
|---|---|
| `figures/final_algorithm_throughput.png` | Local baseline versus distributed throughput by algorithm |
| `figures/final_scheduling_policy_comparison.png` | Scheduling policy throughput comparison |
| `figures/final_fault_worker_contribution.png` | Worker contribution during fault experiments |
| `figures/final_fault_recovery_outcomes.png` | Job reassignment and recovery outcomes |
| `figures/final_fault_throughput_comparison.png` | Throughput comparison for normal and fault-injection runs |
| `figures/final_graph_statistics.csv` | Statistics used to generate the final figures |

The raw SQLite evidence snapshot and CSV/JSON exports are retained under `results/final_evidence/` and `results/final_evidence/exports/`, respectively.

## 12. Interpretation of the Final Evaluation

The final physical multi-laptop experiments extend the earlier localhost evaluation by demonstrating coordinator-worker execution across two separate Windows machines.

The results support the following observations:

1. **Cross-machine execution:** The coordinator successfully distributed verification work to workers on both laptops.
2. **Verification correctness:** The reported benchmark and fault-injection experiments completed without verification mismatches.
3. **Scheduling behavior:** The best-performing scheduling policy varied across signature algorithms.
4. **Communication overhead:** Distributed execution was slower than the local baseline in the tested configurations.
5. **Fault recovery:** The controlled crash and partition experiments recovered the affected jobs without permanently failed jobs in those runs.
6. **Hardware and workload dependence:** Throughput and scheduling results depend on the algorithm, worker hardware, communication overhead, and workload configuration.

The findings demonstrate the functionality of the implemented distributed verification prototype under the tested conditions. They do not establish that distributed execution is always faster or that the system is ready for production deployment.

## 13. Updated Limitations

The final evaluation addresses the earlier limitation of having only localhost measurements by including two physical laptops. However, several limitations remain:

- The physical multi-laptop evaluation used two machines on a local network; it does not represent geographically distributed or internet-scale deployment.
- The framework uses canonical JSON verification messages and is Solana-inspired. It is not integrated into or a modification of the native Solana validator or transaction pipeline.
- Throughput values are framework benchmark measurements, not Solana network TPS.
- Distributed execution was slower than the local baseline in the tested configurations because of coordination and communication overhead.
- Scheduling policy results are workload- and hardware-dependent; no universally optimal policy was established.
- Fault injection covered controlled worker crash and network partition scenarios. It did not establish Byzantine fault tolerance.
- The experiments do not prove exactly-once processing under all failure conditions or provide production-grade reliability guarantees.
- The cryptographic implementation depends on the selected Python libraries. The use of these libraries does not imply FIPS 140 validation.
- The Falcon implementation uses `falcon-python` based on the original Falcon implementation and should not be described as FN-DSA or FIPS 206.
- ML-DSA signing uses an empty context in the tested implementation.
- Benchmark results are measurements from the specified hardware, software versions, and configurations; they should not be generalized beyond those conditions without further evaluation.

## 14. Updated Conclusion

The project implemented and evaluated a distributed post-quantum signature-verification framework supporting Ed25519, ML-DSA-44, ML-DSA-65, ML-DSA-87, Falcon-512, and Falcon-1024.

The final evaluation included repeated six-algorithm benchmarks across two physical laptops, scheduling-policy comparisons, and controlled worker crash and network partition experiments. The tested runs completed with zero verification mismatches and zero failed jobs.

The results show that distributed verification is operational across the tested machines and that the framework can recover reassigned work under the evaluated failure scenarios. However, coordination and network overhead reduced throughput relative to the local baseline, and scheduling performance varied by algorithm.

The project therefore demonstrates a functional distributed verification prototype and provides experimental evidence about correctness, scheduling behavior, communication overhead, and controlled fault recovery. Its findings remain bounded by the stated experimental configuration and implementation limitations.
