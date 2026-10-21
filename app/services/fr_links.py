"""Amazon links recorded under the UK (or without a marketplace) that belong to Amazon France:
moved under Amazon France, so they show in the product's Amazon France section and count in its
Amazon France units sold. Only when it's clear; anything uncertain is listed, never guessed.

A linked Amazon listing belongs to Amazon France when its SKU has France's own evidence (sales,
stock or returns in the FR marketplace) or a France SKU name (FR as its own part, e.g.
FBA-FRF-BLK-01-FR; never "FRF" alone, a product code, nor a SKU marked UK or GB, e.g.
FBM-FRF-BLK-01-UK), and no UK evidence (UK sales, stock or returns). It's uncertain when it has
both, or when the same SKU is also recorded under Amazon France already.

Plain SQL on columns that exist since migration 0062, because migration 0063 runs it.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from sqlalchemy import text as sql

FRANCE_NAME = re.compile(r"(^|[-_. ])FR([-_. ]|$)", re.IGNORECASE)
UK_NAME = re.compile(r"(^|[-_. ])(UK|GB)([-_. ]|$)", re.IGNORECASE)


def france_name(code: str | None) -> bool:
    """A SKU named for France: FR as its own part (FBA-FRF-BLK-01-FR), and not marked UK / GB."""
    return bool(FRANCE_NAME.search(code or "")) and not UK_NAME.search(code or "")


@dataclass
class Report:
    moved: list[str] = field(default_factory=list)
    uncertain: list[str] = field(default_factory=list)

    def lines(self, dry_run: bool = False) -> list[str]:
        verb = "would move" if dry_run else "moved"
        found = [f"Amazon France links: {len(self.moved)} {verb} under Amazon France, {len(self.uncertain)} uncertain (left as they are)."]
        found += [f"  {verb}: {m}" for m in self.moved]
        found += [f"  uncertain: {u}" for u in self.uncertain]
        return found


def _evidence(conn, marketplace: str) -> set[int]:
    """SKU ids with sales, stock or returns in this marketplace."""
    found: set[int] = set()
    for table in ("daily_sales", "inventory_snapshots", "amazon_returns"):
        found |= {r[0] for r in conn.execute(sql(f"SELECT DISTINCT sku_id FROM {table} WHERE marketplace = :m AND sku_id IS NOT NULL"),
                                             {"m": marketplace})}
    return found


def move(conn, apply: bool = True) -> Report:
    """Move the clear ones (apply=False: only report what would happen)."""
    report = Report()
    france, uk = _evidence(conn, "FR"), _evidence(conn, "UK")
    rows = conn.execute(sql(
        "SELECT id, region, seller_account, listing_key, marketplace_sku, variant_id, source_sku_id FROM marketplace_listings "
        "WHERE provider = 'amazon' AND mapping_status = 'confirmed' AND (region IS NULL OR region <> 'FR') ORDER BY listing_key, id")).mappings().all()
    twins = {(r[0], r[1]) for r in conn.execute(sql(
        "SELECT seller_account, listing_key FROM marketplace_listings WHERE provider = 'amazon' AND region = 'FR'"))}
    for r in rows:
        code = r["marketplace_sku"] or r["listing_key"]
        sku = r["source_sku_id"]
        named, fr_seen, uk_seen = france_name(code), sku in france, sku in uk
        if not (named or fr_seen):
            continue
        why = " and ".join(x for x in ("France sales, stock or returns" if fr_seen else "", "a France SKU name" if named else "") if x)
        if (r["seller_account"], r["listing_key"]) in twins:
            report.uncertain.append(f"{code}: also recorded under Amazon France already (check which link is right)")
            continue
        if uk_seen:
            report.uncertain.append(f"{code}: {why}, but also UK sales, stock or returns")
            continue
        report.moved.append(f"{code} ({why})")
        if not apply:
            continue
        conn.execute(sql("UPDATE marketplace_listings SET region = 'FR' WHERE id = :id"), {"id": r["id"]})
        conn.execute(sql("INSERT INTO product_mapping_history (variant_id, listing_id, action, previous, current, reason, user_id, user_name) "
                         "VALUES (:v, :id, 'listing_region_moved', :prev, :cur, :why, NULL, 'Automatic')"),
                     {"v": r["variant_id"], "id": r["id"], "prev": json.dumps({"region": r["region"] or ""}),
                      "cur": json.dumps({"region": "FR"}), "why": f"An Amazon France listing ({why}): moved under Amazon France"})
    return report


@dataclass
class UnknownReport:
    assigned: list[str] = field(default_factory=list)
    unresolved: list[str] = field(default_factory=list)

    def lines(self, dry_run: bool = False) -> list[str]:
        verb = "would get" if dry_run else "got"
        found = [f"Amazon listings without a marketplace: {len(self.assigned)} {verb} their marketplace, "
                 f"{len(self.unresolved)} to assign by hand (Products -> Amazon products, Marketplace unknown)."]
        found += [f"  {verb}: {a}" for a in self.assigned]
        found += [f"  to assign: {u}" for u in self.unresolved]
        return found


def resolve_unknown(conn, apply: bool = True) -> UnknownReport:
    """Amazon listings recorded without a marketplace (old merged data, UNKNOWN): the marketplace
    their SKU has sales, stock or returns in, when it's only one (UK or France). The listings
    sync already merges one into its marketplace's record when that marketplace's listings report
    has it; the rest, with no evidence or evidence in both, are listed to assign by hand."""
    report = UnknownReport()
    france, uk = _evidence(conn, "FR"), _evidence(conn, "UK")
    rows = conn.execute(sql(
        "SELECT id, seller_account, listing_key, marketplace_sku, source_sku_id FROM marketplace_listings "
        "WHERE provider = 'amazon' AND (region IS NULL OR UPPER(region) IN ('', 'UNKNOWN', 'N/A')) ORDER BY listing_key, id")).mappings().all()
    regional = {(r[0], r[1], r[2]) for r in conn.execute(sql(
        "SELECT seller_account, listing_key, region FROM marketplace_listings WHERE provider = 'amazon' AND region IN ('UK', 'FR')"))}
    for r in rows:
        code = r["marketplace_sku"] or r["listing_key"]
        sku = r["source_sku_id"]
        found = [m for m, seen in (("UK", sku in uk), ("FR", sku in france)) if seen]
        if len(found) != 1:
            report.unresolved.append(f"{code}: " + ("sales, stock or returns in both the UK and France" if found else "no sales, stock or returns in either"))
            continue
        market = found[0]
        if (r["seller_account"], r["listing_key"], market) in regional:
            report.unresolved.append(f"{code}: already recorded under {market} too (the listings sync merges them)")
            continue
        report.assigned.append(f"{code} -> {'Amazon France' if market == 'FR' else 'Amazon UK'}")
        if apply:
            conn.execute(sql("UPDATE marketplace_listings SET region = :m WHERE id = :id"), {"m": market, "id": r["id"]})
    return report


def undo_wrong_moves(conn, apply: bool = True) -> list[str]:
    """Links migration 0063 moved under Amazon France by a SKU name the corrected rule no longer
    reads as France (e.g. FBM-FRF-BLK-01-UK: "FRF" is a product code), without France evidence of
    their own: put back where they were."""
    france = _evidence(conn, "FR")
    found = []
    rows = conn.execute(sql(
        "SELECT h.id AS history_id, h.previous, l.id, l.marketplace_sku, l.listing_key, l.source_sku_id, l.seller_account "
        "FROM product_mapping_history h JOIN marketplace_listings l ON l.id = h.listing_id "
        "WHERE h.action = 'listing_region_moved' AND l.region = 'FR' ORDER BY h.id")).mappings().all()
    for r in rows:
        code = r["marketplace_sku"] or r["listing_key"]
        if france_name(code) or r["source_sku_id"] in france:
            continue
        previous = (json.loads(r["previous"] or "{}").get("region") or "UK")
        twin = conn.execute(sql("SELECT id FROM marketplace_listings WHERE provider = 'amazon' AND region = :r AND seller_account = :a "
                                "AND listing_key = :k AND id <> :id"), {"r": previous, "a": r["seller_account"], "k": r["listing_key"], "id": r["id"]}).first()
        if twin:
            found.append(f"{code}: left under Amazon France (also recorded under {previous}: check it on Products -> Amazon products)")
            continue
        found.append(f"{code}: back under {previous}")
        if apply:
            conn.execute(sql("UPDATE marketplace_listings SET region = :r WHERE id = :id"), {"r": previous, "id": r["id"]})
            conn.execute(sql("INSERT INTO product_mapping_history (variant_id, listing_id, action, previous, current, reason, user_id, user_name) "
                             "SELECT variant_id, id, 'listing_region_moved', :prev, :cur, :why, NULL, 'Automatic' FROM marketplace_listings WHERE id = :id"),
                         {"id": r["id"], "prev": json.dumps({"region": "FR"}), "cur": json.dumps({"region": previous}),
                          "why": "Moved under Amazon France by its SKU name by mistake (FRF is a product code): put back"})
    return found
