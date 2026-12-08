"""Explicit wire encodings.

* Binary values (public key, message, signature) travel as standard Base64
  (RFC 4648 section 4, with padding), decoded STRICTLY (validate=True).
* Transaction descriptions are canonical JSON: UTF-8, sorted keys, no
  whitespace - the exact Phase 1 ``canonical_transaction`` rule.
* HTTP bodies are compact JSON.
"""
from __future__ import annotations

import base64
import binascii
import json
from typing import Any


class DecodeError(ValueError):
    pass


def b64e(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def b64d(text: str) -> bytes:
    if not isinstance(text, str):
        raise DecodeError("base64 field must be a string")
    try:
        return base64.b64decode(text.encode("ascii"), validate=True)
    except (binascii.Error, UnicodeEncodeError) as exc:
        raise DecodeError(f"invalid base64: {exc}") from exc


def canonical_json(obj: Any) -> bytes:
    """Deterministic serialization. Identical to Phase 1 canonical_transaction."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("utf-8")


def dumps_body(obj: Any) -> bytes:
    return json.dumps(obj, separators=(",", ":")).encode("utf-8")
