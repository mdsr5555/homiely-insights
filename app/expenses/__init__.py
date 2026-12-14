"""Reports → Expenses: the company's subscriptions and memberships, purchases, contractors and their
payments, loans and repayments, and the credit cards used for the business; for the records and the
accountant. Its own module (models, service, routes; templates in app/templates/expenses) with its
own permissions (expenses.*, super admins only by default), removable like the other modules.

No card numbers beyond the last 4 digits, no CVVs or bank details."""
