"""Thin authenticated HTTP helpers (sync) used by CLIs, tests and the worker."""
from __future__ import annotations

import httpx

from .protocol import AUTH_HEADER


def auth_headers(token: str) -> dict[str, str]:
    return {AUTH_HEADER: token, "Content-Type": "application/json"}


def make_client(base_url: str, token: str, timeout: float = 10.0) -> httpx.Client:
    return httpx.Client(base_url=base_url.rstrip("/"), headers=auth_headers(token), timeout=timeout)


def make_async_client(timeout: float = 30.0, max_connections: int = 64) -> httpx.AsyncClient:
    limits = httpx.Limits(max_connections=max_connections, max_keepalive_connections=max_connections)
    return httpx.AsyncClient(timeout=timeout, limits=limits)
