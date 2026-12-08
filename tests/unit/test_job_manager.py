import pytest

from dpqc.coordinator.job_manager import COMPLETED, FAILED, IN_FLIGHT, PENDING, Job, JobManager
from dpqc.coordinator.result_aggregator import aggregate

pytestmark = pytest.mark.unit


def jobs(n, valid=True):
    return [Job(f"j{i}", i, f"t{i}", "Ed25519", valid, {"job_id": f"j{i}"}) for i in range(n)]


def test_lifecycle_complete():
    jm = JobManager()
    jm.add_jobs(jobs(3))
    b = jm.next_batch(2)
    assert [j.job_id for j in b] == ["j0", "j1"]
    jm.mark_in_flight(b, "w1")
    assert all(j.state == IN_FLIGHT and j.attempts == 1 for j in b)
    assert jm.complete("j0", "w1", "ACCEPTED", None, 100, 5)
    assert jm.jobs["j0"].state == COMPLETED and not jm.jobs["j0"].recovered


def test_duplicate_result_not_counted_twice():
    jm = JobManager()
    jm.add_jobs(jobs(1))
    jm.mark_in_flight(jm.next_batch(1), "w1")
    assert jm.complete("j0", "w1", "ACCEPTED", None, 1) is True
    assert jm.complete("j0", "w2", "REJECTED", "x", 1) is False          # second verdict ignored
    assert jm.jobs["j0"].status == "ACCEPTED" and jm.duplicates_ignored == 1
    s = aggregate(jm)
    assert s["accepted"] == 1 and s["rejected"] == 0 and s["verified"] == 1


def test_retry_bounded_and_recovery_flag():
    jm = JobManager(max_attempts=3)
    jm.add_jobs(jobs(1))
    for attempt in range(1, 4):
        jm.mark_in_flight(jm.next_batch(1) or [], f"w{attempt}")
        rq, failed = jm.fail_batch([jm.jobs["j0"]], f"w{attempt}", "connection_error")
        assert (len(rq), len(failed)) == ((1, 0) if attempt < 3 else (0, 1))
    assert jm.jobs["j0"].state == FAILED and jm.jobs["j0"].attempts == 3
    assert jm.next_batch(5) == []


def test_recovered_job_after_retry():
    jm = JobManager()
    jm.add_jobs(jobs(1))
    jm.mark_in_flight(jm.next_batch(1), "w1")
    jm.fail_batch([jm.jobs["j0"]], "w1", "network_timeout")
    b = jm.next_batch(1, worker_id="w1")
    assert b == []                                   # prefers a different worker
    b = jm.next_batch(1, worker_id="w2")
    jm.mark_in_flight(b, "w2")
    jm.complete("j0", "w2", "ACCEPTED", None, 1)
    j = jm.jobs["j0"]
    assert j.recovered and j.attempts == 2 and aggregate(jm)["recovered_jobs"] == 1


def test_late_result_after_requeue_is_accepted_once_and_retry_result_ignored():
    jm = JobManager()
    jm.add_jobs(jobs(1))
    jm.mark_in_flight(jm.next_batch(1), "w1")
    jm.fail_batch([jm.jobs["j0"]], "w1", "network_timeout")          # requeued as PENDING
    assert jm.complete("j0", "w1", "ACCEPTED", None, 1) is True       # slow original answers anyway
    assert jm.late_results_accepted == 1
    assert jm.next_batch(1) == []                                     # no longer dispatched
    assert jm.complete("j0", "w2", "ACCEPTED", None, 1) is False
    assert aggregate(jm)["verified"] == 1


def test_non_retryable_failure_is_permanent():
    jm = JobManager()
    jm.add_jobs(jobs(1))
    jm.mark_in_flight(jm.next_batch(1), "w1")
    rq, failed = jm.fail_batch([jm.jobs["j0"]], "w1", "x", retryable=False)
    assert failed and not rq


def test_fail_pending_and_all_done():
    jm = JobManager()
    jm.add_jobs(jobs(3))
    assert not jm.all_done()
    jm.fail_pending("no_available_workers")
    assert jm.all_done() and aggregate(jm)["failed_jobs"] == 3


def test_duplicate_job_id_rejected_on_add():
    jm = JobManager()
    jm.add_jobs(jobs(1))
    with pytest.raises(ValueError):
        jm.add_jobs(jobs(1))


def test_unknown_job_result_ignored():
    jm = JobManager()
    assert jm.complete("nope", "w", "ACCEPTED", None, 1) is False


def test_aggregation_separates_rejections_from_failures_and_errors():
    jm = JobManager()
    js = jobs(4)
    js[1].expected_valid = js[2].expected_valid = False
    jm.add_jobs(js)
    jm.mark_in_flight(jm.next_batch(4), "w")
    jm.complete("j0", "w", "ACCEPTED", None, 10, 20)
    jm.complete("j1", "w", "REJECTED", "signature_invalid", 10, 20)      # correct rejection
    jm.complete("j2", "w", "ACCEPTED", None, 10, 20)                     # WRONG: invalid accepted
    jm.fail_batch([jm.jobs["j3"]], "w", "x", retryable=False)
    s = aggregate(jm)
    assert (s["accepted"], s["rejected"], s["failed_jobs"], s["verdict_mismatches"]) == (2, 1, 1, 1)
    assert s["correct_invalid_rejected"] == 1 and s["correct_valid_accepted"] == 1
