"""Stops database upgrades that drop a table or column, unless that one is allowed explicitly.

Dropping is the "contract" half of an expand-then-contract change (docs/GUIDE.md): it must
only run once no released code uses the table or column, and never by accident. So
`alembic upgrade` refuses a migration whose upgrade drops a table or column (op.drop_table,
op.drop_column, or DROP TABLE / DROP COLUMN in SQL) unless its revision is named:

    alembic -x allow_destructive=0021 upgrade head
    ALLOW_DESTRUCTIVE_MIGRATION=0021 alembic upgrade head   (what scripts/deploy.sh passes)

Migrations 0010-0015 dropped things before this guard existed and are already applied in
production, so they're allowed. Downgrades aren't checked (they undo what an upgrade added).
"""
import ast
import inspect
import re
from types import ModuleType

# Applied in production before the guard: reviewed then. 0042 drops only ebay_deletion_notices,
# added by 0041 days earlier, never released and never used (reviewed 11 October 2026). 0100 drops
# only expense_export_columns, added by 0098 in the same unreleased v0.9.4 and no longer used
# (Expenses → Export stopped remembering columns; reviewed 14 December 2026).
REVIEWED = frozenset({"0010", "0013", "0014", "0015", "0042", "0100"})

_SQL_DROP = re.compile(r"\bDROP\s+(TABLE|COLUMN)\b", re.IGNORECASE)
_OPS = {"drop_table", "drop_column"}


class DestructiveMigration(RuntimeError):
    pass


def destructive_operations(module: ModuleType) -> list[str]:
    """What a migration module drops, outside its downgrade() (helpers count: upgrade may
    call them)."""
    tree = ast.parse(inspect.getsource(module))
    found = []
    for top in tree.body:
        if isinstance(top, ast.FunctionDef) and top.name == "downgrade":
            continue
        for node in ast.walk(top):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in _OPS:
                found.append(f"{node.func.attr} (line {node.lineno})")
            elif isinstance(node, ast.Constant) and isinstance(node.value, str) and _SQL_DROP.search(node.value):
                found.append(f"SQL {_SQL_DROP.search(node.value).group(0).upper()} (line {node.lineno})")
    return found


def allowed_revisions(value: str | None) -> set[str]:
    return {part.strip() for part in (value or "").split(",") if part.strip()}


def check(revision: str, module: ModuleType, allowed: set[str]) -> None:
    """Raise DestructiveMigration if this upgrade drops something and isn't allowed."""
    if revision in REVIEWED or revision in allowed:
        return
    found = destructive_operations(module)
    if found:
        raise DestructiveMigration(
            f"Migration {revision} drops a table or column ({', '.join(found)}). Nothing was changed. "
            f"If that's intended and no released code uses it any more, run it again with "
            f"ALLOW_DESTRUCTIVE_MIGRATION={revision} (scripts/deploy.sh ... --allow-destructive {revision})."
        )
