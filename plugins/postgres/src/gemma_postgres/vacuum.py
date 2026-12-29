"""Vacuuming every table, which Postgres does by itself except after a restore or a large import."""

from typing import TYPE_CHECKING

import psycopg
from psycopg import sql

from gemma import timed

if TYPE_CHECKING:
    from collections.abc import Iterator

    from gemma_postgres.database import Postgres

TABLES = """
    SELECT schemaname, relname, pg_size_pretty(pg_total_relation_size(relid)), n_dead_tup
    FROM pg_stat_user_tables ORDER BY pg_total_relation_size(relid) DESC
"""


class VacuumError(RuntimeError):
    """Some tables were not vacuumed."""


def vacuum(database: Postgres, *, apply: bool) -> Iterator[str]:
    """Vacuum and analyze every table, largest first, or only list them. Both reads and writes go on meanwhile."""
    with database.reading() as connection:
        tables = database.query(connection, TABLES).values
    if not apply:
        yield from (f"{schema}.{table}: {size}, {dead} dead rows" for schema, table, size, dead in tables)
        return
    refused: list[str] = []
    left = 0
    with database.upkeep() as connection:
        # A table this role may not vacuum is only a notice.
        connection.add_notice_handler(lambda notice: refused.append(notice.message_primary or "no reason given"))
        for position, (schema, table, size, _) in enumerate(tables, start=1):
            yield f"{position} of {len(tables)}: {schema}.{table}, {size}"
            statement = sql.SQL("VACUUM (ANALYZE) {}").format(sql.Identifier(str(schema), str(table)))
            try:
                with timed(f"{database.database} vacuum {schema}.{table}"):
                    connection.execute(statement)
            except psycopg.Error as error:
                if connection.broken:
                    raise
                refused.append(error.diag.message_primary or str(error))
            if refused:
                left += 1
                yield f"  Not vacuumed: {'; '.join(refused)}"
                refused.clear()
    if left:
        message = f"{left} of {len(tables)} tables were not vacuumed."
        raise VacuumError(message)
