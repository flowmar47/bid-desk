"""Shared base model and canonical hashing for every contract type."""

import hashlib
import json

from pydantic import BaseModel, ConfigDict

GENESIS_HASH = "0" * 64


class Contract(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


def canonical_json(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str).encode()


def sha256_hex(data: bytes | str) -> str:
    return hashlib.sha256(data.encode() if isinstance(data, str) else data).hexdigest()
