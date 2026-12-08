# Distributed PQC Framework — Fault Injection Test Report

**Project:** Post-Quantum Cryptography for Solana Transactions  
**Team:** MVY  
**Algorithm tested:** ML-DSA-44  
**Date:** 8 December 2026  
**Environment:** Windows 11, localhost multi-process deployment  
**Coordinator:** 127.0.0.1:8000  
**Workers:** worker-1, worker-2, worker-3  
**Scheduling policy:** least_outstanding  

## 1. Test Configuration

| Parameter | Value |
|---|---|
| Algorithm | ML-DSA-44 |
| Transactions | 1,000 |
| Invalid transaction percentage | 5% |
| Random seed | 12345 |
| Number of signers | 16 |
| Batch size | 10 |
| Workers | 3 |
| Repeats | 1 |
| Fault injection | Enabled |
| Timeout | 60 seconds |

## 2. Benchmark Results

| Fault scenario | Baseline duration (s) | Normal distributed duration (s) | Fault duration (s) | Fault throughput (TPS) |
|---|---:|---:|---:|---:|
| Crash | 0.204 | 0.569 | 0.859 | 1164 |
| DROP | 0.204 | 0.565 | 0.893 | 1120 |
| Partition | 0.141 | 0.407 | 0.666 | 1502 |

All three fault runs reported:
- Verdict mismatches: 0
- Failed jobs: 0

## 3. Experiment Identifiers

| Scenario | Experiment ID |
|---|---|
| Crash | exp-20261208-091926-3f8dc4 |
| DROP | exp-20261208-092440-6f9bb3 |
| Partition | exp-20261208-093039-ac7eac |

## 4. Crash Fault Injection

**Fault mode:** crash

Evidence:
- Worker-1 had fault injection enabled.
- The coordinator accepted the fault request with HTTP 200.
- Worker-1 process terminated and returned to the PowerShell prompt.
- Coordinator marked worker-1 UNAVAILABLE with reason dispatch_failures.
- Workers 2 and 3 remained ACTIVE.
- One recorded crash-recovery event showed 10 jobs requeued for another attempt. The exported per-job records show 30 jobs retried and recovered across the complete crash experiment.
- The experiment reported zero failed jobs and zero verdict mismatches.

## 5. DROP Fault Injection

**Fault mode:** drop

Recorded fault event:
- Worker: worker-1
- Trigger: 280 completed jobs
- Fault request response: HTTP 200

Recorded recovery events:
- Three batch failures were recorded.
- Each affected batch contained 10 jobs.
- Each batch had 10 jobs requeued and 0 failed.
- Job reassignment events were recorded.
- Coordinator recorded worker-1 as unavailable due to dispatch failures.
- All three workers were subsequently observed ACTIVE.
- Outstanding jobs were 0 for all workers.

## 6. Network Partition Fault Injection

**Fault mode:** partition

Recorded fault event:
- Worker: worker-1
- Trigger: 270 completed jobs
- Fault request response: HTTP 200

Recorded recovery events:
- Two batch failures were recorded.
- Each affected batch contained 10 jobs.
- Each batch had 10 jobs requeued and 0 failed.
- Job reassignment events were recorded.
- Coordinator recorded worker-1 as unavailable due to dispatch failures.
- Worker-1 was recorded as UNAVAILABLE during the test. Post-test recovery of all workers was not independently verified.

## 7. Overall Observations

1. Fault injection was exercised for crash, DROP, and partition scenarios.
2. The coordinator recorded dispatch failures and worker availability changes.
3. The coordinator recorded job reassignment events for affected batches.
4. All three fault experiments completed without reported verdict mismatches or failed jobs.
5. Worker availability was restored after the crash test by restarting worker-1.
6. DROP and partition tests showed that affected batches were requeued rather than immediately marked failed.

## 8. Limitations and Interpretation

- All experiments were conducted using multiple worker processes on one machine. This is a localhost multi-process deployment, not a multi-machine distributed deployment.
- The baseline measures local verification, while distributed execution includes dispatch, HTTP, queueing, and coordination overhead.
- The reported throughput and durations are specific to this test environment.
- These experiments demonstrate fault injection, dispatch-failure detection, and job reassignment.
- The current evidence does not independently establish exactly-once execution, absence of duplicate execution, or recovery under real multi-machine network partitions.
- The tests used one repetition per fault scenario; repeated trials are required for stronger statistical conclusions.
- Per-job final accounting was verified: all 1,000 jobs completed in each scenario, with 30 recovered jobs in crash, 30 in DROP, and 20 in partition. This does not prove exactly-once execution.

## 9. Conclusion

The distributed PQC verification framework was evaluated under crash, DROP, and partition fault-injection scenarios using ML-DSA-44 and a workload of 1,000 transactions.

The coordinator recorded fault events, dispatch failures, and job reassignment activity. All three benchmark runs reported zero verdict mismatches and zero failed jobs.

These results provide experimental evidence of the framework's fault-detection and job-reassignment mechanisms in a localhost multi-process environment.

## 10. Per-Job Fault-Recovery Verification

The exported all_jobs.csv records were inspected for each genuine
fault-injection experiment.

| Metric | Crash | Drop | Partition |
|---|---:|---:|---:|
| Total jobs | 1000 | 1000 | 1000 |
| Unique job IDs | 1000 | 1000 | 1000 |
| Completed jobs | 1000 | 1000 | 1000 |
| Failed jobs | 0 | 0 | 0 |
| Other states | 0 | 0 | 0 |
| Retried jobs | 30 | 30 | 20 |
| Recovered jobs | 30 | 30 | 20 |
| Total attempts | 1030 | 1030 | 1020 |

All three experiments reached 100% job completion in the exported
records. Retry and recovery fields provide evidence of successful
job recovery after injected failures.

This validates job-level completion and recovery, but does not by
itself establish exactly-once execution or eliminate duplicate
processing.




## 11. Per-Experiment Verdict Validation

The exported job records were filtered by their exact experiment IDs to avoid counting unrelated experiments.

| Scenario | Experiment ID | Total Jobs | Correct Verdicts | Incorrect Verdicts |
|---|---|---:|---:|---:|
| Crash | exp-20261208-091926-3f8dc4 | 1000 | 1000 | 0 |
| Drop | exp-20261208-092440-6f9bb3 | 1000 | 1000 | 0 |
| Partition | exp-20261208-093039-ac7eac | 1000 | 1000 | 0 |

- Total jobs validated: 3,000.
- Correct final verdicts: 3,000.
- Incorrect final verdicts: 0.
- Valid transactions were classified as ACCEPTED.
- Invalid transactions were classified as REJECTED.

This verifies final verdict correctness for the exported jobs. It does not establish exactly-once execution or rule out duplicate processing.


## 12. Final Physical Two-Laptop Fault-Injection Evaluation

This section records the final physical fault-injection experiments
completed on 9 December 2026. These experiments are separate from
the historical localhost experiments in Sections 1–11.

### 12.1 Physical deployment configuration

- Laptop A hosted the coordinator and three worker processes.
- Laptop B hosted one additional worker process.
- Four worker processes participated across two Windows 11 laptops.
- Algorithm: Ed25519.
- Jobs per experiment: 5,000.
- Invalid signatures: 5%.
- Batch size: 10.

### 12.2 Physical experiment results

| Metric | Network partition | Worker crash |
|---|---:|---:|
| Experiment ID | exp-20261209-113627-4efbfa | exp-20261209-114516-0f5d2f |
| Jobs submitted | 5,000 | 5,000 |
| Jobs verified | 5,000 | 5,000 |
| Accepted signatures | 4,750 | 4,750 |
| Rejected signatures | 250 | 250 |
| Recovered jobs | 30 | 30 |
| Verdict mismatches | 0 | 0 |
| Permanently failed jobs | 0 | 0 |
| Worker failures detected | 1 | 1 |
| Failed batches | 3 | 3 |
| Duplicate completions ignored | 0 | 0 |
| Framework-reported recovery time | 0.075264 s | 2.070177 s |

### 12.3 Worker contribution

| Worker | Network partition jobs | Worker crash jobs |
|---|---:|---:|
| A9001 | 370 | 430 |
| A9002 | 1,700 | 1,690 |
| A9003 | 1,680 | 1,590 |
| B9001 | 1,250 | 1,290 |
| Total | 5,000 | 5,000 |

During the worker-crash experiment, worker A9001 crashed after
completing 1,250 jobs. The coordinator detected the failure and
reassigned affected work.

### 12.4 Interpretation and limitations

Both physical experiments completed all 5,000 jobs with zero
verdict mismatches and zero permanently failed jobs. Each recorded
30 recovered jobs.

The framework-reported recovery-time values are not measurements
of the complete worker outage duration.

These experiments provide evidence of controlled crash and
network-partition recovery across two physical laptops. They do not
establish Byzantine fault tolerance, exactly-once execution, or
production-grade availability.

The historical localhost experiments in Sections 1–11 and the
physical experiments in this section must be interpreted as
separate evaluation environments.

