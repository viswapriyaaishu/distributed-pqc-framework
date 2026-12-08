"""Ed25519 (RFC 8032) via the `cryptography` package - the Phase 1 library."""
from __future__ import annotations

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

from .base import CryptoProvider, MalformedInputError


class Ed25519Provider(CryptoProvider):
    name = "Ed25519"
    standard = "RFC 8032"

    def generate_keypair(self) -> tuple[bytes, bytes]:
        private = Ed25519PrivateKey.generate()
        sk = private.private_bytes(
            serialization.Encoding.Raw,
            serialization.PrivateFormat.Raw,
            serialization.NoEncryption(),
        )
        pk = private.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw
        )
        return pk, sk

    def sign(self, message: bytes, secret_key: bytes) -> bytes:
        try:
            return Ed25519PrivateKey.from_private_bytes(secret_key).sign(message)
        except ValueError as exc:
            raise MalformedInputError(f"invalid Ed25519 secret key: {exc}") from exc

    def verify(self, message: bytes, signature: bytes, public_key: bytes) -> bool:
        if len(public_key) != 32:
            raise MalformedInputError("invalid public key length")
        try:
            key = Ed25519PublicKey.from_public_bytes(public_key)
        except ValueError as exc:
            raise MalformedInputError(f"invalid Ed25519 public key: {exc}") from exc
        try:
            key.verify(signature, message)
            return True
        except InvalidSignature:
            return False

    def get_public_key_size(self) -> int:
        return 32

    def get_secret_key_size(self) -> int:
        return 32

    def get_signature_size(self) -> int:
        return 64
