"""For migrations that run the app's own code (0045, 0046, 0048, 0051): today's models describe the
newest database, but such a migration runs on an older one, before later migrations have added
their columns. schema_tolerant(session) leaves out of every query a column the database doesn't
have yet, so the app code reads only what exists. (0048 broke this way in v0.6.0; 0045 / 0046 when
0053 added ebay_listings.image_url: found by GitHub's "every migration on an empty database".)"""
from sqlalchemy import event, inspect
from sqlalchemy.orm import defer


def schema_tolerant(session):
    found = inspect(session.connection())
    present = {name: {column["name"] for column in found.get_columns(name)} for name in found.get_table_names()}
    options: dict = {}

    def missing(mapper):
        if mapper not in options:
            options[mapper] = [defer(getattr(mapper.class_, attr.key)) for attr in mapper.column_attrs
                               if attr.columns[0].table.name in present
                               and attr.columns[0].name not in present[attr.columns[0].table.name]]
        return options[mapper]

    def whole_rows(statement):
        """The mappers whose whole rows the query loads (a query of columns has nothing to defer)."""
        try:
            described = statement.column_descriptions
        except Exception:
            return []
        return [inspect(d["entity"]).mapper for d in described if d.get("entity") is not None and d.get("expr") is d["entity"]]

    @event.listens_for(session, "do_orm_execute")
    def _leave_out_later_columns(state):
        if state.is_select:
            wanted = [option for mapper in whole_rows(state.statement) for option in missing(mapper)]
            if wanted:
                state.statement = state.statement.options(*wanted)

    return session
