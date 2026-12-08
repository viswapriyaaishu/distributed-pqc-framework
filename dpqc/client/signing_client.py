"""Signing: holds a pool of key pairs. Secret keys exist ONLY in this object
(coordinator process memory) - they are never serialized into jobs, workload
files, the database or any network message."""
from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor

from ..crypto import get_provider


def _sign_chunk(args):
    algorithm, secret_keys, items = args
    p = get_provider(algorithm)
    return [p.sign(msg, secret_keys[signer]) for signer, msg in items]


class SigningClient:
    def __init__(self, algorithm: str, num_signers: int):
        self.algorithm = algorithm
        self.provider = get_provider(algorithm)
        self._keys = [self.provider.generate_keypair() for _ in range(num_signers)]

    @property
    def public_keys(self) -> list[bytes]:
        return [pk for pk, _ in self._keys]

    def sign(self, signer_index: int, message: bytes) -> bytes:
        return self.provider.sign(message, self._keys[signer_index][1])

    def sign_many(self, items: list[tuple[int, bytes]], processes: int = 1) -> list[bytes]:
        """items: [(signer_index, message)]. Parallel across local processes."""
        if processes <= 1 or len(items) < 64:
            return [self.sign(i, m) for i, m in items]
        secret_keys = [sk for _, sk in self._keys]
        size = (len(items) + processes - 1) // processes
        chunks = [(self.algorithm, secret_keys, items[i:i + size]) for i in range(0, len(items), size)]
        with ProcessPoolExecutor(max_workers=processes) as pool:
            out: list[bytes] = []
            for part in pool.map(_sign_chunk, chunks):
                out.extend(part)
        return out
