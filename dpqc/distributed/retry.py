"""Bounded retry policy + failure classification.

Failure classes (see docs/SYSTEM_DESIGN.md):
  network_timeout  - request exceeded the deadline (worker may still be alive)
  connection_error - TCP connect/reset failure (worker likely down/unreachable)
  http_error       - worker answered with a non-2xx status
  worker_down      - coordinator declared the worker unavailable mid-request
  invalid_response - worker answered 2xx but body is not a valid response
"""
from __future__ import annotations

from dataclasses import dataclass

RETRYABLE = {"network_timeout", "connection_error", "http_error", "worker_down", "invalid_response"}


@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int = 3

    def can_retry(self, attempts_made: int, failure_class: str) -> bool:
        return failure_class in RETRYABLE and attempts_made < self.max_attempts


def classify_exception(exc: BaseException) -> str:
    import httpx

    if isinstance(exc, httpx.TimeoutException):
        return "network_timeout"
    if isinstance(exc, (httpx.ConnectError, httpx.RemoteProtocolError, httpx.ReadError,
                        httpx.WriteError, httpx.NetworkError)):
        return "connection_error"
    return "invalid_response"
