"""HR Management: a separate module (its own package, routes, templates under templates/hr/ and
PostgreSQL schema "hr"), like the marketplace channels in docs/AUDIT-AND-PLAN.md Part 3.

Phase 1: employees (with encrypted sensitive fields, documents, right to work, reminders and an
access log), payslips (payroll runs, approval and locking, PDF, email, summary and export) and
employer letters. Phase 2 (leave and absence, employee self-service) is designed in PLAN.md.

The core app knows the module only through its router (app/hr/routes.py), its permissions
(services/accounts.py: hr_*) and its letter templates on the Templates page.
"""
