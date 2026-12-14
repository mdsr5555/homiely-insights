"""Make a dev / staging copy of production safe to use (run by scripts/refresh_from_prod.sh).

Usage: python -m scripts.sanitize_copy

- Every account is marked mail_blocked: email for it only ever goes to MAIL_REDIRECT_TO,
  even if APP_ENV were set wrongly.
- Orders forget their Asana tasks (they're production's real tasks): nothing done here can
  comment on, move or tick them off. Retry Asana makes new ones in the sandbox project.
- HR data is removed: a copy of production never keeps employees, payslips or letters (the
  refresh already leaves HR out; this makes sure).
- Expenses are removed (cards, subscriptions, purchases, contractors, loans, their files and log,
  and the Expenses connector's approvals):
  a copy of production never keeps the business's finances. Departments and accountants stay.
- eBay buyer messages are removed (Support's message conversations and eBay's notices): a copy
  of production never keeps production's buyer messages. The copy reads its own with Check now.

Refuses to run in production (APP_ENV=prod).
"""
import sys

from sqlalchemy import func, select, update

from app.config import get_settings
from app.db import session_scope
from app.models import PurchaseOrder, User
from app.ebay_models import EbayAccount, EbaySyncRun, EbayConfiguration


def sanitize() -> str:
    settings = get_settings()
    if settings.is_prod:
        raise SystemExit("This is production (APP_ENV=prod): refusing to change it.")
    with session_scope() as session:
        users = session.execute(update(User).values(mail_blocked=True)).rowcount
        linked = session.scalar(
            select(func.count()).select_from(PurchaseOrder).where(PurchaseOrder.asana_task_gid.is_not(None))
        )
        session.execute(
            update(PurchaseOrder).values(asana_task_gid=None, asana_task_url=None, asana_error=None, asana_pending=None)
        )
        # Copied integration data remains available, but production credentials/jobs do not.
        session.execute(update(EbayAccount).values(tokens='',status='reconnect_required'))
        session.query(EbayConfiguration).delete()
        session.execute(update(EbaySyncRun).where(EbaySyncRun.status.in_(['queued','running'])).values(status='failed',error='Environment copy: reconnect before syncing.'))
        # HR: never kept in a copy (removing the parent rows cascades to payslips, letters…).
        from app.hr.models import AccessLog, CountrySetting, Employee, LetterTemplate, PayRun
        hr_rows = session.query(Employee).count()
        for model in (AccessLog, PayRun, Employee, LetterTemplate, CountrySetting):
            session.query(model).delete()
        # eBay buyer messages: never production's in a copy (their suggestions and decisions go too).
        from app.support.models import SupportThread

        chats = session.query(SupportThread).filter(SupportThread.source.in_(("message", "notice"))).all()
        for thread in chats:
            session.delete(thread)
        expenses = _remove_expenses(session, settings)
    return (f"{settings.app_env}: {users} account(s) mail-blocked; {linked} order(s) unlinked from Asana; "
            f"{hr_rows} HR employee record(s) removed; {len(chats)} eBay message conversation(s) removed; "
            f"{expenses} Expenses record(s) removed.")


def _remove_expenses(session, settings) -> int:
    import shutil
    from pathlib import Path

    from app.expenses import models as m

    count = 0
    for model in (m.ExpenseContractorPayment, m.ExpenseLoanRepayment, m.ExpenseSubscription, m.ExpensePurchase,
                  m.ExpenseContractor, m.ExpenseLoan, m.ExpenseCard, m.ExpenseLog, m.ExpenseExportColumns,
                  m.ExpenseOAuthToken, m.ExpenseOAuthCode, m.ExpenseOAuthClient):  # and production's Claude approvals
        count += session.query(model).delete()
    shutil.rmtree(Path(settings.upload_dir) / "expenses", ignore_errors=True)
    return count


def main() -> None:
    print(sanitize())
    sys.exit(0)


if __name__ == "__main__":
    main()
