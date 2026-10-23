"""One-off: put every stored Amazon return under its own order's marketplace, once.

Before this fix the returns sync read the UK report and stored every row as UK, then the France
report and stored the same rows again as France (the unified EU account lists every return in
both), so the UK and France figures were identical. This:
1. reads Amazon's orders reports back to 90 days before the oldest stored return, to learn which
   marketplace each order was placed on (kept as a one-way key, never the order number);
2. re-reads the returns reports for that whole period, storing each return once, under its
   order's marketplace;
3. prints the rows per marketplace before and after, the copies removed, and how each return's
   marketplace was decided.

    docker compose exec worker python -m scripts.fix_returns
    docker compose exec worker python -m scripts.fix_returns --months 12   # only the last 12 months

It makes about one Amazon report request a minute (Amazon's limit): count on an hour or so.
Safe to run again. Nothing is changed for a period whose reports Amazon won't give.
"""
import sys
import time
from datetime import date, timedelta

from sqlalchemy import func, select

from app.config import get_settings
from app.db import session_scope
from app.models import AmazonReturn
from app.services import amazon, manual_sync
from worker import jobs

ORDERS_BEFORE_DAYS = 90  # a return can come weeks after its order


def counts() -> dict:
    with session_scope() as db:
        rows = {m: (n, int(u or 0)) for m, n, u in db.execute(
            select(AmazonReturn.marketplace, func.count(), func.sum(AmazonReturn.quantity)).group_by(AmazonReturn.marketplace))}
        how = dict(db.execute(select(AmazonReturn.attributed_by, func.count()).group_by(AmazonReturn.attributed_by)).all())
        oldest = db.scalar(select(func.min(AmazonReturn.return_date)))
    return dict(rows=rows, how=how, oldest=oldest)


def run(months: int | None = None, sleep=time.sleep, out=print) -> dict:
    with session_scope() as db:
        busy = manual_sync.busy(db)
    if busy:
        raise SystemExit(f"Not started: {busy}. Run it when no sync is running.")
    before = counts()
    today = jobs._local_today()
    first = today - timedelta(days=round(months * 30.5)) if months else (before["oldest"] or today - timedelta(days=366))
    first = max(first, today - timedelta(days=730))
    out(f"Returns before: " + ", ".join(f"{m} {n} rows ({u} units)" for m, (n, u) in sorted(before["rows"].items())))
    out(f"Re-reading from {first:%d %b %Y} to today.")
    problems = []
    # 1. Which marketplace each order was placed on.
    learned = 0
    order_chunks = jobs.day_chunks(first - timedelta(days=ORDERS_BEFORE_DAYS), today + timedelta(days=1))
    markets = tuple(dict.fromkeys(get_settings().marketplaces + get_settings().returns_marketplace_list))
    for i, (start, end) in enumerate(order_chunks):
        for j, market in enumerate(markets):
            if i or j:
                sleep(jobs.BACKFILL_PAUSE_SECONDS)
            try:
                text = amazon.fetch_report(market, amazon.ORDERS_REPORT, start=jobs._local_start(start),
                                           end=jobs._local_end(end), empty_if_cancelled=True)
                learned += jobs.store_order_markets(amazon.order_marketplaces(text, get_settings().timezone))
            except Exception as exc:
                problems.append(f"orders {market} {start}: {exc}")
        out(f"  orders {i + 1}/{len(order_chunks)} read ({learned} orders' marketplaces learned so far)")
    # 2. The returns again, each once under its order's marketplace.
    return_chunks = jobs.day_chunks(first, today + timedelta(days=1))
    for i, (start, end) in enumerate(return_chunks):
        sleep(jobs.BACKFILL_PAUSE_SECONDS)
        try:
            jobs._sync_returns_range(start, end)
        except Exception as exc:
            problems.append(f"returns {start}: {exc}")
        out(f"  returns {i + 1}/{len(return_chunks)} re-read")
    after = counts()
    before_total = sum(n for n, _ in before["rows"].values())
    after_total = sum(n for n, _ in after["rows"].values())
    out("")
    out("Returns after: " + ", ".join(f"{m} {n} rows ({u} units)" for m, (n, u) in sorted(after["rows"].items())))
    for m in sorted(set(before["rows"]) | set(after["rows"])):
        b, a = before["rows"].get(m, (0, 0))[0], after["rows"].get(m, (0, 0))[0]
        out(f"  {m}: {b} -> {a} rows ({a - b:+d})")
    out(f"Copies removed (the same return stored under both): {max(before_total - after_total, 0)}")
    labels = {"order": "by its order's marketplace", "currency": "by the FBM report's currency",
              "sku": "order not known: by the only marketplace its SKU sells or is listed in",
              "report": "only one marketplace's report had it", "unknown": "not decided: put under " + markets[0],
              None: "not re-read (older than Amazon's reports go back): unchanged"}
    for how, n in sorted(after["how"].items(), key=lambda x: str(x[0])):
        out(f"  {n} rows: {labels.get(how, how)}")
    if problems:
        out("Problems (those periods were left as they were; run it again later):")
        for p in problems:
            out("  " + p)
    return dict(before=before, after=after, problems=problems)


def main() -> None:
    months = None
    if "--months" in sys.argv:
        months = max(1, min(int(sys.argv[sys.argv.index("--months") + 1]), 24))
    result = run(months)
    sys.exit(1 if result["problems"] else 0)


if __name__ == "__main__":
    main()
