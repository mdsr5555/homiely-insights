import os
from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

from app import migration_guard
from app.config import get_settings
from app.models import Base

config = context.config
config.set_main_option("sqlalchemy.url", get_settings().database_url.replace("%", "%%"))

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    # Upgrades that drop a table or column stop (and roll back) unless allowed by revision.
    allowed = migration_guard.allowed_revisions(
        context.get_x_argument(as_dictionary=True).get("allow_destructive")
        or os.environ.get("ALLOW_DESTRUCTIVE_MIGRATION")
    )

    def guard(ctx, step, heads, run_args) -> None:
        if step.is_upgrade:
            migration_guard.check(step.up_revision_id, step.up_revision.module, allowed)

    with connectable.connect() as connection:
        # Postgres runs the whole upgrade in one transaction, so a refusal undoes it all.
        context.configure(connection=connection, target_metadata=target_metadata, on_version_apply=guard)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
