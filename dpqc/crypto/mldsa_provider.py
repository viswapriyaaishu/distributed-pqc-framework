"""ML-DSA (FIPS 204) via `pqcrypto.sign` - the exact Phase 1 library/API.

Phase 1 API (pqcrypto 1.0.0): ``keygen() -> (pk, sk)``, ``sign(sk, msg)``,
``verify(pk, msg, sig)`` which raises InvalidSignatureError on rejection.
The adapter converts that into a boolean and never implements lattice
arithmetic itself. Pure ML-DSA with the library's default (empty) context.
"""
from __future__ import annotations

from importlib import import_module

from .base import CryptoProvider, MalformedInputError

# FIPS 204 Table 2 sizes (bytes): (public key, secret key, signature)
FIPS204_SIZES = {
    "ML-DSA-44": (1312, 2560, 2420),
    "ML-DSA-65": (1952, 4032, 3309),
    "ML-DSA-87": (2592, 4896, 4627),
}
_MODULES = {"ML-DSA-44": "ml_dsa_44", "ML-DSA-65": "ml_dsa_65", "ML-DSA-87": "ml_dsa_87"}


class MLDSAProvider(CryptoProvider):
    standard = "NIST FIPS 204"

    def __init__(self, name: str):
        if name not in _MODULES:
            raise ValueError(f"unsupported ML-DSA parameter set {name}")
        self.name = name
        self._mod = import_module(f"pqcrypto.sign.{_MODULES[name]}")
        from pqcrypto import InvalidSignatureError  # imported lazily

        self._invalid = InvalidSignatureError
        self._pk, self._sk, self._sig = FIPS204_SIZES[name]

    def generate_keypair(self) -> tuple[bytes, bytes]:
        pk, sk = self._mod.keygen()
        return bytes(pk), bytes(sk)

    def sign(self, message: bytes, secret_key: bytes) -> bytes:
        try:
            return bytes(self._mod.sign(secret_key, message))
        except ValueError as exc:
            raise MalformedInputError(f"{self.name} sign failed: {exc}") from exc

    def verify(self, message: bytes, signature: bytes, public_key: bytes) -> bool:
        # Explicit length checks give a deterministic, library-independent
        # distinction between "structurally malformed" and "cryptographically bad".
        if len(public_key) != self._pk:
            raise MalformedInputError("invalid public key length")
        if len(signature) != self._sig:
            # A wrong-length signature can never be valid: cryptographic rejection.
            return False
        try:
            self._mod.verify(public_key, message, signature)
            return True
        except self._invalid:
            return False
        except ValueError as exc:
            raise MalformedInputError(f"{self.name} verify error: {exc}") from exc

    def get_public_key_size(self) -> int:
        return self._pk

    def get_secret_key_size(self) -> int:
        return self._sk

    def get_signature_size(self) -> int:
        return self._sig
