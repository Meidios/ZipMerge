"""Windows verification of P1363 ECDSA signatures via the system CNG provider."""

from __future__ import annotations

import ctypes as c
import hashlib
import re
import sys
from contextlib import contextmanager


@contextmanager
def public_key(blob: str):
    """Import a pinned BCRYPT_ECCPUBLIC_BLOB. Never open a signing key store."""
    if sys.platform != "win32" or not re.fullmatch(r"4543533120000000[0-9A-F]{128}", blob):
        raise ValueError("Invalid verification configuration")
    api = c.WinDLL("bcrypt.dll")
    provider, key = c.c_void_p(), c.c_void_p()
    if api.BCryptOpenAlgorithmProvider(c.byref(provider), "ECDSA_P256", None, 0):
        raise ValueError("CNG unavailable")
    try:
        raw = bytes.fromhex(blob)
        if api.BCryptImportKeyPair(provider, None, "ECCPUBLICBLOB", c.byref(key), raw, len(raw), 0):
            raise ValueError("Invalid verification key")
        try:
            yield api, key
        finally:
            api.BCryptDestroyKey(key)
    finally:
        api.BCryptCloseAlgorithmProvider(provider, 0)


def verify_p256(blob: str, message: bytes, signature: bytes) -> None:
    digest = hashlib.sha256(message).digest()
    with public_key(blob) as (api, key):
        if len(signature) != 64 or api.BCryptVerifySignature(
            key, None, digest, len(digest), signature, len(signature), 0
        ):
            raise ValueError("Invalid signature")
