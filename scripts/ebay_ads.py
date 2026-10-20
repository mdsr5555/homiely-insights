"""Read a month's eBay Promoted Listings data now (as Sync Ads does) and print what was found.

    python -m scripts.ebay_ads 2026-09

For each connected eBay account allowed to (sell.marketing.readonly): campaigns, the per-sale
report (cost per sale) and the campaign / listing report (cost per click) for that month on eBay's
report days (MST). A finished month already read is kept, not read again. Stays within eBay's 200
report calls an hour. Read-only towards eBay; prints amounts excl. VAT and the reconciliation.
"""
import json
import sys
from datetime import UTC, date, datetime

from sqlalchemy import select

from app.db import session_scope
from app.ebay_models import EbayAdMonth, EbaySyncRun
from app.services import ebay, ebay_ads
from app.services import ebay_reports as er
from app.services.api_calls import counting


def main(argv: list[str]) -> int:
    if len(argv) != 1 or len(argv[0]) != 7:
        print(__doc__, file=sys.stderr)
        return 2
    try:
        month = date.fromisoformat(argv[0] + "-01")
    except ValueError:
        print("Give the month as YYYY-MM, e.g. 2026-09.", file=sys.stderr)
        return 2
    if month > ebay_ads.report_month(datetime.now(UTC)):
        print("That month hasn't started yet.", file=sys.stderr)
        return 2
    with session_scope() as db:
        accounts = [a for a in ebay._accounts(db) if a.status == "connected"]
        if not accounts:
            print("No connected eBay account.")
            return 1
        failed = False
        for account in accounts:
            name = account.display_name or account.seller_name or account.seller_id
            if not ebay_ads.has_scope(account):
                print(f"{name}: reconnect eBay first (sell.marketing.readonly isn't granted yet).")
                failed = True
                continue
            if db.scalar(select(EbaySyncRun.id).where(EbaySyncRun.account_id == account.id, EbaySyncRun.kind == "ads",
                                                     EbaySyncRun.status.in_(["queued", "running"]))):
                print(f"{name}: an ad data read is already queued or running; try again when it has finished.")
                failed = True
                continue
            run = EbaySyncRun(account_id=account.id, kind="ads", status="running",
                              checkpoint=json.dumps({"month": month.strftime("%Y-%m"), "force": True}))
            db.add(run)
            db.commit()
            with counting() as calls:
                ok = ebay.sync(db, run)
            db.refresh(run)
            record = db.scalar(select(EbayAdMonth).where(EbayAdMonth.account_id == account.id, EbayAdMonth.month == month))
            print(f"{name}: {'done' if ok else 'failed: ' + (run.error or '')}; eBay calls {calls.get('ebay', 0)}; {run.summary}")
            if record is not None:
                print(f"  {month:%B %Y}: {record.status}{' (final)' if record.final else ' (provisional)' if record.status == 'done' else ''};"
                      f" cost per sale £{record.cps_total:,.2f} ({record.cps_source or '-'}), cost per click £{record.cpc_total:,.2f}"
                      f"{'; ' + record.error if record.error else ''}")
            failed = failed or not ok
        ads = er.monthly(db, er.month_start(month), "ex").ads
        if ads is not None and ads.available:
            print(f"Allocation, excl. VAT: eBay total £{ads.total:,.2f} = master products £{ads.allocated:,.2f}"
                  f" + unlinked listings £{ads.unlinked:,.2f} + no sales £{ads.no_sales:,.2f}"
                  f" -> {'reconciled' if ads.difference == 0 else f'difference £{ads.difference:,.2f}'}")
        return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
