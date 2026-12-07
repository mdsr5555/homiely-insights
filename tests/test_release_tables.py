"""scripts/release_tables.py: products, links, costs, orders… must be byte for byte the same after
an upgrade; the tables the release changes are shown; the ones in use show counts only."""
import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location("release_tables", Path(__file__).parents[1] / "scripts" / "release_tables.py")
release_tables = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release_tables)


def write(path, tables, files="3 1000 abc"):
    path.write_text("\n".join(f"{name} {rows} {digest}" for name, (rows, digest) in tables.items()) + f"\nfiles {files}\n")
    return str(path)


BEFORE = {"public.product_variants": (120, "aaa"), "public.ebay_product_mappings": (300, "bbb"), "public.product_costs": (80, "ccc"),
          "public.shipment_legs": (40, "ddd"), "public.alembic_version": (1, "v69"), "public.daily_sales": (9000, "eee"),
          "hr.employees": (1, "fff")}


def test_the_same_products_and_links_match(tmp_path, capsys):
    after = {**BEFORE, "public.alembic_version": (1, "v80"), "public.daily_sales": (9050, "new"),
             "public.manual_product_costs": (0, "empty"), "public.amazon_ads_daily": (0, "empty")}
    code = release_tables.compare(write(tmp_path / "b.txt", BEFORE), write(tmp_path / "a.txt", after))
    out = capsys.readouterr().out
    assert code == 0 and "RESULT: MATCH" in out
    assert "public.product_variants: 120 rows, the same" in out and "hr.employees: 1 rows, the same" in out
    assert "public.manual_product_costs: none -> 0 rows" in out and "0079" in out  # the release's own changes, explained
    assert "public.amazon_ads_daily: none -> 0 rows" in out and "0080" in out
    assert "public.daily_sales: 9,000 -> 9,050 rows" in out  # in use: counts only


def test_a_changed_link_or_a_missing_table_or_other_files_stop(tmp_path, capsys):
    for after, files, expected in [({**BEFORE, "public.ebay_product_mappings": (300, "different")}, "3 1000 abc", "ebay_product_mappings: CHANGED"),
                                   ({k: v for k, v in BEFORE.items() if k != "public.product_costs"}, "3 1000 abc", "product_costs: MISSING"),
                                   (BEFORE, "2 900 xyz", "uploaded files")]:
        code = release_tables.compare(write(tmp_path / "b.txt", BEFORE), write(tmp_path / "a.txt", after, files))
        out = capsys.readouterr().out
        assert code == 1 and "RESULT: DIFFERENCES - STOP" in out and expected in out, expected
