"""Row-level helpers and status constants for persisted entities."""
EXP_PENDING, EXP_RUNNING, EXP_COMPLETED, EXP_FAILED = "PENDING", "RUNNING", "COMPLETED", "FAILED"

TABLE_COLUMNS = {
    "experiments": ["experiment_id", "name", "kind", "suite_id", "status", "algorithm", "workload_id",
                    "created_at", "started_at", "finished_at", "error"],
    "jobs": ["experiment_id", "job_id", "tx_id", "algorithm", "expected_valid", "state", "verdict", "reason",
             "attempts", "recovered", "worker_id", "verify_ns", "service_ns", "queue_wait_ns"],
    "batches": ["experiment_id", "batch_id", "worker_id", "n_jobs", "request_bytes", "response_bytes", "rtt_ns",
                "worker_handle_ns", "worker_queue_ns", "worker_verify_ns", "network_overhead_ns", "outcome",
                "failure_class", "sent_at_ns"],
    "failure_events": ["experiment_id", "ts", "kind", "worker_id", "detail"],
    "worker_registrations": ["worker_id", "host", "port", "registered_at", "reregistration"],
}
