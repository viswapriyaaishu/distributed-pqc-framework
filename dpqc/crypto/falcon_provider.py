"""Falcon-512 and Falcon-1024 adapters for the DPQC provider interface.

Uses falcon-python, a PQClean-based Falcon implementation.
This is not a claim of FIPS 206 / final FN-DSA compliance.
"""
from __future__ import annotations

from .base import CryptoProvider, MalformedInputError


FALCON_SIZES = {
    # (public key, secret key, maximum signature size)
    "Falcon-512": (897, 1281, 752),
    "Falcon-1024": (1793, 2305, 1462),
}


class FalconProvider(CryptoProvider):
    standard = "Falcon (PQClean reference implementation; pre-FN-DSA)"

    def __init__(self, name: str):
        if name not in FALCON_SIZES:
            raise ValueError(f"unsupported Falcon parameter set: {name}")

        from falcon_python import Falcon512, Falcon1024

        self.name = name
        self._falcon = {
            "Falcon-512": Falcon512,
            "Falcon-1024": Falcon1024,
        }[name]

        self._pk, self._sk, self._sig = FALCON_SIZES[name]

    def generate_keypair(self) -> tuple[bytes, bytes]:
        try:
            public_key, secret_key = self._falcon.generate_keypair()
            return bytes(public_key), bytes(secret_key)
        except Exception as exc:
            raise MalformedInputError(
                f"{self.name} key generation failed: {exc}"
            ) from exc

    def sign(self, message: bytes, secret_key: bytes) -> bytes:
        if not isinstance(message, bytes):
            raise MalformedInputError("message must be bytes")

        if not isinstance(secret_key, bytes) or len(secret_key) != self._sk:
            raise MalformedInputError("invalid secret key length")

        try:
            signature = self._falcon.detached_sign(secret_key, message)
            signature = bytes(signature)

            if not signature or len(signature) > self._sig:
                raise MalformedInputError(
                    f"{self.name} produced an invalid signature length"
                )

            return signature

        except MalformedInputError:
            raise
        except Exception as exc:
            raise MalformedInputError(
                f"{self.name} signing failed: {exc}"
            ) from exc

    def verify(
        self,
        message: bytes,
        signature: bytes,
        public_key: bytes,
    ) -> bool:
        if not isinstance(public_key, bytes) or len(public_key) != self._pk:
            raise MalformedInputError("invalid public key length")

        if not isinstance(message, bytes):
            raise MalformedInputError("message must be bytes")

        if not isinstance(signature, bytes):
            return False

        # Falcon signatures are variable-length compressed values.
        # Reject empty or oversized signatures, but do not require an
        # exact signature length.
        if not signature or len(signature) > self._sig:
            return False

        try:
            result = self._falcon.verify_detached_sign(
                signature, message, public_key
            )
            return result is True
        except Exception:
            # Invalid signatures are verification rejections.
            return False

    def get_public_key_size(self) -> int:
        return self._pk

    def get_secret_key_size(self) -> int:
        return self._sk

    def get_signature_size(self) -> int:
        # Maximum supported signature size, not a fixed generated length.
        return self._sig
