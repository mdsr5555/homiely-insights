"""Settings → Backups, the server scripts and the migration rules (guard, downgrades)."""
import ast
import importlib.util
import json
import os
import shutil
import subprocess
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import ModuleType

import pytest

from app import migration_guard
from app.services.backups import status

ROOT = Path(__file__).resolve().parent.parent
VERSIONS = ROOT / "migrations" / "versions"
SCRIPTS = ROOT / "scripts"
needs_bash = pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")


# ---------------------------------------------------------------- Settings → Backups


def write_backups(folder: Path, finished: datetime, attempt_ok=True, offsite="ok"):
    good = folder / "2026-10-07_023001"
    good.mkdir(parents=True)
    (good / "db.dump").write_bytes(b"x" * 2048)
    (good / "uploads.tar.gz").write_bytes(b"y" * 1024)
    (folder / "last_success.json").write_text(json.dumps({
        "env": "prod", "backup": good.name, "finished_at": finished.isoformat(), "db_bytes": 2048,
        "uploads_bytes": 1024, "offsite": offsite, "offsite_error": "" if offsite == "ok" else "quota exceeded",
    }))
    started = finished + timedelta(hours=1) if not attempt_ok else finished - timedelta(minutes=1)
    (folder / "last_attempt.json").write_text(json.dumps({
        "env": "prod", "backup": "x", "started_at": started.isoformat(), "finished_at": started.isoformat(),
        "ok": attempt_ok, "error": "" if attempt_ok else "pg_dump failed (is the database running?)",
    }))


def test_backup_status_reads_the_scripts_files(tmp_path):
    now = datetime(2026, 10, 7, 12, tzinfo=UTC)
    assert not status(now, str(tmp_path / "missing")).configured
    empty = status(now, str(tmp_path))
    assert empty.configured and empty.stale and empty.last is None

    write_backups(tmp_path, now - timedelta(hours=10))
    ok = status(now, str(tmp_path))
    assert not ok.stale and not ok.failed and ok.last["offsite"] == "ok"
    assert [(s.name, s.size) for s in ok.sets] == [("2026-10-07_023001", 3072)]
    assert status(now + timedelta(days=1), str(tmp_path)).stale  # 34 hours old


def test_backup_status_shows_a_failed_attempt(tmp_path):
    now = datetime(2026, 10, 7, 12, tzinfo=UTC)
    write_backups(tmp_path, now - timedelta(hours=10), attempt_ok=False, offsite="failed")
    result = status(now, str(tmp_path))
    assert result.failed and result.last["offsite"] == "failed"


def test_backups_on_connected_accounts_for_super_admins_only(logged_in, as_admin):
    folder = Path(os.environ["BACKUP_DIR"])
    write_backups(folder, datetime.now(UTC) - timedelta(hours=2), offsite="failed")
    try:
        html = logged_in.get("/accounts/other").text
        assert 'id="backups"' in html and "Upload failed" in html and "quota exceeded" in html
        assert "3.0 KB" in html and "2026-10-07_023001" in html
        assert 'id="backups"' not in logged_in.get("/settings").text  # moved (old #backups links are sent on)
        assert as_admin.get("/accounts/other").status_code == 403
    finally:
        for child in folder.iterdir():
            shutil.rmtree(child) if child.is_dir() else child.unlink()


# ---------------------------------------------------------------- migrations


def migration_modules() -> dict[str, ModuleType]:
    modules = {}
    for path in sorted(VERSIONS.glob("0*.py")):
        spec = importlib.util.spec_from_file_location(f"migration_{path.stem}", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        modules[module.revision] = module
    return modules


def test_only_reviewed_migrations_drop_tables_or_columns():
    destructive = {rev for rev, module in migration_modules().items() if migration_guard.destructive_operations(module)}
    assert destructive == set(migration_guard.REVIEWED)


def test_every_migration_has_a_real_downgrade():
    for revision, module in migration_modules().items():
        tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
        downgrade = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "downgrade")
        body = [n for n in downgrade.body if not (isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant))]
        # A data-only migration may say why there's nothing to undo (DOWNGRADE_NOOP = "reason").
        if not getattr(module, "DOWNGRADE_NOOP", ""):
            assert body and not all(isinstance(n, ast.Pass) for n in body), revision
        raises = [n for n in ast.walk(downgrade) if isinstance(n, ast.Raise)]
        if getattr(module, "DOWNGRADE_GUARD_REASON", ""):
            # Empty schema roundtrips are tested. A populated migration (0035's consolidation,
            # 0049's mixed cartons) must refuse to discard data: restore its pre-upgrade backup.
            assert module.DOWNGRADE_GUARD_REASON
            assert len(raises)==1 and any(isinstance(n,ast.If) and raises[0] in list(ast.walk(n)) for n in downgrade.body)
        else:
            assert not raises, f"{revision}: downgrade raises instead of undoing the upgrade"


def test_the_guard_stops_drops_unless_allowed(tmp_path):
    source = (
        "from alembic import op\n"
        "def upgrade():\n"
        "    op.drop_column('skus', 'gtin')\n"
        "    op.execute('ALTER TABLE skus DROP COLUMN colour')\n"
        "def downgrade():\n"
        "    op.drop_table('anything')\n"
    )
    path = tmp_path / "m0099.py"
    path.write_text(source, encoding="utf-8")
    spec = importlib.util.spec_from_file_location("m0099", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    found = migration_guard.destructive_operations(module)
    assert found == ["drop_column (line 3)", "SQL DROP COLUMN (line 4)"]  # downgrade isn't checked
    with pytest.raises(migration_guard.DestructiveMigration, match="ALLOW_DESTRUCTIVE_MIGRATION=0099"):
        migration_guard.check("0099", module, set())
    migration_guard.check("0099", module, migration_guard.allowed_revisions("0098, 0099"))
    assert migration_guard.allowed_revisions(None) == set()


def test_new_migrations_add_rather_than_drop():
    modules = migration_modules()
    latest = max(modules)
    assert latest >= "0019"
    assert not migration_guard.destructive_operations(modules["0019"])


# ---------------------------------------------------------------- the server scripts


def bash(script: str, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["bash", "-c", script], capture_output=True, text=True, cwd=ROOT, timeout=60,
        env={**os.environ, **(env or {})},
    )


@needs_bash
def test_scripts_are_valid_bash():
    for script in ("lib.sh", "backup.sh", "restore.sh", "refresh_from_prod.sh", "deploy.sh", "test.sh"):
        result = bash(f"bash -n scripts/{script}")
        assert result.returncode == 0, (script, result.stderr)


@needs_bash
def test_retention_keeps_14_daily_and_8_weekly():
    today = date(2026, 10, 7)
    names = []
    for days_ago in range(120):
        day = today - timedelta(days=days_ago)
        names += [f"{day}_023001", f"{day}_143000"]  # nightly, plus one before a deploy
    result = subprocess.run(
        ["bash", "-c", "source scripts/lib.sh && retention_drop"], input="\n".join(names) + "\n",
        capture_output=True, text=True, cwd=ROOT, timeout=60,
    )
    assert result.returncode == 0, result.stderr
    dropped = set(result.stdout.split())
    kept = sorted(set(names) - dropped, reverse=True)
    # The newest of each of the last 14 days...
    assert kept[:14] == [f"{today - timedelta(days=n)}_143000" for n in range(14)]
    # ...and of each of the last 8 weeks, and nothing else.
    weeks = {datetime.strptime(k[:10], "%Y-%m-%d").isocalendar()[:2] for k in kept}
    assert len(weeks) == 8 and 14 < len(kept) <= 22
    assert all(k.endswith("_143000") for k in kept)


@needs_bash
def test_scripts_refuse_production_without_being_told(tmp_path):
    env = {"LOG_DIR": str(tmp_path), "BACKUP_ROOT": str(tmp_path), "HOMIELY_PROD_DIR": str(tmp_path)}
    for command, expected in [
        ("scripts/restore.sh prod 2026-10-07_023001", "--i-understand-prod"),
        ("scripts/refresh_from_prod.sh prod", "Refusing"),
        ("scripts/refresh_from_prod.sh anything-else", "Refusing"),
        ("scripts/deploy.sh prod", "release tag"),
    ]:
        result = bash(command, env)
        # (The scripts log to a file and the screen, so messages can be on either output.)
        assert result.returncode != 0 and expected in result.stdout + result.stderr, command


@needs_bash
def test_a_database_release_needs_its_before_checks_first(tmp_path):
    """deploy.sh prod refuses a release that changes the database until the runbook's "before"
    checks are in its release folder (v0.9.2's were skipped once and had to be rebuilt)."""
    folder = tmp_path / "release-v9.9.9"
    folder.mkdir()
    check = f"source scripts/lib.sh && before_checks_ready '{folder.as_posix()}'"
    env = {"LOG_DIR": str(tmp_path), "BACKUP_ROOT": str(tmp_path)}
    assert bash(check, env).returncode == 1  # nothing there
    (folder / "prod-before.json").write_text('{"orders": []}')
    assert bash(check, env).returncode == 1  # only half
    (folder / "prod-tables-before.txt").write_text("")
    assert bash(check, env).returncode == 1  # empty
    (folder / "prod-tables-before.txt").write_text("public.orders 35 abc\n")
    assert bash(check, env).returncode == 0
    old = datetime.now().timestamp() - 4 * 3600
    os.utime(folder / "prod-before.json", (old, old))
    assert bash(check, env).returncode == 1  # from an earlier day: take them again
    deploy = (ROOT / "scripts" / "deploy.sh").read_text(encoding="utf-8")
    assert 'before_checks_ready "$BACKUP_ROOT/release-$REF"' in deploy and "--skip-before-checks" in deploy
