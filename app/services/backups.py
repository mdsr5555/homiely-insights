"""What Settings → Backups shows: the latest backup of this environment, its size and its
off-site copy, read from the files scripts/backup.sh writes on the server.

The server's /opt/backups/<env> folder is mounted read-only at BACKUP_DIR (/backups):
- last_success.json: the newest good backup (name, when, sizes, off-site upload result);
- last_attempt.json: the newest attempt, good or not (and why it failed);
- one folder per backup, named YYYY-MM-DD_HHMMSS (db.dump, uploads.tar.gz, SHA256SUMS).
"""
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from app.config import get_settings

# A nightly backup older than this is late.
STALE_AFTER = timedelta(hours=26)
SET_NAME = re.compile(r"^\d{4}-\d{2}-\d{2}_\d{4,6}$")


@dataclass
class BackupSet:
    name: str
    size: int


@dataclass
class BackupStatus:
    configured: bool  # the backups folder is there at all
    last: dict[str, Any] | None  # last_success.json
    attempt: dict[str, Any] | None  # last_attempt.json
    sets: list[BackupSet]
    finished_at: datetime | None  # when the last good backup finished
    stale: bool  # no good backup, or it's older than STALE_AFTER
    failed: bool  # the newest attempt failed (after the last good one)


def _read(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _when(value: Any) -> datetime | None:
    try:
        moment = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _size(folder: Path) -> int:
    return sum(f.stat().st_size for f in folder.iterdir() if f.is_file())


def status(now: datetime | None = None, folder: str | None = None) -> BackupStatus:
    root = Path(folder or get_settings().backup_dir)
    now = now or datetime.now(UTC)
    if not root.is_dir():
        return BackupStatus(False, None, None, [], None, True, False)
    last = _read(root / "last_success.json")
    attempt = _read(root / "last_attempt.json")
    try:
        sets = [
            BackupSet(p.name, _size(p))
            for p in sorted(root.iterdir(), key=lambda p: p.name, reverse=True)
            if p.is_dir() and SET_NAME.match(p.name)
        ]
    except OSError:
        sets = []
    finished = _when(last.get("finished_at")) if last else None
    started = _when(attempt.get("started_at")) if attempt else None
    failed = bool(attempt and attempt.get("ok") is False and (finished is None or (started and started > finished)))
    stale = finished is None or now - finished > STALE_AFTER
    return BackupStatus(True, last, attempt, sets[:10], finished, stale, failed)
