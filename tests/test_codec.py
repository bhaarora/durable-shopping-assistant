import os

import pytest
from temporalio.api.common.v1 import Payload

from shopassist.codec import ENCODING, AesGcmCodec


@pytest.mark.asyncio
async def test_round_trip_and_ciphertext_only():
    codec = AesGcmCodec(os.urandom(32))
    plain = Payload(metadata={"encoding": b"json/plain"}, data=b'{"message": "phone for my son"}')
    enc = await codec.encode([plain])
    assert enc[0].metadata["encoding"] == ENCODING and b"son" not in enc[0].data
    assert (await codec.decode(enc))[0] == plain


@pytest.mark.asyncio
async def test_unencrypted_payloads_pass_through():
    codec = AesGcmCodec(os.urandom(32))
    p = Payload(metadata={"encoding": b"json/plain"}, data=b"1")
    assert (await codec.decode([p]))[0] == p


def test_rejects_short_keys():
    with pytest.raises(ValueError):
        AesGcmCodec(b"short")
