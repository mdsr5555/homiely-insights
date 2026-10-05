"""The uploaded logo, kept in the uploads volume (UPLOAD_DIR), never in git."""
import os
from pathlib import Path

from app.config import get_settings

MAX_LOGO_BYTES = 2 * 1024 * 1024
MEDIA_TYPES = {"png": "image/png", "jpg": "image/jpeg", "webp": "image/webp"}
ALLOWED_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}


class LogoError(ValueError):
    pass


def detect_image_type(data: bytes) -> str | None:
    """Check the file's actual contents, not just its name."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def _upload_dir() -> Path:
    return Path(get_settings().upload_dir)


def find_logo() -> Path | None:
    for ext in MEDIA_TYPES:
        path = _upload_dir() / f"logo.{ext}"
        if path.is_file():
            return path
    return None


def logo_url() -> str | None:
    """URL for the top bar, changing whenever a new logo is uploaded (so it isn't cached)."""
    path = find_logo()
    return f"/logo?v={int(path.stat().st_mtime)}" if path else None


def save_logo(filename: str, data: bytes) -> None:
    if not data:
        raise LogoError("Please choose an image file.")
    if len(data) > MAX_LOGO_BYTES:
        raise LogoError("The logo must be 2 MB or smaller.")
    kind = detect_image_type(data)
    if Path(filename).suffix.lower() not in ALLOWED_EXTENSIONS or kind is None:
        raise LogoError("The logo must be a PNG, JPG or WebP image.")

    directory = _upload_dir()
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f"logo.{kind}"
    temp = directory / f".logo-upload.{kind}"
    temp.write_bytes(data)
    os.replace(temp, target)  # never leaves a half-written logo
    for ext in MEDIA_TYPES:
        if ext != kind:
            (directory / f"logo.{ext}").unlink(missing_ok=True)


def remove_logo() -> None:
    for ext in MEDIA_TYPES:
        (_upload_dir() / f"logo.{ext}").unlink(missing_ok=True)
