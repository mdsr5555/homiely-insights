"""Encryption at rest for HR: sensitive fields (NI number, bank details, date of birth, right-to-
work document numbers) and every HR file, with the application key HR_ENCRYPTION_KEY (Fernet:
AES-128 in CBC mode with an HMAC). HR_ENCRYPTION_OLD_KEYS lets older data still be read after the
key is rotated; new data always uses the current key.

Also the on-screen masks (NI QQ ** ** ** C, sort code **-**-56, account ****5678).
"""
import re
from datetime import date

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from sqlalchemy import Text
from sqlalchemy.types import TypeDecorator


def get_settings():
    from app.config import get_settings as settings  # late: app.config imports the models

    return settings()


class HRKeyMissing(RuntimeError):
    """HR_ENCRYPTION_KEY isn't set: HR can't store or show sensitive data."""


def configured() -> bool:
    return bool(get_settings().hr_encryption_key.get_secret_value().strip())


def _fernet() -> MultiFernet:
    settings = get_settings()
    current = settings.hr_encryption_key.get_secret_value().strip()
    if not current:
        raise HRKeyMissing("HR isn't set up: set HR_ENCRYPTION_KEY in .env (see the guide).")
    old = [k.strip() for k in settings.hr_encryption_old_keys.get_secret_value().split(",") if k.strip()]
    return MultiFernet([Fernet(key.encode()) for key in [current, *old]])


def encrypt_bytes(data: bytes) -> bytes:
    return _fernet().encrypt(data)


def decrypt_bytes(token: bytes) -> bytes:
    try:
        return _fernet().decrypt(token)
    except InvalidToken:
        raise HRKeyMissing("This HR data can't be decrypted with the configured key(s).") from None


def encrypt_text(value: str | None) -> str | None:
    if value in (None, ""):
        return None
    return encrypt_bytes(value.encode()).decode()


def decrypt_text(token: str | None) -> str | None:
    if not token:
        return None
    return decrypt_bytes(token.encode()).decode()


class EncryptedText(TypeDecorator):
    """A column stored encrypted and read back as plain text, so the models use it like any
    other string. The database (and every backup of it) only ever holds the ciphertext."""

    impl = Text
    cache_ok = True

    def process_bind_param(self, value, dialect):
        return encrypt_text(value)

    def process_result_value(self, value, dialect):
        return decrypt_text(value)


# ---------------------------------------------------------------- masks shown on screen


def mask_ni(value: str | None) -> str:
    """QQ 12 34 56 C -> QQ ** ** ** C"""
    text = re.sub(r"\s", "", value or "").upper()
    if not text:
        return ""
    if len(text) == 9:
        return f"{text[:2]} ** ** ** {text[-1]}"
    return "*" * max(len(text) - 2, 1) + text[-2:]


def mask_sort_code(value: str | None) -> str:
    digits = re.sub(r"\D", "", value or "")
    return f"**-**-{digits[-2:]}" if digits else ""


def mask_account(value: str | None) -> str:
    digits = re.sub(r"\s", "", value or "")
    return "****" + digits[-4:] if digits else ""


def mask_text(value: str | None, keep: int = 2) -> str:
    text = (value or "").strip()
    if not text:
        return ""
    return "•" * max(len(text) - keep, 3) + text[-keep:]


def mask_date(value: date | None) -> str:
    return f"**/**/{value.year}" if value else ""


def format_ni(value: str | None) -> str:
    """QQ123456C -> QQ 12 34 56 C"""
    text = re.sub(r"\s", "", value or "").upper()
    return f"{text[:2]} {text[2:4]} {text[4:6]} {text[6:8]} {text[8:]}".strip() if len(text) == 9 else text


def format_sort_code(value: str | None) -> str:
    digits = re.sub(r"\D", "", value or "")
    return f"{digits[:2]}-{digits[2:4]}-{digits[4:6]}" if len(digits) == 6 else (value or "")


def file_cipher_header() -> bytes:
    """Every encrypted HR file starts with this, so a plain file is never mistaken for one."""
    return b"HRENC1\n"
