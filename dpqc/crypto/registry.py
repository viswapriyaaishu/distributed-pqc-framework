"""Algorithm registry: identifier -> provider (singletons)."""
from __future__ import annotations

from .base import CryptoProvider, UnknownAlgorithmError
from .ed25519_provider import Ed25519Provider
from .mldsa_provider import MLDSAProvider
from .falcon_provider import FalconProvider

ALGORITHMS = (
    "Ed25519",
    "ML-DSA-44",
    "ML-DSA-65",
    "ML-DSA-87",
    "Falcon-512",
    "Falcon-1024",
)

_CACHE: dict[str, CryptoProvider] = {}


def get_provider(name: str) -> CryptoProvider:
    if not isinstance(name, str) or name not in ALGORITHMS:
        raise UnknownAlgorithmError(f"unknown algorithm identifier: {name!r}")

    if name not in _CACHE:
        if name == "Ed25519":
            _CACHE[name] = Ed25519Provider()
        elif name.startswith("ML-DSA-"):
            _CACHE[name] = MLDSAProvider(name)
        else:
            _CACHE[name] = FalconProvider(name)

    return _CACHE[name]


def list_algorithms() -> list[str]:
    return list(ALGORITHMS)
