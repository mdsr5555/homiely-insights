"""Sync Amazon France now (dev has no schedule; production syncs it with UK every day): the
listings of every sales marketplace (UK and France, each under its own marketplace) and Amazon
France's sales for the last DAYS days (default 90), 30 days at a time, a minute apart (Amazon
allows about one report a minute). Safe to run again: each chunk replaces its days.

    python -m scripts.amazon_fr_sync            # listings + the last 90 days of FR sales
    python -m scripts.amazon_fr_sync --days 365 # a year of FR sales (for return rates)
"""
import logging
import sys
import time
from datetime import timedelta

from worker import jobs

MARKETPLACE = "FR"


def main(argv: list[str], sleep=time.sleep) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    days = 90
    if argv[:1] == ["--days"] and len(argv) == 2 and argv[1].isdigit():
        days = max(1, min(int(argv[1]), 365 * 2))
    elif argv:
        print("Usage: python -m scripts.amazon_fr_sync [--days N]", file=sys.stderr)
        return 2
    listings = jobs._sync_listings()
    print(f"Listings: {listings} SKUs (UK and France)")
    today = jobs._local_today()
    rows = 0
    for i, (first_day, end_day) in enumerate(jobs.day_chunks(today - timedelta(days=days - 1), today + timedelta(days=1))[::-1]):
        if i:
            sleep(jobs.BACKFILL_PAUSE_SECONDS)
        written = jobs._sync_sales_range(MARKETPLACE, first_day, end_day)
        print(f"Amazon France sales {first_day:%d/%m/%Y} to {end_day - timedelta(days=1):%d/%m/%Y}: {written} rows")
        rows += written
    print(f"Done: {rows} Amazon France sales rows over the last {days} days.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
