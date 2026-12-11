"""パスワードによる暗号化（scrypt + AES-GCM）。"""

import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

SALT_LEN = 16
NONCE_LEN = 12


class WrongPasswordError(Exception):
    """パスワードが違うか、データが壊れている。"""


def _key(password: str, salt: bytes) -> bytes:
    return Scrypt(salt=salt, length=32, n=2**16, r=8, p=1).derive(password.encode())


def encrypt(data: bytes, password: str, aad: bytes) -> bytes:
    salt, nonce = os.urandom(SALT_LEN), os.urandom(NONCE_LEN)
    return salt + nonce + AESGCM(_key(password, salt)).encrypt(nonce, data, aad)


def decrypt(blob: bytes, password: str, aad: bytes) -> bytes:
    salt, nonce = blob[:SALT_LEN], blob[SALT_LEN : SALT_LEN + NONCE_LEN]
    try:
        return AESGCM(_key(password, salt)).decrypt(nonce, blob[SALT_LEN + NONCE_LEN :], aad)
    except (InvalidTag, ValueError):
        raise WrongPasswordError("合言葉が違うか、対応表のファイルが壊れています") from None
