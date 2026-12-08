"""Abstract signature-provider interface used by every other layer."""
from __future__ import annotations

from abc import ABC, abstractmethod


class CryptoError(Exception):
    """Base class for crypto-layer errors."""


class UnknownAlgorithmError(CryptoError):
    """Algorithm identifier is not registered."""


class MalformedInputError(CryptoError):
    """Key/signature/message is structurally unusable (not a verdict on validity)."""


class CryptoProvider(ABC):
    """One signature scheme. ``verify`` returns False for any cryptographic
    rejection and raises MalformedInputError only for structurally unusable
    input (e.g. a public key of the wrong length)."""

    name: str
    standard: str

    @abstractmethod
    def generate_keypair(self) -> tuple[bytes, bytes]:
        """Return (public_key, secret_key) as raw bytes."""

    @abstractmethod
    def sign(self, message: bytes, secret_key: bytes) -> bytes: ...

    @abstractmethod
    def verify(self, message: bytes, signature: bytes, public_key: bytes) -> bool: ...

    @abstractmethod
    def get_public_key_size(self) -> int: ...

    @abstractmethod
    def get_secret_key_size(self) -> int: ...

    @abstractmethod
    def get_signature_size(self) -> int: ...
