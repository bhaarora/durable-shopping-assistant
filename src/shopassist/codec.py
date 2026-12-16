"""Optional payload encryption for workflow history.

Shopper messages and preferences end up in Temporal event history. The raw
message is the Update's argument, so it is recorded before the workflow's own
redaction runs; clients should redact at the edge too (cli.py does). With
SHOPASSIST_PAYLOAD_KEY set (32 bytes, base64), the data of every payload is
encrypted with AES-GCM before it leaves the worker or client. Payload metadata,
workflow and update IDs, and failure messages are not encrypted.
"""

from __future__ import annotations

import base64
import dataclasses
import os
from collections.abc import Sequence

from temporalio.api.common.v1 import Payload
from temporalio.converter import DataConverter, PayloadCodec

ENCODING = b"binary/encrypted-aesgcm"


class AesGcmCodec(PayloadCodec):
    def __init__(self, key: bytes, key_id: str = "k1") -> None:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM

        if len(key) != 32:
            raise ValueError("payload key must be 32 bytes")
        self._aes = AESGCM(key)
        self._key_id = key_id

    async def encode(self, payloads: Sequence[Payload]) -> list[Payload]:
        out = []
        for p in payloads:
            nonce = os.urandom(12)
            data = nonce + self._aes.encrypt(nonce, p.SerializeToString(), None)
            out.append(Payload(metadata={"encoding": ENCODING, "key-id": self._key_id.encode()}, data=data))
        return out

    async def decode(self, payloads: Sequence[Payload]) -> list[Payload]:
        out = []
        for p in payloads:
            if p.metadata.get("encoding") != ENCODING:
                out.append(p)
                continue
            nonce, ct = p.data[:12], p.data[12:]
            inner = Payload()
            inner.ParseFromString(self._aes.decrypt(nonce, ct, None))
            out.append(inner)
        return out


def data_converter() -> DataConverter:
    """Pydantic payloads, plus encryption when a key is configured."""
    from temporalio.contrib.pydantic import pydantic_data_converter

    key_b64 = os.environ.get("SHOPASSIST_PAYLOAD_KEY")
    if not key_b64:
        return pydantic_data_converter
    return dataclasses.replace(pydantic_data_converter, payload_codec=AesGcmCodec(base64.b64decode(key_b64)))
