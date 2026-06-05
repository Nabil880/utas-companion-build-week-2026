"""TOTP secret encryption and recovery-code hashing (AUTH-SEC-2)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import string

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from django.conf import settings

GCM_NONCE_BYTES = 12
_MFA_WRAP_INFO = b"utas-companion-mfa-totp-secret-v1"
_RECOVERY_ALPHABET = string.ascii_uppercase + string.digits


def _derive_mfa_key() -> bytes:
    salt = b"utas-companion-mfa-key-salt-v1"
    hkdf = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        info=_MFA_WRAP_INFO,
    )
    dedicated = (getattr(settings, "AUTH_SECURITY_HASH_KEY", "") or "").strip()
    material = dedicated or settings.SECRET_KEY
    return hkdf.derive(material.encode("utf-8"))


def encrypt_totp_secret(secret: str) -> str:
    key = _derive_mfa_key()
    nonce = secrets.token_bytes(GCM_NONCE_BYTES)
    ciphertext = AESGCM(key).encrypt(nonce, secret.encode("utf-8"), _MFA_WRAP_INFO)
    return base64.b64encode(nonce + ciphertext).decode("ascii")


def decrypt_totp_secret(encrypted: str) -> str:
    if not encrypted:
        return ""
    raw = base64.b64decode(encrypted.encode("ascii"))
    nonce, ciphertext = raw[:GCM_NONCE_BYTES], raw[GCM_NONCE_BYTES:]
    key = _derive_mfa_key()
    plain = AESGCM(key).decrypt(nonce, ciphertext, _MFA_WRAP_INFO)
    return plain.decode("utf-8")


def totp_secret_fingerprint(secret: str) -> str:
    pepper = _derive_mfa_key()
    digest = hmac.new(pepper, secret.encode("utf-8"), hashlib.sha256).digest()
    return digest.hex()


def hash_recovery_code(code: str) -> str:
    normalized = normalize_recovery_code(code)
    pepper = _derive_mfa_key()
    digest = hmac.new(pepper, normalized.encode("utf-8"), hashlib.sha256).digest()
    return digest.hex()


def normalize_recovery_code(code: str) -> str:
    return "".join(ch for ch in (code or "").upper() if ch.isalnum())


def generate_recovery_codes(count: int | None = None) -> list[str]:
    n = count if count is not None else int(
        getattr(settings, "AUTH_SECURITY_MFA_RECOVERY_CODE_COUNT", 8)
    )
    codes: list[str] = []
    for _ in range(max(1, n)):
        parts = ["".join(secrets.choice(_RECOVERY_ALPHABET) for _ in range(4)) for _ in range(3)]
        codes.append("-".join(parts))
    return codes
