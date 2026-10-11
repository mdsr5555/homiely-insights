"""Read-only duplicate audit; works before and after migration 0035."""
import json
from sqlalchemy import text
from app.db import get_engine
from app.services.ebay_identity import consolidate


def main():
    with get_engine().connect() as connection:
        report=consolidate(connection)
        report['listing_duplicate_groups']=connection.scalar(text('SELECT COUNT(*) FROM (SELECT account_id,item_id FROM ebay_listings GROUP BY account_id,item_id HAVING COUNT(*)>1) AS duplicates'))
        print(json.dumps(report))


if __name__=='__main__':main()
