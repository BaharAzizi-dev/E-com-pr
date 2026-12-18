"""Symmetric encryption for national ID and IBAN at rest (PRV-03, F-15).

The key is read from the environment variable ``PAYOUT_ENCRYPTION_KEY`` on
every call. It is never logged, printed, defaulted to a hard-coded value or
committed; ``.env.example`` only carries a placeholder. Ciphertext is stored in
the existing ``seller_profile.national_id_enc`` / ``iban_enc`` bytea columns.
"""
import os

from cryptography.fernet import Fernet, InvalidToken

KEY_ENV = 'PAYOUT_ENCRYPTION_KEY'


class CryptoError(Exception):
    """Encryption is not configured or a stored value cannot be decrypted."""


def encryption_key_status():
    """Return ``ok``, ``missing`` or ``invalid`` without exposing the key."""
    raw = (os.environ.get(KEY_ENV) or '').strip()
    if not raw:
        return 'missing'
    try:
        Fernet(raw.encode('ascii'))
    except (ValueError, TypeError):
        return 'invalid'
    return 'ok'


def _fernet():
    raw = (os.environ.get(KEY_ENV) or '').strip()
    if not raw:
        raise CryptoError(
            f'{KEY_ENV} is not configured; cannot encrypt or decrypt payout details.'
        )
    try:
        return Fernet(raw.encode('ascii'))
    except (ValueError, TypeError) as exc:
        # Never include the key value in the error text.
        raise CryptoError(f'{KEY_ENV} is not a valid Fernet key.') from exc


def encrypt_text(value):
    """Encrypt a non-empty string and return Fernet ciphertext bytes."""
    if value is None:
        raise CryptoError('cannot encrypt an empty value')
    return _fernet().encrypt(str(value).encode('utf-8'))


def decrypt_text(blob):
    """Decrypt ciphertext bytes stored in the database back to text."""
    if blob is None:
        raise CryptoError('no ciphertext stored')
    raw = bytes(blob)
    try:
        return _fernet().decrypt(raw).decode('utf-8')
    except InvalidToken as exc:
        raise CryptoError('stored ciphertext could not be decrypted') from exc
