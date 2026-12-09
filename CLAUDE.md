# Homiely Insights — notes for Claude Code

Read README.md and PLAN.md for the overall app. Release notes live in docs/RELEASE-*.md and CHANGELOG.md.

## Support agent module (eBay customer support)

- Full spec: docs/support-agent-spec.md. Read it before any work on the support module.
- Playbook: app/support/playbook.md, loaded into the assistant's instructions at runtime (app/support/ai.py).
- Read docs/EBAY.md for the existing eBay integration and reuse its API client; don't create a second one.
- The support agent's background job belongs in the existing worker/ folder, following its current patterns. The web UI (Support tab) belongs in app/.
- Keep it a self-contained `support` module with `support_` database tables (Alembic migrations in migrations/), removable like the other channel modules.
- Dev and staging share the production eBay keyset. Every write tool must check SUPPORT_ALLOW_WRITES and refuse when it is false. Never set it true outside production. Pass it through docker-compose from the .env files.
- Autonomy levels are per case type and changed only by the owner in Settings. Never add automatic or time-based promotion.
- No refund tool. Spend caps are enforced in code, not in the prompt.
- Do not keep eBay buyer personal data longer than 90 days, and implement the eBay account-deletion endpoint.
- Secrets live in the server environment file, never in git.
- Work one phase at a time and show a plan before writing code.
- The module lives in app/support (templates in app/templates/support) with its tables in the PostgreSQL schema `support`, named support_*.
- Done: step 1, the Support menu and Carrier claims (Evri, Royal Mail, Yodel, Other; migration 0083).
- Owner's decision (2026-12-08): eBay buyer messages may be kept for at most 90 days, but only after the account-deletion endpoint and automatic purge are live and the keyset is switched to deletion notifications.
- Done: step 2, the eBay deletion endpoint (/api/support/ebay-deletion, EBAY_DELETION_TOKEN) and the nightly 90-day purge (support_purge). Any new table holding buyer data must register a privacy.Holder (app/support/privacy.py).
- Before storing messages: production must have the endpoint live and the keyset switched to deletion notifications; dev copies of production should leave buyer messages out (like HR).
- Done: step 3a, the eBay queue at Level 0 from open eBay inquiries and cases (migration 0085; app/support/ebay/cases.py, app/support/ai.py with the monthly cap; Check now, scheduled on production only with SUPPORT_EBAY_SCHEDULED).
- Done (2026-12-09): the production keyset is switched to Marketplace Account Deletion notifications (eBay's test notification succeeded), so production may keep buyer messages for at most 90 days.
- Done (v0.9.2): step 3b, buyer messages and eBay notifications in the inbox.
- Done (dev, 2026-12-09, owner's request): tracking status from eBay (Post-Order GET inquiry/case), Approve and send (Level 1) and Level 2 for `inr_delivered` only (app/support/sending.py, migration 0090; Settings → Support autonomy, `support.send` and `support.autonomy` for super admins). Escalated cases can't be sent to (no eBay API). The owner sets every level; all types start at 0.
- Current phase: 2 (approve to send), with one Level 2 type the owner chose.
- Done (dev, 2026-12-09, owner's request): the Claude connector for Carrier claims (app/support/connector: MCP server at /mcp with its own OAuth, approved by a super admin; 5 tools, no delete; privacy guard on claim notes, form too; migration 0091). Production only after the owner confirms.
