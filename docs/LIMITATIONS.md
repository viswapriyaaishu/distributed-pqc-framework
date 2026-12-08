# Limitations and Threats to Validity

## 1. Overview

This document describes the implementation, experimental, deployment and security limitations of the Distributed Post-Quantum Cryptographic Transaction Verification Framework.

The framework demonstrates a distributed transaction-verification prototype supporting classical and post-quantum digital signature algorithms. Its experiments include both Windows localhost multi-process benchmarks and a final two-laptop, four-worker deployment over a local network. These results establish behaviour only under the tested configurations, not production readiness or large-scale distributed performance.

## 2. Deployment and Infrastructure Limitations

### 2.1 Localhost and two-laptop deployment scope

The original Phase 2 benchmark suites ran the coordinator and worker services as separate processes on one Windows machine. These historical measurements share the same host infrastructure and must be interpreted as localhost results.

The final evaluation extended the deployment to two physical laptops connected over a local network:

- Laptop A hosted the coordinator and three worker services.
- Laptop B hosted one additional worker service.
- Four workers participated in the physical multi-laptop experiments.
- The evaluation included a six-algorithm benchmark, scheduling-policy comparisons and controlled worker-failure experiments.

The two-laptop evaluation demonstrates communication and recovery behaviour across independent physical machines under the tested local-network configuration. It does not establish:

- Scaling behaviour across larger clusters.
- Performance across geographically distributed networks.
- Behaviour under systematically controlled latency, packet loss or bandwidth constraints.
- General performance across a broad range of heterogeneous hardware.
- Resilience to complete host, power or coordinator failure.

The physical two-laptop evaluation is therefore completed work, while larger-scale and more diverse deployment evaluation remains future work.

### 2.2 Coordinator dependency

The coordinator manages worker registration, scheduling, task dispatch and result aggregation.

The coordinator is therefore a central component of the current architecture. Its failure can interrupt new task dispatch and coordination.

The current implementation does not demonstrate a highly available, replicated coordinator architecture or automatic coordinator failover.

### 2.3 Network and transport security

The current prototype uses HTTP-based service communication.

Production deployment would require additional security measures, including:

- Mutual TLS (mTLS) for service-to-service authentication.
- Secure credential provisioning and rotation.
- Protected storage of signing and authentication secrets.
- Network segmentation and access control.
- Monitoring, audit logging and incident response procedures.

The current experiments do not establish production-grade transport security.

## 3. Transaction and Solana Integration Limitations

### 3.1 Solana-style transaction descriptions

The framework uses structured, Solana-style transaction descriptions as benchmark inputs.

These are not native serialized Solana transactions and should not be interpreted as a complete implementation of Solana's transaction format or signing pipeline.

### 3.2 No production validator integration

The prototype has not been integrated into the signature-verification stage of a production Agave or Firedancer validator.

Consequently, the current measurements do not establish:

- Actual Solana validator transaction throughput.
- Validator block-processing latency.
- Effects on validator execution pipelines.
- Compatibility with production validator scheduling and runtime behaviour.
- Network-wide consensus or validator performance.

Validator-side integration remains future work.

### 3.3 Transaction size and protocol constraints

Post-quantum public keys and signatures can be substantially larger than classical Ed25519 material.

The current prototype does not demonstrate complete native Solana transaction serialization, packet-size compatibility or end-to-end handling of production transaction size constraints.

These constraints must be evaluated before proposing deployment in the native Solana transaction pipeline.

## 4. Cryptographic Limitations

### 4.1 External cryptographic implementations

The framework integrates cryptographic algorithms through external Python libraries.

It does not independently implement or formally verify the underlying cryptographic primitives.

Correctness tests demonstrate the behaviour of the integrated providers under the tested inputs; they are not a substitute for independent cryptographic audits.

### 4.2 Falcon implementation status

Falcon-512 and Falcon-1024 are integrated using `falcon-python`, a PQClean-based Falcon implementation.

This integration must not be described as final FN-DSA or FIPS 206 compliance.

The project does not claim independent certification of this implementation.

### 4.3 Compliance and certification

The project does not establish FIPS 140 validation or certification of its cryptographic modules.

The use of standardized algorithm families does not automatically make the complete application, its dependencies or its deployment environment certified.

### 4.4 Hybrid signatures

The current benchmark evaluates individual signature algorithms.

A combined classical and post-quantum signature scheme, such as Ed25519 plus ML-DSA, has not been evaluated as a complete hybrid transaction-verification workflow.

Its additional signature size, verification cost and protocol implications remain future work.

## 5. Distributed Execution and Fault-Tolerance Limitations

### 5.1 Tested fault scenarios

Fault-injection experiments include selected worker-crash, dropped-request and network-partition scenarios. The final physical two-laptop evaluation specifically tested controlled worker-crash and network-partition scenarios using four workers across two laptops.

The tests demonstrate recovery and correct final verdicts for the specific scenarios and configurations executed.

They do not cover every possible failure sequence, timing condition, simultaneous infrastructure failure or malicious-worker behaviour.

### 5.2 Exactly-once execution

The framework uses retry and idempotency-related mechanisms, including first-verdict-wins result handling.

However, the experiments do not establish formal exactly-once execution.

A correct final transaction verdict does not prove that the corresponding task was executed only once. Duplicate execution, retries and result aggregation must be considered separately.

### 5.3 Byzantine fault tolerance

The current system does not implement or demonstrate a formal Byzantine fault-tolerant protocol.

It does not establish protection against malicious workers that deliberately return fabricated, inconsistent or strategically manipulated results.

The tested failure scenarios primarily evaluate availability and recovery behaviour rather than arbitrary malicious-worker behaviour.

### 5.4 Recovery and persistence

The current experiments do not establish production-grade recovery across arbitrary coordinator restarts, persistent-state corruption or simultaneous infrastructure failures.

Durable coordination, replicated state and comprehensive recovery testing remain necessary for a production deployment.

## 6. Benchmarking Limitations

### 6.1 Limited workload sizes

The current six-algorithm benchmark evaluates 1,000- and 5,000-transaction workloads.

It does not establish behaviour under every workload size or sustained production traffic pattern.

Larger workloads and long-duration stress tests remain necessary.

### 6.2 Limited repetitions

Each algorithm/configuration combination was measured three times.

The reported median values provide an initial comparison, but three repetitions are insufficient for a comprehensive statistical characterization.

Future evaluation should include:

- More independent repetitions.
- Confidence intervals.
- Effect sizes.
- Variability analysis.
- Statistical comparison across configurations.

### 6.3 Hardware dependence

The results depend on the processor, memory, operating system, Python runtime, library versions and local machine load.

The current report does not establish that the same algorithm rankings or throughput values will hold on other hardware.

### 6.4 Communication and transport overhead

The distributed pipeline introduces HTTP, serialization, scheduling, queueing and result-aggregation overhead.

The original benchmark suites measured communication overhead in a localhost environment. The final two-laptop evaluation additionally measured the complete distributed workflow over a local network.

These measurements are specific to the tested deployment and network conditions. They do not characterize geographically distributed communication, controlled network impairment or all possible bandwidth and latency conditions.

### 6.5 Worker heterogeneity

The evaluation includes workers across two physical laptops, rather than only workers on one host.

However, it does not systematically characterize or compare a broad range of processor capacities, memory limits, cryptographic acceleration capabilities or network characteristics.

The scheduling results therefore do not establish a generally optimal policy for heterogeneous clusters. Larger and more diverse worker deployments remain future work.

### 6.6 Statistical interpretation

The current report presents measured medians and generated performance graphs.

It does not claim statistically significant performance differences between algorithms or worker configurations.

Confidence intervals, effect sizes and more extensive variability analysis are still required.

## 7. Scope of Automated Testing

The latest verified automated test execution reported 162 passing tests across unit, integration, security, distributed and fault-tolerance testing.

These tests provide evidence for the implemented functionality and the tested failure cases.

They do not constitute:

- A formal proof of system correctness.
- A complete cryptographic security audit.
- A production penetration test.
- A formal distributed-systems verification.
- A guarantee against all possible failure conditions.

## 8. Future Work

The following work would address important limitations:

1. Expand the physical deployment beyond two laptops and evaluate larger worker clusters.
2. Record and compare hardware specifications and network characteristics across a broader range of machines.
3. Repeat benchmarks across additional physical deployment configurations and controlled network conditions.
4. Evaluate heterogeneous worker capacities and network conditions.
5. Integrate the verification stage with an Agave or Firedancer validator prototype.
6. Evaluate native Solana transaction serialization and size constraints.
7. Investigate hybrid Ed25519 and post-quantum signatures.
8. Add mutual TLS and stronger production credential management.
9. Evaluate durable coordinator state and high-availability designs.
10. Expand statistical evaluation using confidence intervals and effect sizes.
11. Investigate Byzantine worker behaviour and stronger fault-tolerance guarantees.
12. Evaluate additional post-quantum algorithms, including SLH-DSA.

## 9. Conclusion

The current framework demonstrates six-algorithm integration, coordinator-worker verification, automated testing, benchmark execution and recovery under selected fault-injection scenarios.

The original 1,000- and 5,000-transaction localhost benchmark suites provide reproducible measurements for their tested single-host environment. The final evaluation additionally demonstrates a two-laptop, four-worker deployment, including six-algorithm throughput measurements, scheduling-policy comparisons and controlled crash and network-partition recovery experiments.

These results do not establish large-scale cluster scalability, production Solana validator performance, formal exactly-once execution or Byzantine fault tolerance.

The prototype should therefore be treated as an experimental research implementation. Larger physical deployments, native validator integration, security hardening, broader statistical evaluation and stronger distributed fault-tolerance guarantees are required before production use.
