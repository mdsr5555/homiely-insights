"""Carry the Master Product Catalogue from dev into production (app/services/catalogue_transfer.py).

On dev, export (the file goes to standard output; the checksum is printed on the screen):
    docker compose exec -T web python -m scripts.catalogue_transfer export > catalogue-export.json

Anywhere, see exactly what an import would do, changing nothing:
    docker compose exec -T web python -m scripts.catalogue_transfer dry-run < catalogue-export.json

Import (asks you to type YES; --yes skips that). Safe to run again:
    docker compose exec -T web python -m scripts.catalogue_transfer import < catalogue-export.json

Add --detail to list everything rather than the first few of each kind.

For scripts/refresh_from_prod.sh (which refuses to replace a catalogue that hasn't been saved):
    status          this database's catalogue: "products=N listings=N ebay=N costs=N content=<sha256>"
    content-sha     an export file's content checksum (after checking its own checksum), on stdin
"""
import json
import sys

from app.config import get_settings
from app.db import session_scope
from app.services import catalogue_transfer as transfer

USAGE = ("Usage: python -m scripts.catalogue_transfer export | dry-run [--detail] | import [--yes] [--detail] | status "
         "| content-sha  (files on stdin/stdout)")


def main(argv: list[str]) -> int:
    if not argv or argv[0] not in ("export", "dry-run", "import", "status", "content-sha"):
        print(USAGE, file=sys.stderr)
        return 2
    command, options = argv[0], set(argv[1:])
    if command == "export":
        with session_scope() as db:
            document = transfer.export(db, source=get_settings().app_env)
        if transfer.is_empty(document["payload"]) and "--allow-empty" not in options:
            print("NOTHING EXPORTED: this database has no master products, mappings or costs, so no file was "
                  "written. (Is this the right database? Add --allow-empty to export an empty catalogue anyway.)",
                  file=sys.stderr)
            return 1
        sys.stdout.write(json.dumps(document, indent=1, sort_keys=True, ensure_ascii=True) + "\n")
        p = document["payload"]
        print(f"Exported {len(p['products'])} master products, {len(p['listings'])} listing mappings, "
              f"{len(p['ebay_mappings'])} eBay mappings, {len(p['product_costs'])} product costs. "
              f"SHA-256 {document['sha256']}", file=sys.stderr)
        return 0
    if command == "status":
        with session_scope() as db:
            p = transfer.export(db)["payload"]
        print(f"products={len(p['products'])} listings={len(p['listings'])} ebay={len(p['ebay_mappings'])} "
              f"costs={len(p['product_costs'])} content={transfer.content_checksum(p)}")
        return 0
    try:
        payload = transfer.load(sys.stdin.read())
    except transfer.TransferError as exc:
        print(f"Nothing was changed: {exc}", file=sys.stderr)
        return 1
    if command == "content-sha":
        print(transfer.content_checksum(payload))
        return 0
    print(f"Export from {payload['source'] or '?'} at {payload['exported_at']}, checksum OK.")
    dry = command == "dry-run"
    if not dry and "--yes" not in options:
        # The export came in on stdin, so the confirmation is read from the terminal.
        try:
            with open("/dev/tty") as tty:
                print(f"Import into {get_settings().app_env}? Type YES to continue: ", end="", flush=True)
                answer = tty.readline().strip()
        except OSError:
            answer = ""
        if answer != "YES":
            print("Nothing was changed (add --yes when there's no terminal).")
            return 1
    with session_scope() as db:
        report = transfer.apply(db, payload)
        print("\n".join(report.lines(detail="--detail" in options)))
        if dry:
            db.rollback()
            print("\nDRY RUN: nothing was changed.")
        else:
            db.commit()
            print("\nImported.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
