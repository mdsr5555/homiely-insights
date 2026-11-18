"""Release check, read-only: compare two per-table fingerprints (scripts/migration_check.py
fingerprint --detail, before and after an upgrade) and say whether everything that must stay the
same did: products, their links and connections, costs, suppliers, tags, orders and shipments.

    python release_tables.py before.txt after.txt

Each table is in one of three groups:
  MUST MATCH  the same rows, byte for byte (products, links, costs, suppliers, orders…): a
              difference is a STOP.
  RELEASE     changed on purpose by this release's migrations (new columns or tables, the
              old saved eBay reports removed): shown, never a stop.
  IN USE      written by the syncs and by people using the app (stock, sales, listings' own
              details, logs, logins): only the row counts are shown.

The uploaded files must match too. Exit code 0 when every MUST MATCH table and the files are the
same, 1 otherwise. Needs only Python (no app, no database): run it anywhere.
"""
import sys

# Changed by v0.8.0's migrations (0070-0076): why each one differs.
RELEASE = {
    "public.alembic_version": "the database version",
    "public.shipment_legs": "0073: a new column (when each destination was delivered), filled in from the received date",
    "public.ebay_accounts": "0071: a new column (when returns were last synced); the fees sync reads the last year again",
    "public.ebay_finance_transactions": "0071: a new column (the eBay order each transaction names)",
    "public.ebay_saved_reports": "0073: new columns (name, frozen copy); 0074: the old saved reports removed",
    "public.ebay_returns": "0071: new (eBay returns); 0076: new columns",
    "public.shipment_drafts": "0070: new (shipments saved for later)",
    "public.role_permissions": "0072: new, seeded from the default permissions",
    "public.permission_changes": "0072: new (the log of permission changes)",
    "public.ebay_month_costs": "0073: new (eBay report costs chosen per month)",
    "public.ebay_size_postage": "0073: new (postage copied from last month)",
    "public.ebay_report_log": "0073: new (what was done to an eBay report)",
}
# Written by the syncs and by people using the app: their counts only.
IN_USE = {
    "public.skus", "public.marketplace_listings", "public.inventory_snapshots", "public.daily_sales", "public.sync_runs",
    "public.manual_syncs", "public.notifications", "public.user_tokens", "public.users", "public.form_submissions",
    "public.activities", "public.amazon_inbound_shipments", "public.amazon_returns", "public.amazon_order_markets",
    "public.ddp_destinations", "public.amazon_financial_events", "public.amazon_settlements", "public.amazon_settlement_lines",
    "public.amazon_fx_rates", "public.amazon_fee_estimates", "public.ebay_listings", "public.ebay_listing_variations",
    "public.ebay_orders", "public.ebay_order_lines", "public.ebay_sync_runs", "public.ebay_identity_archives",
    "public.ebay_line_fees", "public.ebay_ad_charges", "public.ebay_ad_campaigns", "public.ebay_ad_months", "public.ebay_ad_spend",
    "public.ebay_api_calls", "public.ebay_configuration",
    "hr.access_log",  # who opened which HR record: grows as HR is used
}


def read(path: str) -> tuple[dict[str, tuple[int, str]], str | None]:
    tables, files = {}, None
    for line in open(path, encoding="utf-8").read().splitlines():
        parts = line.split()
        if not parts:
            continue
        if parts[0] == "files":
            files = " ".join(parts[1:])
        elif len(parts) == 3:
            tables[parts[0]] = (int(parts[1]), parts[2])
    return tables, files


def group(name: str) -> str:
    if name in RELEASE:
        return "release"
    if name in IN_USE:
        return "in use"
    return "must"


def compare(before_path: str, after_path: str) -> int:
    before, files_before = read(before_path)
    after, files_after = read(after_path)
    problems, same, release, in_use = [], [], [], []
    for name in sorted(set(before) | set(after)):
        b, a = before.get(name), after.get(name)
        kind = group(name)
        if kind == "must":
            if b is None:
                problems.append(f"{name}: new table, not expected")
            elif a is None:
                problems.append(f"{name}: MISSING after the upgrade ({b[0]:,} rows before)")
            elif b != a:
                problems.append(f"{name}: CHANGED ({b[0]:,} -> {a[0]:,} rows, contents differ)")
            else:
                same.append(f"{name}: {b[0]:,} rows, the same")
        elif kind == "release":
            rows = lambda v: "none" if v is None else f"{v[0]:,} rows"  # noqa: E731
            release.append(f"{name}: {rows(b)} -> {rows(a)}{'' if b != a else ' (unchanged)'}  ({RELEASE[name]})")
        else:
            in_use.append(f"{name}: {b[0] if b else 0:,} -> {a[0] if a else 0:,} rows")
    if files_before != files_after:
        problems.append(f"uploaded files: {files_before} -> {files_after}")
    print(f"MUST MATCH ({len(same)} tables the same, {len(problems)} problems)")
    for line in same:
        print("  " + line)
    for line in problems:
        print("  PROBLEM " + line)
    print(f"\nRELEASE: changed on purpose by this release ({len(release)})")
    for line in release:
        print("  " + line)
    print(f"\nIN USE: written by the syncs and by people (counts only, {len(in_use)})")
    for line in in_use:
        print("  " + line)
    print("\nFiles: the same" if files_before == files_after else "")
    if problems:
        print(f"\nRESULT: DIFFERENCES - STOP. {len(problems)} table(s) that must stay the same changed.")
        return 1
    print(f"\nRESULT: MATCH. Products, links, costs, suppliers, orders and shipments: all {len(same)} tables the same.")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print(__doc__)
        sys.exit(2)
    sys.exit(compare(sys.argv[1], sys.argv[2]))
