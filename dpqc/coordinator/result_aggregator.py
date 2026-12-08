"""Aggregates final job outcomes into the experiment summary. Counts each
job_id exactly once (the JobManager guarantees a single terminal state)."""
from __future__ import annotations

from ..benchmark.metrics import latency_stats
from .job_manager import COMPLETED, FAILED, JobManager


def aggregate(jm: JobManager) -> dict:
    acc = rej = err = failed = 0
    correct_valid = correct_invalid = mismatches = 0
    exp_valid = exp_invalid = 0
    crypto_ms, service_ms = [], []
    mismatch_examples = []
    recovered = 0
    for j in jm.jobs.values():
        if j.expected_valid:
            exp_valid += 1
        else:
            exp_invalid += 1
        if j.state == FAILED:
            failed += 1
            continue
        if j.state != COMPLETED:
            continue
        if j.status == "ACCEPTED":
            acc += 1
        elif j.status == "REJECTED":
            rej += 1
        else:
            err += 1
        if j.status in ("ACCEPTED", "REJECTED"):
            crypto_ms.append(j.verify_ns / 1e6)
            service_ms.append(j.service_ns / 1e6)
            ok = (j.status == "ACCEPTED") == j.expected_valid
            if ok and j.expected_valid:
                correct_valid += 1
            elif ok:
                correct_invalid += 1
            else:
                mismatches += 1
                if len(mismatch_examples) < 5:
                    mismatch_examples.append(j.job_id)
        if j.recovered:
            recovered += 1
    return {
        "total_submitted": len(jm.jobs), "verified": acc + rej, "accepted": acc, "rejected": rej,
        "verification_errors": err, "failed_jobs": failed,
        "expected_valid": exp_valid, "expected_invalid": exp_invalid,
        "correct_valid_accepted": correct_valid, "correct_invalid_rejected": correct_invalid,
        "verdict_mismatches": mismatches, "mismatch_examples": mismatch_examples,
        "recovered_jobs": recovered, "reassigned_jobs": len(jm.reassigned_job_ids),
        "retry_attempts": jm.retry_attempts, "duplicates_ignored": jm.duplicates_ignored,
        "late_results_accepted": jm.late_results_accepted,
        "crypto_latency_ms": latency_stats(crypto_ms),
        "service_latency_ms": latency_stats(service_ms),
    }
