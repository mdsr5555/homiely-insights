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

# Changed by the releases' migrations (v0.9.0: 0077-0086; v0.9.2: 0087-0089; v0.9.3: 0090-0091; v0.9.4: 0092-0099): why each one differs.
RELEASE = {
    "public.alembic_version": "the database version",
    "public.notifications": "0078: new columns (message, link, key) for the shipment reminders",
    "public.amazon_fba_shipments": "0077: new (Shipments → Amazon shipments); 0081: ship-from country and town; 0082: partnered carrier",
    "public.amazon_fba_shipment_items": "0077: new (each Amazon shipment's SKUs)",
    "public.manual_product_costs": "0079: new (Products → Product cost → Missing product costs)",
    "public.amazon_ads_connections": "0080: new (the Amazon Ads connection)",
    "public.amazon_ads_profiles": "0080: new (Amazon Ads profiles)",
    "public.amazon_ads_daily": "0080: new (Amazon Ads daily reports)",
    "support.support_carrier_claims": "0083: new (Support → Carrier claims); 0089: what the carrier's emails say",
    "support.support_carrier_claim_events": "0083: new (each carrier claim's history)",
    "support.support_ebay_deletion_days": "0084: new (eBay account deletion notifications, counts per day)",
    "support.support_threads": "0085: new (Support → eBay queue); 0087: buyer, last message and unread columns; 0090: tracking status",
    "support.support_proposals": "0085: new (the assistant's suggestions, never sent); 0088: priority",
    "support.support_reviews": "0085: new (what a person decided about each suggestion)",
    "support.support_ai_calls": "0085: new (each Claude call's tokens and cost, for the monthly cap)",
    "public.amazon_ads_reports": "0086: new (Amazon Ads reports asked for, collected when Amazon has made them)",
    "support.support_messages": "0087: new (eBay buyer messages, kept 90 days at most; empty at the upgrade)",
    "support.support_claim_mails": "0089: new (carriers' claim emails: a Message-ID hash only; empty at the upgrade)",
    "support.support_autonomy": "0090: new (each case type's autonomy level, set by the owner; empty at the upgrade)",
    "support.support_sends": "0090: new (replies sent to eBay; empty at the upgrade)",
    "support.support_oauth_clients": "0091: new (the Claude connector's registered apps; empty at the upgrade)",
    "support.support_oauth_codes": "0091: new (the Claude connector's sign-ins waiting for approval; empty at the upgrade)",
    "support.support_oauth_tokens": "0091: new (the Claude connector's token hashes; empty at the upgrade)",
    "public.amazon_inventory_health": "0092: new (Amazon's inventory health report, by day; filled by its daily sync)",
    "public.amazon_stranded": "0092: new (Amazon's stranded inventory report; filled by its daily sync)",
    "public.amazon_search_queries": "0093: new (Brand Analytics search query performance, by week; filled by its daily sync)",
    "public.amazon_search_catalog": "0093: new (Brand Analytics search catalog performance, by week; filled by its daily sync)",
    "public.amazon_search_loads": "0093: new (which search report weeks were read)",
    "public.amazon_ads_search_terms": "0093: new (Amazon Ads search terms, by day; filled by the Amazon Ads sync)",
    "public.amazon_ranks": "0094: new (each product's Best Sellers Rank, by day; filled by its daily sync)",
    "public.amazon_traffic_days": "0095: new (Amazon's sales and traffic day totals; filled by its daily sync)",
    "public.amazon_traffic": "0095: new (Amazon's sales and traffic by child ASIN, by day; filled by its daily sync)",
    "public.amazon_listing_health": "0095: new (each listing's state from the Listings Items API, by day; filled by its daily sync)",
    "public.amazon_listing_suggestions": "0096: new (Listing Health's Suggest with Claude)",
    "public.departments": "0097: new as expense_departments (4 to start); 0098: renamed (HR Management → Departments)",
    "public.accountants": "0098: new (HR Management → Accountants); empty at the upgrade",
    "public.expense_oauth_clients": "0099: new (the Expenses connector's registered apps); empty at the upgrade",
    "public.expense_oauth_codes": "0099: new (the Expenses connector's sign-ins waiting for approval); empty at the upgrade",
    "public.expense_oauth_tokens": "0099: new (the Expenses connector's token hashes); empty at the upgrade",
    "public.amazon_ledger_adjustments": "0101: new (Amazon's inventory ledger adjustments: lost, found, damaged; filled by its daily sync)",
    "public.amazon_reimbursements": "0101: new (Amazon's reimbursements; filled by its daily sync)",
    "public.expense_cards": "0097: new (Expenses credit cards, last 4 digits only; empty at the upgrade)",
    "public.expense_subscriptions": "0097: new (Expenses subscriptions and memberships; empty at the upgrade)",
    "public.expense_purchases": "0097: new (Expenses purchases; empty at the upgrade)",
    "public.expense_contractors": "0097: new (Expenses contractors; empty at the upgrade)",
    "public.expense_contractor_payments": "0097: new (contractors' payments; empty at the upgrade)",
    "public.expense_loans": "0097: new (Expenses loans; empty at the upgrade)",
    "public.expense_loan_repayments": "0097: new (loans' repayments; empty at the upgrade)",
    "public.expense_log": "0097: new (who changed what in Expenses; empty at the upgrade)",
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
