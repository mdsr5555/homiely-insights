"""Support: customer support per sales channel, and the claims we make with carriers.

A self-contained module, like HR. Its tables live in their own PostgreSQL schema "support" (an
attached database on SQLite), named support_*. It only reads the rest of the app (orders, SKUs,
stock) and never changes it, so it can be removed without touching anything else.

- channels.py   the channels on the Support menu (eBay first; Amazon, TikTok Shop, Website and
                Temu come later) and the order links for every platform
- models.py     the tables
- claims.py     Carrier claims: Evri, Royal Mail, Yodel and others, with each claim's history
- routes.py     the pages under /support

The spec is docs/support-agent-spec.md; the eBay agent's playbook is app/support/playbook.md (loaded at runtime).
"""
