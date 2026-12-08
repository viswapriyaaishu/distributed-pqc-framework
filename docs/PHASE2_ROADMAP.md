# Phase 2 Roadmap and Future Work

## 1. Project Status

Phase 2 extends the Phase 1 post-quantum signature verification prototype into a distributed verification framework.

The current implementation supports six signature algorithms, a coordinator-worker architecture, benchmark execution, fault injection, and performance reporting.

The completed work and remaining research are separated below to avoid presenting implemented features as future tasks.

## 2. Completed Milestones

### 2.1 Cryptographic integration

The framework integrates six algorithms through a common `CryptoProvider` interface:

1. Ed25519
2. ML-DSA-44
3. ML-DSA-65
4. ML-DSA-87
5. Falcon-512
6. Falcon-1024

Falcon is integrated through the PQClean-based `falcon-python` package. This is not a claim of final FN-DSA or FIPS 206 compliance.

### 2.2 Distributed verification

Completed implementation includes:

- Coordinator and worker services.
- Worker registration and heartbeat monitoring.
- Worker health and availability tracking.
- Least-outstanding-work scheduling.
- Batch-based verification dispatch.
- Retry and recovery handling.
- Worker-side idempotency and first-verdict-wins handling.
- Verification result aggregation.

### 2.3 Testing and correctness

The latest verified test execution reported 162 passing tests across unit, integration, security, distributed and fault-tolerance testing.

Additional validation includes:

- Python compilation checks.
- Algorithm key and signature-size assertions.
- Message-integrity and tampering checks.
- Private-key isolation checks.
- Worker failure and recovery scenarios.

### 2.4 Historical localhost benchmark experiments

Two historical six-algorithm benchmark suites were completed using localhost
multi-process execution:

| Parameter | 1,000-transaction suite | 5,000-transaction suite |
|---|---:|---:|
| Algorithms | 6 | 6 |
| Configurations per algorithm | Baseline + 1, 2 and 3 workers | Baseline + 1, 2 and 3 workers |
| Repeats per configuration | 3 | 3 |
| Total measurements | 72 | 72 |
| Verdict mismatches | 0 | 0 |
| Failed jobs | 0 | 0 |

The historical results are stored in:

- `results/suites/phase2_six_algorithms_1000_fixed/`
- `results/suites/phase2_six_algorithms_5000_fixed/`
- `results/six_algorithm_combined_results.csv`

These are localhost measurements, not physical multi-machine benchmark
results. Historical figures under `results/figures/` belong to this
earlier evaluation.

### 2.4.1 Final physical two-laptop evaluation

A separate physical evaluation was completed on two Windows 11 laptops:

- Laptop A hosted the coordinator and three worker processes.
- Laptop B hosted one additional worker process.
- Four worker processes participated across the two physical machines.

The completed physical evaluation included:

- 36 main benchmark runs across six algorithms, baseline and distributed
  configurations, and three repeats. Each main benchmark run used
  1,000 transactions.
- 90 scheduling evaluation records, including 54 explicit scheduling-policy
  comparison runs.
- Two physical fault-injection experiments, each submitting 5,000 jobs:
  one network-partition experiment and one worker-crash experiment.

All recorded physical benchmark and scheduling runs completed without
verdict mismatches or failed jobs. Both physical fault experiments completed
with zero verdict mismatches and zero permanently failed jobs.

The physical evaluation figures and statistics are stored under
`results/final_evidence/figures/`. Detailed evidence is documented in
`TESTING.md`, `RESULTS_AND_ANALYSIS.md` and
`EXPERIMENTAL_METHODOLOGY.md`.

The physical results apply to the tested two-laptop configuration only.
They do not establish large-scale cluster scalability or production
Solana validator performance.

### 2.5 Historical localhost fault-injection experiments

The historical localhost fault-injection experiments evaluated:

- Worker crash.
- Dropped requests.
- Network partition.

Each scenario used 1,000 transactions with ML-DSA-44 and three workers.

Across the three scenarios:

- 3,000 final verdicts were produced.
- No verdict mismatches were recorded.
- No failed jobs remained.
- Retries and recovery were observed.

The results are documented in `results/fault_injection_summary.md`.

These results demonstrate recovery and final-verdict correctness for the tested scenarios, not a formal exactly-once execution guarantee.

## 3. Remaining Research and Evaluation Work

The following items remain future work; completed two-laptop experiments
are not listed as pending:

1. Evaluate additional physical machines and larger worker counts.
2. Measure per-machine cryptographic baselines under controlled conditions
   and document hardware-specific differences.
3. Investigate heterogeneous worker capacities and scheduling behaviour
   under substantially different hardware and network conditions.
4. Extend independent repetitions and report statistical confidence
   intervals and effect sizes where the data supports them.
5. Evaluate deployment across different networks and geographic locations.
6. Archive additional reproducibility metadata and experiment configurations
   for future extended evaluations.

The final two-laptop benchmark, scheduling and fault-injection evaluations
are completed and documented in the results and testing reports.

## 4. Engineering Improvements

### 4.1 Binary transport

Evaluate gRPC/Protobuf or length-prefixed binary TCP transport as alternatives to HTTP/JSON.

Measure the impact of serialization, Base64 encoding, payload size and network overhead.

### 4.2 Secure worker communication

Implement native TLS and mutual TLS authentication with per-worker credentials.

A WireGuard-based deployment guide may also be evaluated for protected inter-machine communication.

### 4.3 Adaptive batching and scheduling

Investigate:

- Adaptive batch sizing based on network round-trip time and verification cost.
- Work stealing between workers.
- Scheduling policies that account for worker capacity and observed latency.
- Backpressure and queue management under uneven workloads.

### 4.4 Coordinator reliability

Investigate persistent in-flight job state, coordinator recovery after failure and multiple-coordinator architectures.

### 4.5 Cryptographic optimization

Potential research includes:

- Batch-verification primitives where supported by the selected libraries.
- GPU or hardware-accelerated implementations.
- AVX2-enabled implementations where available.
- Public-key caching and verification-key reuse studies.
- Performance comparisons using unique keys versus reused signer pools.

## 5. Research Extensions

### 5.1 Additional post-quantum algorithms

Integrate SLH-DSA through the common provider interface and evaluate its key sizes, signature sizes and performance.

### 5.2 Native Solana transaction integration

Replace the current Solana-style transaction descriptions with native Solana transaction serialization.

Study:

- Native transaction structure and serialization.
- The 1,232-byte packet-size constraint.
- Compatibility with larger post-quantum signatures.
- Off-packet signature approaches.
- Signature aggregation and account-level alternatives.

The current framework does not implement native Solana transaction processing.

### 5.3 Validator-side prototype

Investigate integration with the validator signature-verification stage, for example through an Agave or Firedancer prototype.

The objective would be to measure the effect of post-quantum verification on actual validator throughput and latency.

### 5.4 Hybrid signatures

Evaluate combined classical and post-quantum signatures, such as Ed25519 plus ML-DSA.

Measure the additional computational cost, signature size and verification latency.

### 5.5 Statistical and heterogeneous-cluster evaluation

Extend the experiments using:

- More independent repetitions.
- Confidence intervals.
- Effect sizes.
- Variability analysis.
- Different hardware configurations.
- Heterogeneous worker capacities.
- Different network conditions.

## 6. Current Scope and Limitations

The project has completed both historical localhost multi-process
experiments and a physical evaluation using four worker processes across
two Windows 11 laptops.

The physical evaluation provides evidence for the tested two-laptop
configuration. It does not establish performance scaling across larger
clusters, geographically distributed deployments or heterogeneous
hardware configurations.

The framework uses Solana-style transaction descriptions rather than
native Solana transaction serialization and is not integrated into a
production validator. Its throughput measurements must not be presented
as production Solana transaction throughput.

The fault-injection experiments demonstrate recovery for the tested
worker-crash and network-partition cases. They do not establish formal
exactly-once execution, Byzantine fault tolerance or production-grade
availability.

Security hardening, including mutual TLS and production credential
management, remains future work. Falcon integration uses the
PQClean-based `falcon-python` package and does not establish FN-DSA
or FIPS 206 compliance.

## 7. Roadmap Summary

| Area | Status |
|---|---|
| Six-algorithm integration | Completed |
| Coordinator-worker framework | Implemented |
| Unit, integration, security and distributed tests | Latest verified: 162 passed |
| 1,000-transaction benchmark | Completed |
| 5,000-transaction benchmark | Completed |
| Performance graph generation | Completed |
| Historical localhost crash, drop and partition fault injection | Completed |
| Physical worker-crash and network-partition experiments | Completed |
| Physical two-laptop evaluation (four workers) | Completed |
| Native Solana transaction integration | Pending |
| Validator-side prototype | Pending |
| Mutual TLS deployment | Pending |
| SLH-DSA integration | Pending |
| Adaptive batching and work stealing | Future work |
| Statistical confidence intervals and effect sizes | Further evaluation required |
| Larger and heterogeneous-cluster evaluation | Future work |
