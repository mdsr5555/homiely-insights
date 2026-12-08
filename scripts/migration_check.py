"""Moving to a new server (docs/MIGRATION-NEW-SERVER.md): prove the copy is complete, without
printing any of the data itself.

    fingerprint [--detail FILE]   every table in the database (rows, and a hash of their
                                  contents) and every uploaded file (names and contents, HR's
                                  encrypted ones included), summed up in two fingerprints. Run
                                  on the old server and on the new one: equal fingerprints mean
                                  the data is the same. --detail writes one line per table, so
                                  two can be compared with diff if they don't match.
    keys                          this .env's keys open the data: every HR value and HR file
                                  decrypts with HR_ENCRYPTION_KEY, and every eBay sign-in and
                                  saved eBay setting with EBAY_TOKEN_KEY. Prints counts only.
    busy                          whether an Amazon or eBay sync is running or queued (exit 1),
                                  so the worker is only stopped between syncs.

Run inside the app's web image with the folder holding this file mounted, so it works whatever
version the server runs and whether the app is running or stopped (the database must be up):

    docker compose run --rm --no-deps -T -v /root/homiely-migration:/migration \
        web python /migration/migration_check.py fingerprint --detail /migration/old-fingerprint.txt

Exit code 0 when everything was read (and, for keys, decrypted), 1 otherwise.
"""
import hashlib
import sys
from pathlib import Path

from sqlalchemy import inspect, select, text

from app.config import get_settings
from app.db import session_scope

SCHEMAS = ("public", "hr", "support")
# The counts people check by eye (table, optional condition, label).
SUMMARY = (
    ("purchase_orders", "", "Orders"),
    ("shipments", "", "Shipments"),
    ("suppliers", "", "Suppliers"),
    ("product_variants", "", "Master products"),
    ("marketplace_listings", "WHERE mapping_status = 'confirmed'", "Catalogue links: Amazon (confirmed)"),
    ("ebay_product_mappings", "WHERE status = 'confirmed'", "Catalogue links: eBay (confirmed)"),
    ("product_costs", "", "Product costs"),
    ("daily_sales", "", "Sales rows: Amazon (daily)"),
    ("ebay_order_lines", "", "Sales rows: eBay (order lines)"),
    ("users", "", "Users"),
    ("hr.employees", "", "HR employees"),
)


def short(digest: str) -> str:
    return digest[:16]


def tables(db) -> list[str]:
    rows = db.execute(text(
        "SELECT schemaname || '.' || tablename FROM pg_tables WHERE schemaname = ANY(:schemas) ORDER BY 1"
    ), {"schemas": list(SCHEMAS)}).scalars()
    return list(rows)


def table_line(db, name: str) -> tuple[int, str]:
    schema, table = name.split(".", 1)
    quoted = f'"{schema}"."{table}"'
    # Each row as text, hashed, the hashes sorted: the same rows give the same result whatever
    # order the database returns them in.
    rows, digest = db.execute(text(
        f"SELECT count(*), md5(coalesce(string_agg(h, '' ORDER BY h), '')) "
        f"FROM (SELECT md5(t::text) AS h FROM {quoted} t) s"
    )).one()
    return rows, digest


def count(db, table: str, where: str) -> str:
    if db.execute(text("SELECT to_regclass(:t) IS NOT NULL"), {"t": table}).scalar():
        return f"{db.execute(text(f'SELECT count(*) FROM {table} {where}')).scalar():,}"
    return "no such table"


def files_fingerprint(root: Path) -> tuple[int, int, str]:
    whole = hashlib.sha256()
    number = size = 0
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        data = path.read_bytes()
        whole.update(str(path.relative_to(root)).encode() + b"\0" + hashlib.sha256(data).digest())
        number += 1
        size += len(data)
    return number, size, whole.hexdigest()


def fingerprint(detail: str | None) -> int:
    lines = []
    whole = hashlib.sha256()
    total_rows = 0
    with session_scope() as db:
        db.execute(text("SET TIME ZONE 'UTC'"))  # dates as text the same on both servers
        version = db.execute(text("SELECT version_num FROM alembic_version")).scalar()
        for name in tables(db):
            rows, digest = table_line(db, name)
            total_rows += rows
            lines.append(f"{name} {rows} {digest}")
            whole.update(f"{name} {rows} {digest}\n".encode())
        print(f"Database version: {version}")
        for table, where, label in SUMMARY:
            print(f"  {label + ':':40} {count(db, table, where)}")
    root = Path(get_settings().upload_dir)
    number, size, files_digest = files_fingerprint(root) if root.is_dir() else (0, 0, "none")
    print(f"Database: {len(lines)} tables, {total_rows:,} rows    fingerprint {short(whole.hexdigest())}")
    print(f"Files:    {number} files, {size:,} bytes    fingerprint {short(files_digest)}")
    if detail:
        Path(detail).write_text("\n".join(lines + [f"files {number} {size} {files_digest}"]) + "\n")
        print(f"Per table: {detail}")
    return 0


def keys() -> int:
    problems = []
    settings = get_settings()
    with session_scope() as db:
        # HR: loading each employee decrypts its encrypted columns (EncryptedText).
        from app.hr import crypto
        from app.hr import files as hr_files
        from app.hr.models import Employee

        if db.execute(text("SELECT to_regclass('hr.employees') IS NOT NULL")).scalar():
            encrypted = [c.key for c in inspect(Employee).column_attrs
                         if isinstance(c.columns[0].type, crypto.EncryptedText)]
            employees = values = 0
            try:
                for employee in db.scalars(select(Employee)).unique():
                    employees += 1
                    values += sum(1 for key in encrypted if getattr(employee, key))
                print(f"HR: {employees} employee(s), {values} encrypted value(s): all open with HR_ENCRYPTION_KEY")
            except crypto.HRKeyMissing as error:
                problems.append(f"HR values: {error}")
        folder = Path(settings.hr_files_dir)
        if folder.is_dir():
            opened = 0
            for path in sorted(p for p in folder.iterdir() if p.is_file()):
                try:
                    hr_files.read(path.name)
                    opened += 1
                except Exception as error:  # noqa: BLE001  (reported, never the contents)
                    problems.append(f"HR file {path.name}: {error}")
            print(f"HR files: {opened} open with HR_ENCRYPTION_KEY")

        # eBay: sign-ins and saved settings, sealed with EBAY_TOKEN_KEY.
        from app.services.ebay import unseal

        for table, column, label in (("ebay_accounts", "tokens", "eBay sign-in(s)"),
                                     ("ebay_configuration", "credentials", "saved eBay setting(s)")):
            if not db.execute(text("SELECT to_regclass(:t) IS NOT NULL"), {"t": table}).scalar():
                continue
            sealed = db.execute(text(f"SELECT id, {column} FROM {table} WHERE {column} IS NOT NULL")).all()
            opened = 0
            for row_id, value in sealed:
                try:
                    unseal(value)
                    opened += 1
                except Exception as error:  # noqa: BLE001
                    problems.append(f"{table} row {row_id}: {error}")
            print(f"eBay: {opened} of {len(sealed)} {label} open with EBAY_TOKEN_KEY")
    for problem in problems:
        print(f"PROBLEM: {problem}")
    print("Keys ok." if not problems else f"{len(problems)} problem(s): the keys in this .env don't open all the data.")
    return 1 if problems else 0


def main(argv: list[str]) -> int:
    if argv[:1] == ["fingerprint"]:
        detail = argv[argv.index("--detail") + 1] if "--detail" in argv else None
        return fingerprint(detail)
    if argv == ["keys"]:
        return keys()
    if argv == ["busy"]:
        from app.services.manual_sync import busy

        with session_scope() as db:
            running = busy(db)
        print(f"Wait: {running}." if running else "No sync running or queued.")
        return 1 if running else 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
