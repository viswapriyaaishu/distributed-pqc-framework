# Post-Quantum Cryptography for Solana Transactions

## 1. Overview

This project evaluates the performance and practical implications of integrating post-quantum digital signatures into a Solana-oriented transaction-processing workflow.

It compares conventional Ed25519 signatures with ML-DSA-44, ML-DSA-65, and ML-DSA-87. The project includes cryptographic microbenchmarks, transaction-processing simulations, and diagnostic tests using external ACVP verification vectors.

The goal is to understand the trade-offs between signature verification performance, signature size, public-key size, and the potential impact of post-quantum signatures on transaction-processing workloads.

This is a research prototype. It does not replace Solana's native transaction-signature verification or claim production-ready post-quantum integration.

## 2. Objectives

- Benchmark key generation, signing, and verification for Ed25519 and ML-DSA variants.
- Compare public-key and signature sizes.
- Generate reproducible benchmark results in CSV format.
- Simulate transaction-processing workloads with different transaction counts and signature counts.
- Explore idealized parallel verification estimates.
- Test external ML-DSA verification vectors and document implementation limitations.
- Explain the architectural constraints involved in applying post-quantum signatures to Solana transactions.

## 3. Algorithms Compared

| Algorithm | Type | Public-key size | Signature size |
|---|---|---:|---:|
| Ed25519 | Conventional digital signature | 32 bytes | 64 bytes |
| ML-DSA-44 | Post-quantum digital signature | 1,312 bytes | 2,420 bytes |
| ML-DSA-65 | Post-quantum digital signature | 1,952 bytes | 3,309 bytes |
| ML-DSA-87 | Post-quantum digital signature | 2,592 bytes | 4,627 bytes |

The ML-DSA sizes shown are the standard sizes for the corresponding parameter sets. Ed25519 is used as the conventional baseline.

## 4. Technology Stack

- **Python:** Benchmarking, test execution, and transaction simulation.
- **`cryptography`:** Ed25519 implementation.
- **`pqcrypto`:** Python bindings used for ML-DSA operations.
- **CSV:** Storage of benchmark and simulation results.
- **SVG:** Visualization of transaction-simulation results.
- **Git:** Source control and experiment history.
- **NIST ACVP vectors:** External verification test inputs and expected results.

## 5. Project Components

### `benchmark.py`

Measures the following operations for each algorithm:

- Key generation
- Digital-signature creation
- Digital-signature verification

The benchmark performs warm-up operations, measures batches of repeated operations, checks signature correctness, and records the median of the batch means alongside other timing statistics.

It generates:

- `benchmark_results.csv`
- `benchmark_environment.json`

### `transaction_simulator.py`

Uses the measured verification timings and signature sizes to estimate the workload associated with different transaction counts, signatures per transaction, and worker counts.

It generates:

- `transaction_simulation.csv`
- `transaction_simulation.svg`

The simulator is a mathematical model, not a Solana validator benchmark. Its parallel estimates assume ideal scaling and do not account for real-world scheduling, communication, contention, or validator overhead.

### `test_acvp_vectors.py`

Runs the available external ML-DSA verification vectors against the installed implementation and compares actual verification outcomes with the expected results.

The test report records matched outcomes, mismatches, skipped internal-interface groups, and limitations.

### `implementation_notes.txt`

Documents package provenance, implementation information, and relevant security and validation caveats.

### `test_vectors/`

Contains the downloaded ACVP ML-DSA signature-verification prompt and expected-results files used in the diagnostic tests.

## 6. Benchmark Results

The following are the latest recorded local benchmark results. Times are in milliseconds. The reported timing is the **median of the batch means**.

| Algorithm | Key generation (ms) | Signing (ms) | Verification (ms) |
|---|---:|---:|---:|
| Ed25519 | 0.045992 | 0.041788 | 0.117105 |
| ML-DSA-44 | 0.139544 | 12.287177 | 0.207448 |
| ML-DSA-65 | 0.349331 | 15.733906 | 0.662259 |
| ML-DSA-87 | 0.645549 | 17.791373 | 0.422424 |

These are measurements from one Windows development machine, not universal performance figures. Results varied between runs, so further controlled repetitions are needed before drawing strong performance conclusions.

### Benchmark Environment and Reproducibility

The recorded environment for the latest benchmark run was:

- Python 3.12.10, 64-bit
- Windows 11
- Intel Core i7-10510U CPU, 8 logical processors
- `cryptography==50.0.2`
- `pqcrypto==1.0.0`
- 10 warm-up operations per operation
- 15 batches
- 100 iterations per batch

Benchmark timings include Python wrapper and library overhead. Results can vary with system load, power settings, and other environmental conditions. Repeat runs under controlled conditions before drawing strong conclusions.

The simulator's parallel estimates assume ideal scaling. They are mathematical projections, not measured parallel throughput.

## 7. Transaction Simulation

The simulator explores workloads using:

- Transaction counts of 100, 1,000, 10,000, and 100,000
- One, two, or four signatures per transaction
- One, four, or eight idealized workers

This produces 36 scenarios per algorithm and 144 scenarios across the four algorithms.

For each scenario, the simulator estimates the total signature payload and verification time based on the measured verification timing.

For example, for 10,000 transactions with one signature each, the recorded estimates were:

| Algorithm | Signature payload | Serial verification estimate | Idealized four-worker estimate |
|---|---:|---:|---:|
| Ed25519 | 625.00 KiB | 1.171 s | 0.293 s |
| ML-DSA-44 | 23,632.81 KiB | 2.074 s | 0.519 s |
| ML-DSA-65 | 32,314.45 KiB | 6.623 s | 1.656 s |
| ML-DSA-87 | 45,185.55 KiB | 4.224 s | 1.056 s |

These estimates are derived from local microbenchmark measurements. They are not measured Solana throughput, end-to-end transaction latency, or actual multi-worker performance.

The larger ML-DSA signatures also imply a substantial increase in signature payload compared with Ed25519. This is an important consideration when evaluating transaction-size and network-bandwidth constraints.

## 8. Validation

### Benchmark correctness

The benchmark checks that a valid signature verifies successfully and that a tampered message is rejected before timing the operations.

The timing results should be interpreted as local microbenchmark measurements. They do not demonstrate network-level performance or production validator performance.

### Transaction simulator checks

The simulator generated 144 scenarios. All rows passed the signature-count, payload, and parallel-time checks. A separate comparison also matched the serial estimates for all four algorithms in the 10,000-transaction, one-signature scenario.

### ACVP external verification diagnostic

The external ACVP verification runner produced the following results:

| Parameter set | Pure verification | Pre-hash verification |
|---|---:|---:|
| ML-DSA-44 | 15/15 matched | 15/15 matched |
| ML-DSA-65 | 15/15 matched | 15/15 matched |
| ML-DSA-87 | 14/15 matched | 15/15 matched |
| **Total** | **44/45 matched** | **45/45 matched** |

Overall, the main external verification runner matched **89 of 90 expected outcomes**. One ML-DSA-87 pure-verification vector, `tcId 67`, expected verification to succeed but failed with `InvalidSignatureError`.

The 90 internal-interface test cases were skipped. A separate diagnostic matched all seven external SHAKE pre-hash vectors using 32-byte SHAKE-128 and 64-byte SHAKE-256 digests. This limited result does not establish complete pre-hash conformance.

### ML-DSA context-boundary diagnostic

A local diagnostic using the installed `pqcrypto==1.0.0` package produced these results for ML-DSA-87:

| Context length | Local sign/verify result |
|---:|---|
| 252 bytes | Passed |
| 253 bytes | Passed |
| 254 bytes | Rejected with `ValueError: invalid context length` |
| 255 bytes | Rejected with `ValueError: invalid context length` |

The external pure-verification ACVP vector `tcId 67` uses a 255-byte context and returned `InvalidSignatureError: signature verification failed`. The boundary test and vector failure are related observations, but the tests do not prove that context length alone explains the vector mismatch.

The main external verification runner matched 89 of 90 expected outcomes. Its internal-interface groups were skipped, and the separate diagnostic matched all seven external SHAKE pre-hash vectors using 32-byte SHAKE-128 and 64-byte SHAKE-256 digests.

**Limitation:** These are diagnostic results for the installed implementation, not proof of full FIPS 204 conformance or FIPS 140 validation. The context-boundary behavior should be investigated further before using this implementation where full specification compliance is required.

## 9. Implementation and Security Limitations

- The project is an experimental research prototype.
- The installed `pqcrypto==1.0.0` package provides Python bindings backed by a compiled native extension.
- The package's upstream documentation states that its underlying cryptographic implementations have not undergone a formal security audit.
- Successful signing and verification tests establish basic functionality for the tested cases; they do not prove complete algorithm conformance.
- The ACVP diagnostic is limited to the external verification cases executed by the test runner. Internal-interface cases were skipped.
- The observed ML-DSA-87 context-boundary behavior requires further investigation.
- No claim of FIPS 204 algorithm conformance or FIPS 140 validation is made.
- Benchmark results depend on the machine, runtime, implementation, and measurement conditions.
- The transaction simulator assumes ideal parallel scaling and does not model all real-world costs.

## 10. Relationship to Solana

Solana currently relies on Ed25519 for its native transaction-signature verification workflow. This project does not modify the Solana validator or replace that verification mechanism.

A Solana program cannot simply replace the validator's native transaction-signature verification with ML-DSA. Application-level post-quantum signature verification would be a separate design that must account for program execution limits, compute costs, transaction size, and the storage and transmission of larger public keys and signatures.

The benchmark and simulator provide initial measurements to inform such a design, but they do not establish that ML-DSA can be used as a drop-in replacement for native Solana transaction signatures.

A future integration would need a clearly defined threat model, transaction format, verification architecture, and performance evaluation against an actual Solana development environment.

## 11. Reproducing Experiments

Run commands from the project root in an activated Python virtual environment.

### Run the cryptographic benchmark

```powershell
python .\benchmark.py
```

This generates the benchmark CSV and environment metadata when the benchmark completes successfully.

### Run the transaction simulator

```powershell
python .\transaction_simulator.py
```

This reads the benchmark results and generates the transaction simulation CSV and SVG.

### Run the ACVP diagnostic

```powershell
python .\test_acvp_vectors.py
```

Review the generated report for matched outcomes, mismatches, and skipped tests. Do not interpret a successful run as proof of complete FIPS conformance.

### Check Python syntax

```powershell
python -m py_compile .\benchmark.py .\transaction_simulator.py .\test_acvp_vectors.py
```

## 12. Future Work

- Investigate the ML-DSA-87 255-byte context incompatibility and the remaining ACVP mismatch.
- Expand pre-hash testing beyond the seven external SHAKE vectors already checked.
- Run additional benchmarks under controlled CPU and power conditions.
- Report variability and compare results across independent runs.
- Expand automated tests and preserve test reports.
- Explore a real Solana integration only after defining a feasible architecture and its limitations.

## 13. References

- NIST, *FIPS 204: Module-Lattice-Based Digital Signature Standard*: https://csrc.nist.gov/pubs/fips/204/final
- NIST ACVP Server: https://github.com/usnistgov/ACVP-Server
- `pqcrypto` on PyPI: https://pypi.org/project/pqcrypto/1.0.0/
- `pqcrypto` upstream repository: https://github.com/backbone-hq/pqcrypto
- Solana documentation: https://solana.com/docs

## 14. Project Status

The current prototype includes cryptographic microbenchmarks, a transaction-processing simulator, external ACVP verification diagnostics, and documentation of known implementation limitations.

The work provides an initial comparison of conventional and post-quantum signature characteristics in a Solana-oriented setting. Further testing, implementation review, and architectural work are required before making claims about complete standard conformance or real Solana integration.

## 15. Signature Verification Integration

### pq_transaction_signature.py

Signs a canonical JSON transaction description using ML-DSA-44, verifies the original, and confirms that a modified transaction is rejected.

### pq_simulation_integration.py

Runs the signature test and writes pq_verification_report.json.

### run_project.py

Runs the transaction simulator followed by the ML-DSA-44 integration test. Run with: python .\run_project.py

### Verification scope

This test verifies a transaction description, not Solana's native serialized transaction. It does not establish native post-quantum Solana integration or production readiness.
