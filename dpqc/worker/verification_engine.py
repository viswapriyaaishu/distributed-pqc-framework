"""Genuine cryptographic verification of one job.

This SAME function is used by the worker service and by the local sequential
baseline, so the two paths perform identical work (base64 decode + verify).
A job is ACCEPTED only if the library confirms the signature. Anything else is
REJECTED (cryptographic) or ERROR (unusable input) - never ACCEPTED.
"""
from __future__ import annotations

import time
from typing import Mapping

from ..crypto import MalformedInputError, UnknownAlgorithmError, get_provider
from ..distributed.protocol import VERDICT_ACCEPTED, VERDICT_ERROR, VERDICT_REJECTED
from ..distributed.serialization import DecodeError, b64d


def verify_job(job: Mapping[str, str]) -> dict:
    """job: mapping with job_id, tx_id, algorithm, public_key_b64, message_b64, signature_b64."""
    out = {"job_id": str(job.get("job_id", "")), "tx_id": str(job.get("tx_id", "")), "status": VERDICT_ERROR,
           "reason": None, "verify_ns": 0, "duplicate": False}
    try:
        provider = get_provider(job["algorithm"])
        pk = b64d(job["public_key_b64"])
        msg = b64d(job["message_b64"])
        sig = b64d(job["signature_b64"])
    except KeyError:
        out["reason"] = "missing_field"
        return out
    except UnknownAlgorithmError:
        out["reason"] = "unknown_algorithm"
        return out
    except DecodeError:
        out["reason"] = "malformed_base64"
        return out
    except Exception:  # defensive: never crash the worker
        out["reason"] = "internal_error"
        return out
    t0 = time.perf_counter_ns()
    try:
        ok = provider.verify(msg, sig, pk)
        out["verify_ns"] = time.perf_counter_ns() - t0
        out["status"] = VERDICT_ACCEPTED if ok else VERDICT_REJECTED
        out["reason"] = None if ok else "signature_invalid"
    except MalformedInputError as exc:
        out["verify_ns"] = time.perf_counter_ns() - t0
        out["status"] = VERDICT_ERROR
        out["reason"] = f"malformed_input: {exc}"
    except Exception as exc:  # never let a library error crash the worker
        out["verify_ns"] = time.perf_counter_ns() - t0
        out["status"] = VERDICT_ERROR
        out["reason"] = f"internal_error: {type(exc).__name__}"
    return out


def verify_batch(jobs: list[dict]) -> list[dict]:
    """Executed inside the verification executor (thread or process)."""
    return [verify_job(j) for j in jobs]


def warm_up() -> None:
    """Initializer for process pools: import and exercise every provider once."""
    from ..crypto import ALGORITHMS
    for name in ALGORITHMS:
        p = get_provider(name)
        pk, sk = p.generate_keypair()
        p.verify(b"warm", p.sign(b"warm", sk), pk)


def calibrate(duration_per_alg_s: float = 0.15) -> dict[str, float]:
    """Measure single-core verifies/second per algorithm (capability advert)."""
    from ..crypto import ALGORITHMS
    from ..distributed.serialization import b64e
    rates = {}
    for name in ALGORITHMS:
        p = get_provider(name)
        pk, sk = p.generate_keypair()
        msg = b"calibration-message"
        job = {"job_id": "c", "tx_id": "c", "algorithm": name, "public_key_b64": b64e(pk),
               "message_b64": b64e(msg), "signature_b64": b64e(p.sign(msg, sk))}
        n, t0 = 0, time.perf_counter()
        while time.perf_counter() - t0 < duration_per_alg_s:
            verify_job(job)
            n += 1
        rates[name] = round(n / (time.perf_counter() - t0), 1)
    return rates
