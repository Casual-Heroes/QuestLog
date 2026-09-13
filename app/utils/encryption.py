"""
Fernet symmetric encryption for OAuth tokens and other secrets stored in the DB.

Requires ENCRYPTION_KEY in .env (no fallback - missing key = startup crash).
Generate one: python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
"""

import os
from cryptography.fernet import Fernet
from django.conf import settings
import logging

logger = logging.getLogger(__name__)


class EncryptionError(Exception):
    pass


class TokenEncryptor:
    def __init__(self):
        key = getattr(settings, 'ENCRYPTION_KEY', None)
        if not key:
            raise RuntimeError(
                "ENCRYPTION_KEY is not set. "
                "Generate one with: python -c \"from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())\""
            )
        try:
            if isinstance(key, str):
                key = key.encode()
            self.fernet = Fernet(key)
        except Exception as e:
            raise EncryptionError(f"Invalid encryption key: {e}")

    def encrypt(self, plaintext: str) -> str:
        if not plaintext:
            return None
        try:
            return self.fernet.encrypt(plaintext.encode('utf-8')).decode('utf-8')
        except Exception as e:
            logger.error(f"Encryption failed: {e}")
            raise EncryptionError(f"Encryption failed: {e}")

    def decrypt(self, ciphertext: str) -> str:
        if not ciphertext:
            return None
        try:
            return self.fernet.decrypt(ciphertext.encode('utf-8')).decode('utf-8')
        except Exception as e:
            logger.error(f"Decryption failed: {e}")
            raise EncryptionError(f"Decryption failed: {e}")


_encryptor = None


def get_encryptor() -> TokenEncryptor:
    global _encryptor
    if _encryptor is None:
        _encryptor = TokenEncryptor()
    return _encryptor


def encrypt_token(token: str) -> str:
    return get_encryptor().encrypt(token)


def decrypt_token(encrypted_token: str) -> str:
    return get_encryptor().decrypt(encrypted_token)
