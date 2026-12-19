"""Library primitives only: scrypt (KDF) + AES-256-GCM (AEAD). No home-made crypto."""
from __future__ import annotations

import base64
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

NONCE_LEN = 12
_CHECK, _CHECK_AAD = b"tgvault-key-check", b"tgv1:check"


class WrongPassphrase(Exception):
    pass


def b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode()


def b64d(text: str) -> bytes:
    return base64.urlsafe_b64decode(text.encode())


def seal(key: bytes, plaintext: bytes, aad: bytes) -> bytes:
    """nonce(12) || ciphertext || tag(16), with a fresh random nonce every call."""
    nonce = os.urandom(NONCE_LEN)
    return nonce + AESGCM(key).encrypt(nonce, plaintext, aad)


def open_sealed(key: bytes, blob: bytes, aad: bytes) -> bytes:
    """Raises InvalidTag if the key, the AAD or even one bit of the blob is wrong."""
    return AESGCM(key).decrypt(blob[:NONCE_LEN], blob[NONCE_LEN:], aad)


def chunk_aad(fid: str, idx: int) -> bytes:
    # Binds each ciphertext to its file and position: swapped or reordered chunks fail to open.
    return f"tgv1:chunk:{fid}:{idx}".encode()


def derive_key(passphrase: str, header: dict) -> bytes:
    kdf = Scrypt(salt=b64d(header["salt"]), length=32, n=header["n"], r=header["r"], p=header["p"])
    return kdf.derive(passphrase.encode())


def new_header(passphrase: str, n: int = 2**17) -> tuple[dict, bytes]:
    """KDF params + salt + key check. Not secret: it is stored in the channel."""
    header = {"kdf": "scrypt", "n": n, "r": 8, "p": 1, "salt": b64e(os.urandom(16))}
    key = derive_key(passphrase, header)
    header["check"] = b64e(seal(key, _CHECK, _CHECK_AAD))
    return header, key


def unlock(passphrase: str, header: dict) -> bytes:
    key = derive_key(passphrase, header)
    try:
        open_sealed(key, b64d(header["check"]), _CHECK_AAD)
    except InvalidTag:
        raise WrongPassphrase("wrong passphrase") from None
    return key
