# Encryption of stored secrets (cluster credentials) and password hashing.

import base64
import hashlib
import hmac
import logging
import os
from typing import Optional

import bcrypt
from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from config import SECRET_KEY

logger = logging.getLogger(__name__)

ENC_PREFIX = "enc:v1:"


def _fernet() -> Fernet:
    """Derive a Fernet key from ELMO_SECRET_KEY."""
    key = HKDF(
        algorithm=hashes.SHA256(), length=32, salt=None, info=b"elmo-cluster-credentials"
    ).derive(SECRET_KEY.encode())
    return Fernet(base64.urlsafe_b64encode(key))


_FERNET = _fernet()


def is_encrypted(value: Optional[str]) -> bool:
    return bool(value) and value.startswith(ENC_PREFIX)


def encrypt(value: Optional[str]) -> Optional[str]:
    """Encrypt a secret for storage. None/empty and already encrypted values are returned as is."""
    if not value or is_encrypted(value):
        return value
    return ENC_PREFIX + _FERNET.encrypt(value.encode()).decode()


def decrypt(value: Optional[str]) -> Optional[str]:
    """Decrypt a stored secret. Plain (not yet encrypted) values are returned as is."""
    if not is_encrypted(value):
        return value
    try:
        return _FERNET.decrypt(value[len(ENC_PREFIX):].encode()).decode()
    except InvalidToken:
        logger.error("Could not decrypt a stored credential - was ELMO_SECRET_KEY changed?")
        return None


# --- Password hashing ---

def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


def _legacy_hash(password: str, key: str) -> str:
    """Old format: sha256("<key>:<password>")."""
    return hashlib.sha256(f"{key}:{password}".encode()).hexdigest()


def is_legacy_hash(password_hash: str) -> bool:
    return not password_hash.startswith("$2")


def verify_password(password: str, password_hash: str) -> bool:
    """Check a password against a bcrypt hash, or an old sha256 hash (made with ELMO_SECRET_KEY or the old default key)."""
    if not is_legacy_hash(password_hash):
        try:
            return bcrypt.checkpw(password.encode(), password_hash.encode())
        except ValueError:
            return False
    keys = {os.environ.get("ELMO_SECRET_KEY", ""), "my-secret-key"} - {""}
    return any(hmac.compare_digest(_legacy_hash(password, k), password_hash) for k in keys)
