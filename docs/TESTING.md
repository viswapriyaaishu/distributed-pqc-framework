# Testing and Validation

## 1. Overview

This document describes the automated testing and validation performed for the Distributed Post-Quantum Cryptographic Transaction Verification Framework.

Testing covers cryptographic providers, application components, coordinator-worker communication, security-related behaviour, distributed execution and fault recovery.

The latest verified automated test execution reported 162 passing tests.

## 2. Test Environment

The Phase 2 development and validation environment includes:

- Operating system: Windows 11
- Python virtual environment: `.venv`
- Coordinator service: `http://127.0.0.1:8000`
- Worker services: ports 9001, 9002 and 9003
- Cryptographic algorithms: Ed25519, ML-DSA-44, ML-DSA-65, ML-DSA-87, Falcon-512 and Falcon-1024

The historical automated and benchmark tests used separate local coordinator and worker processes.

The final physical evaluation additionally used two Windows laptops connected over a local network. Laptop A hosted the coordinator and three workers; Laptop B hosted one additional worker, giving four workers across two physical machines.

No private network addresses or authentication credentials are included in this document.

## 3. Automated Test Results

The latest verified test breakdown is:

| Test category | Passed tests |
|---|---:|
| Unit tests | 104 |
| Integration tests | 16 |
| Security tests | 15 |
| Distributed tests | 12 |
| Fault-tolerance tests | 15 |
| **Total** | **162** |

All 162 tests passed in the reported execution.

These counts describe the latest verified test run and should be updated if subsequent test changes alter the results.

## 4. Test Categories

### 4.1 Unit Testing

Unit tests validate individual components and functions.

Coverage areas include:

- Cryptographic provider operations.
- Key generation and signature handling.
- Signature verification.
- Algorithm registry behaviour.
- Input and data validation.
- Core application logic.

The cryptographic provider tests exercise the supported algorithm interfaces and their expected behaviour.

### 4.2 Integration Testing

Integration tests validate interactions between framework components.

Areas include:

- Coordinator API behaviour.
- Worker API communication.
- Worker registration and status.
- Task dispatch and result handling.
- Batch processing.
- End-to-end verification workflows.

### 4.3 Security Testing

Security tests evaluate implemented security-related controls and expected rejection behaviour.

Areas include:

- Request validation.
- Invalid signature handling.
- Malformed input handling.
- Authentication and authorization-related behaviour.
- Rejection of invalid verification results.

Passing these tests does not constitute a complete security audit or penetration test.

### 4.4 Distributed Testing

Distributed tests exercise coordinator-worker execution and result aggregation.

Areas include:

- Worker registration.
- Worker availability.
- Task distribution.
- Worker result collection.
- Multiple-worker execution.
- Consistency of final transaction verdicts.

The distributed tests validate the implemented prototype under the tested local execution environment. They do not establish physical multi-machine scaling.

### 4.5 Fault-Tolerance Testing

Fault-tolerance tests evaluate selected failure and recovery behaviour.

Areas include:

- Worker crash handling.
- Dropped requests.
- Network partition scenarios.
- Retry behaviour.
- Recovery of outstanding work.
- Final verdict consistency.

These tests do not establish formal exactly-once execution or Byzantine fault tolerance.

## 5. Historical Six-Algorithm Localhost Benchmark Validation

Two historical benchmark suites were completed using six signature algorithms.

| Parameter | 1,000-transaction suite | 5,000-transaction suite |
|---|---:|---:|
| Algorithms | 6 | 6 |
| Worker configurations | 0, 1, 2, 3 | 0, 1, 2, 3 |
| Repetitions | 3 | 3 |
| Raw measurements | 72 | 72 |
| Verdict mismatches | 0 | 0 |
| Failed jobs | 0 | 0 |

The local baseline is represented by zero distributed workers.

Across both historical localhost suites:

- Total raw benchmark measurements: 144.
- Total transaction verdicts: 432,000.
- No failed jobs were recorded.
- No verdict mismatches were recorded.

The benchmark results are stored in:

- `results/suites/phase2_six_algorithms_1000_fixed/`
- `results/suites/phase2_six_algorithms_5000_fixed/`
- `results/six_algorithm_combined_results.csv`

### 5.1 Final Two-Laptop Benchmark Evaluation (9 December 2026)

The final physical evaluation used two laptops and four workers across six signature algorithms.

| Evaluation | Suite | Experiment records |
|---|---|---:|
| Six-algorithm benchmark | `suite-20261209-164015` | 36 |
| Scheduling-policy comparison | `suite-20261209-165245` | 90 |

The six-algorithm benchmark used 1,000 transactions per run, a 5% invalid-transaction rate, batch size 10 and three repetitions. It included baseline and distributed configurations for all six algorithms.

The scheduling-policy suite contained 90 experiment records, including 54 explicit policy-comparison runs across `least_outstanding`, `random` and `round_robin`. These 54 runs represent six algorithms, three policies and three repetitions.

All recorded runs in these two suites completed without verdict mismatches or final failed jobs. Laptop B participated as the fourth worker.

The historical 144 measurements and the final physical 36-run benchmark are separate evaluation datasets; they should not be combined as though they used the same deployment configuration.

Detailed throughput and performance analysis is available in `docs/RESULTS_AND_ANALYSIS.md`. Experimental procedures are documented in `docs/EXPERIMENTAL_METHODOLOGY.md`.

## 6. Historical Localhost Fault-Injection Validation

Separate historical localhost fault-injection experiments were conducted using ML-DSA-44, three workers and 1,000 transactions per scenario.

The tested scenarios were:

1. Worker crash.
2. Dropped requests.
3. Network partition.

Across all three scenarios, 3,000 final verdicts were produced with zero verdict mismatches and zero remaining failed jobs.

Retries and recovery were observed in the tested scenarios.

The historical detailed results are available in `results/fault_injection_summary.md`.

These results demonstrate recovery for the tested cases; they do not prove exactly-once execution or guarantee recovery from every possible failure.

### 6.1 Final Two-Laptop Fault-Injection Validation (9 December 2026)

Two additional physical fault-injection experiments were completed using Ed25519, 5,000 transactions per experiment, a 5% invalid-transaction rate, batch size 10 and four workers distributed across two laptops.

| Scenario | Experiment suite | Submitted / verified | Reassigned / retried / recovered | Framework-reported recovery time |
|---|---|---:|---:|---:|
| Network partition | `suite-20261209-170622` | 5,000 / 5,000 | 30 / 30 / 30 | 0.075264 s |
| Worker crash | `suite-20261209-171510` | 5,000 / 5,000 | 30 / 30 / 30 | 2.070177 s |

Both experiments produced 4,750 accepted and 250 rejected verdicts, with zero verdict mismatches and zero final failed jobs. One worker failure was detected in each experiment; no worker was permanently marked failed, and no duplicate results were ignored.

The recovery-time values are framework-reported recovery metrics. They should not be interpreted as complete end-to-end outage durations.

These controlled experiments demonstrate recovery for the specific tested worker-crash and network-partition scenarios. They do not establish recovery from every possible failure mode or resilience to malicious or Byzantine workers.

The corresponding experiment evidence is included under `results/final_evidence/` and analysed in `docs/RESULTS_AND_ANALYSIS.md`.

## 7. Python Compilation Validation

Python source compilation was checked using:

```powershell
& ".\.venv\Scripts\python.exe" -m compileall -q dpqc tests scripts
```

The command completed successfully without reported compilation errors.

This check validates Python syntax compilation for the specified source directories. It is not a substitute for executing the application or its tests.

## 8. Reproducing the Automated Tests

Activate the project's virtual environment from the repository root:

```powershell
.\.venv\Scripts\Activate.ps1
```

Run the test suite using pytest:

```powershell
python -m pytest
```

For a detailed test report:

```powershell
python -m pytest -v
```

The test counts documented in this file refer to the latest verified execution, not a guarantee that every future execution will produce identical results.

## 9. Reproducing the Historical Benchmark Suites

Keep the coordinator and the required worker services running before starting the distributed benchmark.

Run the 1,000-transaction suite:

```powershell
.\scripts\run_experiment.ps1 `
    -N 1000 `
    -Repeats 3 `
    -BatchSize 10 `
    -WorkerCounts @(1,2,3) `
    -SuiteId "phase2_six_algorithms_1000_fixed"
```

Run the 5,000-transaction suite:

```powershell
.\scripts\run_experiment.ps1 `
    -N 5000 `
    -Repeats 3 `
    -BatchSize 10 `
    -WorkerCounts @(1,2,3) `
    -SuiteId "phase2_six_algorithms_5000_fixed"
```

The recorded commands reproduce the historical localhost suites. Those suites use six algorithms, a 5% invalid transaction percentage, a signer pool of 16, seed 12345 and the `least_outstanding` scheduling policy. They do not, by themselves, reproduce the final two-laptop evaluation or its scheduling-policy and fault-injection experiments.

Reusing an existing suite identifier may overwrite or conflict with existing output depending on the benchmark runner. Use a new suite identifier when performing a fresh experiment.

## 10. Testing Limitations

The test results should be interpreted within the scope of the implemented testbed and evaluated configurations.

1. **Deployment scale:** The final physical evaluation used four workers across two Windows laptops. Larger clusters, geographically distributed deployments and heterogeneous infrastructure were not evaluated.

2. **Network conditions:** The physical fault-injection experiments covered a controlled worker crash and network partition. They do not represent every possible network failure or outage condition.

3. **Fault tolerance:** The experiments demonstrate recovery in the tested scenarios, but do not formally prove exactly-once execution or recovery from every possible failure. Byzantine and malicious-worker resilience were not evaluated.

4. **Security assurance:** Passing automated security tests does not constitute a formal security proof, independent security audit, production certification or cryptographic-module validation.

5. **Benchmark scope:** The historical localhost benchmark results and final two-laptop results were obtained under different deployment conditions. They should be interpreted separately rather than treated as directly equivalent measurements.

6. **Repeated measurements:** The final benchmark configurations used three repetitions. Results may vary with hardware load, network conditions and runtime environment.

7. **Solana integration:** The framework is a Solana-inspired experimental transaction-verification testbed. It does not modify or integrate directly with a production Solana validator, and its throughput measurements should not be interpreted as native Solana transaction throughput.

8. **Algorithm implementation:** The evaluated signature implementations and libraries have their own implementation and validation limitations. Experimental results do not establish FIPS certification or production suitability.

These limitations define the scope of the current evaluation and motivate further work involving larger deployments, broader failure scenarios, formal verification and native blockchain integration.

## 11. Conclusion

The latest verified automated test execution passed 162 tests across five test categories.

The historical localhost six-algorithm benchmark suites covered 144 raw measurements and 432,000 transaction verdicts, with no recorded failed jobs or verdict mismatches.

The final physical evaluation added a two-laptop, four-worker six-algorithm benchmark comprising 36 runs, a scheduling-policy suite comprising 90 experiment records (including 54 explicit policy-comparison runs), and two 5,000-transaction fault-injection experiments covering a worker crash and a network partition.

Both physical fault-injection experiments completed all 5,000 verdicts with zero mismatches and zero final failed jobs.

These results provide validation evidence for the current experimental implementation. They do not establish production Solana validator performance, large-scale cluster scalability, formal exactly-once execution, Byzantine fault tolerance or complete security assurance.
