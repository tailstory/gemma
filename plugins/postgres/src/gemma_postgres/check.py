"""A health check of a Postgres database: what is stale, wasted, missing or about to run out."""

from typing import TYPE_CHECKING

import psycopg

if TYPE_CHECKING:
    from collections.abc import Iterator

    from gemma_postgres.database import Postgres

SECTIONS = {
    "Server": """
        SELECT split_part(version(), ' ', 2) AS version, date_trunc('second', pg_postmaster_start_time()) AS started,
               pg_size_pretty(pg_database_size(datname)) AS size, date_trunc('second', stats_reset) AS counting_since,
               round(blks_hit * 100.0 / nullif(blks_hit + blks_read, 0), 1) AS percent_from_memory,
               deadlocks, pg_size_pretty(temp_bytes) AS spilled_to_disk
        FROM pg_stat_database WHERE datname = current_database()
    """,
    "Settings changed from their defaults": """
        SELECT name, current_setting(name) AS value FROM pg_settings
        WHERE setting IS DISTINCT FROM boot_val AND context <> 'internal'
          AND split_part(category, ' / ', 1) IN ('Autovacuum', 'Query Tuning', 'Resource Usage', 'Vacuuming',
                                                 'Write-Ahead Log')
        ORDER BY name
    """,
    "Connections": """
        SELECT usename AS who, application_name AS application, state, count(*) AS connections,
               date_trunc('second', max(now() - xact_start)) AS longest_transaction
        FROM pg_stat_activity WHERE datname = current_database() AND pid <> pg_backend_pid()
        GROUP BY 1, 2, 3 ORDER BY 4 DESC
    """,
    "Largest tables": """
        SELECT relid::regclass AS table, pg_size_pretty(pg_table_size(relid)) AS data,
               pg_size_pretty(pg_indexes_size(relid)) AS indexes, n_live_tup AS rows
        FROM pg_stat_user_tables ORDER BY pg_total_relation_size(relid) DESC LIMIT 20
    """,
    "Tables the planner is guessing about: never analyzed, or a tenth of the rows changed since": """
        SELECT relid::regclass AS table, n_live_tup AS rows, n_mod_since_analyze AS changed,
               date_trunc('second', greatest(last_analyze, last_autoanalyze)) AS analyzed
        FROM pg_stat_user_tables
        WHERE n_live_tup > 0 AND (greatest(last_analyze, last_autoanalyze) IS NULL
                                  OR n_mod_since_analyze > greatest(1000, n_live_tup / 10))
        ORDER BY n_live_tup DESC LIMIT 30
    """,
    "Tables with the most dead rows": """
        SELECT relid::regclass AS table, n_live_tup AS rows, n_dead_tup AS dead,
               date_trunc('second', greatest(last_vacuum, last_autovacuum)) AS vacuumed
        FROM pg_stat_user_tables WHERE n_dead_tup > greatest(1000, n_live_tup / 20)
        ORDER BY n_dead_tup DESC LIMIT 20
    """,
    "Large tables an index alone cannot answer for until they are vacuumed": """
        SELECT oid::regclass AS table, relpages AS pages, relpages - relallvisible AS unvacuumed
        FROM pg_class JOIN pg_stat_user_tables ON relid = oid
        WHERE relpages > 1000 AND relallvisible < relpages / 2
        ORDER BY relpages - relallvisible DESC LIMIT 20
    """,
    "Large tables most often read from end to end": """
        SELECT relid::regclass AS table, n_live_tup AS rows, seq_scan AS full_reads, idx_scan AS index_reads
        FROM pg_stat_user_tables WHERE n_live_tup > 10000 AND seq_scan > 0
        ORDER BY seq_tup_read DESC LIMIT 20
    """,
    "Foreign keys with no index that starts with their columns, on tables over 1,000 rows": """
        SELECT key.conrelid::regclass AS table, key.conname AS foreign_key, key.confrelid::regclass AS points_at,
               counts.n_live_tup AS rows
        FROM pg_constraint key JOIN pg_stat_user_tables counts ON counts.relid = key.conrelid
        WHERE key.contype = 'f' AND counts.n_live_tup > 1000 AND NOT EXISTS (
            SELECT FROM pg_index WHERE indrelid = key.conrelid AND indisvalid
              AND (indkey::int2[])[0:cardinality(key.conkey) - 1] @> key.conkey)
        ORDER BY counts.n_live_tup DESC
    """,
    "Indexes that are the start of another index on the same table": """
        SELECT short.indrelid::regclass AS table, short.indexrelid::regclass AS index,
               long.indexrelid::regclass AS covered_by, pg_size_pretty(pg_relation_size(short.indexrelid)) AS size
        FROM pg_index short
        JOIN pg_index long ON long.indrelid = short.indrelid AND long.indexrelid <> short.indexrelid
        JOIN pg_class short_class ON short_class.oid = short.indexrelid
        JOIN pg_class long_class ON long_class.oid = long.indexrelid AND long_class.relam = short_class.relam
        JOIN pg_am ON pg_am.oid = short_class.relam AND amname = 'btree'
        JOIN pg_stat_user_tables counts ON counts.relid = short.indrelid
        WHERE NOT short.indisunique AND long.indisvalid AND short.indexprs IS NULL AND long.indexprs IS NULL
          AND short.indnatts = short.indnkeyatts AND long.indnkeyatts >= short.indnkeyatts
          AND pg_get_expr(short.indpred, short.indrelid) IS NOT DISTINCT FROM pg_get_expr(long.indpred, long.indrelid)
          AND (long.indkey::int2[])[0:short.indnkeyatts - 1] = (short.indkey::int2[])[:]
          AND (long.indclass::oid[])[0:short.indnkeyatts - 1] = (short.indclass::oid[])[:]
          AND (long.indcollation::oid[])[0:short.indnkeyatts - 1] = (short.indcollation::oid[])[:]
          AND (long.indoption::int2[])[0:short.indnkeyatts - 1] = (short.indoption::int2[])[:]
          AND (long.indnkeyatts > short.indnkeyatts OR long.indisunique OR long.indexrelid < short.indexrelid)
        ORDER BY pg_relation_size(short.indexrelid) DESC
    """,
    "Largest indexes nothing has read since the counting began, unique ones aside": """
        SELECT usage.relid::regclass AS table, usage.indexrelid::regclass AS index,
               pg_size_pretty(pg_relation_size(usage.indexrelid)) AS size
        FROM pg_stat_user_indexes usage JOIN pg_index USING (indexrelid)
        WHERE usage.idx_scan = 0 AND NOT indisunique
        ORDER BY pg_relation_size(usage.indexrelid) DESC LIMIT 30
    """,
    "Indexes left broken by a failed build": """
        SELECT indrelid::regclass AS table, indexrelid::regclass AS index FROM pg_index WHERE NOT indisvalid
    """,
    "Sequences past half of their numbers": """
        SELECT schemaname AS schema, sequencename AS sequence, last_value, max_value FROM pg_sequences
        WHERE last_value > max_value / 2
    """,
    "Transaction age, where writes stop near 2 billion": """
        SELECT datname AS database, age(datfrozenxid) AS age FROM pg_database WHERE datallowconn ORDER BY 2 DESC
    """,
    "Statements that took the most time, copies and upkeep aside": """
        SELECT calls, round(total_exec_time::numeric / 1000, 1) AS seconds,
               round(mean_exec_time::numeric, 1) AS mean_ms, rows, left(query, 200) AS statement
        FROM pg_stat_statements WHERE dbid = (SELECT oid FROM pg_database WHERE datname = current_database())
          AND upper(substring(query FROM '[A-Za-z]+')) NOT IN ('ALTER', 'ANALYZE', 'CLUSTER', 'COPY', 'CREATE', 'DROP',
                                                               'REFRESH', 'REINDEX', 'VACUUM')
        ORDER BY total_exec_time DESC LIMIT 25
    """,
}


def report(database: Postgres) -> Iterator[str]:
    """Yield each section. One the server refuses gives its reason, and the rest still run."""
    with database.reading() as connection:
        for title, statement in SECTIONS.items():
            yield f"== {title} =="
            try:
                answer = database.query(connection, statement, what=title)
            except psycopg.Error as error:
                if connection.broken:
                    raise
                yield f"Not available: {error.diag.message_primary or error}"
            else:
                yield from answer.lines() if answer.values else ["None."]
            yield ""
