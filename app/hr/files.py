"""HR files (documents, right-to-work evidence, issued letters): encrypted with the HR key and
kept in their own folder (HR_UPLOAD_DIR, default <UPLOAD_DIR>/hr), apart from other uploads.
Backups encrypt this folder again before it leaves the server (scripts/backup.sh)."""
import secrets
from pathlib import Path

from app.config import get_settings
from app.hr import crypto

MAX_BYTES = 10 * 1024 * 1024
TYPES = {"pdf": ("application/pdf", (b"%PDF",)), "jpg": ("image/jpeg", (b"\xff\xd8\xff",)),
         "jpeg": ("image/jpeg", (b"\xff\xd8\xff",)), "png": ("image/png", (b"\x89PNG\r\n\x1a\n",))}
GENERATED = {"pdf": "application/pdf", "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}


class FileError(ValueError):
    """Shown to the person; nothing is saved."""


def folder() -> Path:
    path = Path(get_settings().hr_files_dir)
    path.mkdir(parents=True, exist_ok=True)
    return path


def check_upload(filename: str, data: bytes) -> tuple[str, str]:
    """(extension, content type) of an allowed upload: PDF, JPG or PNG, checked by content."""
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext not in TYPES:
        raise FileError("Upload a PDF, JPG or PNG file.")
    if not data:
        raise FileError("The file is empty.")
    if len(data) > MAX_BYTES:
        raise FileError("Files must be 10 MB or smaller.")
    content_type, signatures = TYPES[ext]
    if not data.startswith(signatures):
        raise FileError(f"The file isn't really a {ext.upper()}.")
    return ext, content_type


def store(data: bytes, ext: str) -> str:
    """Encrypt and save; returns the stored name (random, so it says nothing about the file)."""
    name = f"{secrets.token_hex(16)}.{ext}.enc"
    (folder() / name).write_bytes(crypto.file_cipher_header() + crypto.encrypt_bytes(data))
    return name


def read(name: str) -> bytes:
    raw = (folder() / Path(name).name).read_bytes()
    header = crypto.file_cipher_header()
    if not raw.startswith(header):
        raise FileError("This HR file isn't in the encrypted format.")
    return crypto.decrypt_bytes(raw[len(header):])


def remove(name: str | None) -> None:
    if name:
        (folder() / Path(name).name).unlink(missing_ok=True)
