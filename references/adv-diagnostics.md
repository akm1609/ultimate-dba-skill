# Evidence collection and interpretation

When tuning with incomplete evidence, first give a conditional rewrite or access path, then supply commands specific to the query. Replace example identifiers and parameter types. Ask for the engine version, DDL, constraints, indexes, row counts, skew, QPS, bind types and plan only where missing. Prefer an existing sanitized capture. Do not enable instrumentation, modify statistics, run maintenance or terminate sessions as a diagnostic shortcut.

Estimates are a starting point. Actual plans can execute SQL and functions. Verify authorization, cost and side effects first. Compare counter deltas over the same workload window, noting resets, replicas, failovers and instrumentation gaps. Historical inactivity alone never justifies removing an index. Check uniqueness, FK support, seasonal work and alternate query shapes.

## PostgreSQL 16+

On 19 also use the new lock, autovacuum and I/O views in the [PostgreSQL 19 guide](adv-postgresql19.md).

```sql
SELECT version();
SELECT schemaname, relname, n_live_tup, n_dead_tup, last_autovacuum,
       last_autoanalyze, pg_total_relation_size(relid) AS bytes
FROM pg_stat_user_tables ORDER BY bytes DESC LIMIT 20;

SELECT s.schemaname, s.relname, s.indexrelname, s.idx_scan,
       i.indisprimary, i.indisunique, i.indisvalid, i.indisready,
       pg_get_indexdef(s.indexrelid) AS definition
FROM pg_stat_user_indexes AS s JOIN pg_index AS i ON i.indexrelid = s.indexrelid
WHERE s.schemaname = 'public' AND s.relname = 'orders';

SELECT pid, state, wait_event_type, wait_event, now() - xact_start AS age,
       pg_blocking_pids(pid) AS blockers
FROM pg_stat_activity
WHERE datname = current_database() AND xact_start IS NOT NULL
ORDER BY xact_start LIMIT 20;

-- Only when pg_stat_statements is already available
SELECT queryid, calls, total_exec_time, mean_exec_time, rows,
       shared_blks_read, temp_blks_written
FROM pg_stat_statements
WHERE dbid = (SELECT oid FROM pg_database WHERE datname = current_database())
ORDER BY total_exec_time DESC LIMIT 10;

-- Example estimate. Substitute the actual query and representative typed values.
EXPLAIN (FORMAT JSON) SELECT order_id FROM public.orders WHERE tenant_id = 42;
-- Isolated, authorized runtime test only. This executes the query.
EXPLAIN (ANALYZE, BUFFERS, TIMING OFF)
SELECT order_id FROM public.orders WHERE tenant_id = 42;
```

In psql, `\d+ public.orders` supplies table details. Dead tuple counts estimate row churn. Measure physical bloat separately. [pg_stat_statements](https://www.postgresql.org/docs/16/pgstatstatements.html) gives aggregate work and calls. Obtain percentiles from request or query traces. Inspect [blocking PIDs](https://www.postgresql.org/docs/16/functions-info.html) alongside transaction age.

## MySQL/InnoDB

```sql
SELECT VERSION(), @@sql_mode, @@optimizer_switch;
SHOW CREATE TABLE orders;
SHOW INDEX FROM orders;
EXPLAIN FORMAT=JSON SELECT order_id FROM orders WHERE tenant_id = 42;
SELECT table_name, table_rows, data_length, index_length
FROM information_schema.tables WHERE table_schema = DATABASE()
ORDER BY data_length + index_length DESC LIMIT 20;
-- When sys views and underlying instrumentation are available
SELECT * FROM sys.schema_unused_indexes WHERE object_schema = DATABASE() LIMIT 20;
SELECT * FROM sys.schema_redundant_indexes WHERE table_schema = DATABASE() LIMIT 20;
SHOW ENGINE INNODB STATUS;
```

Treat InnoDB row counts and cardinalities as estimates. Examine waits, deadlocks and purge activity in [InnoDB status](https://dev.mysql.com/doc/refman/8.4/en/innodb-standard-monitor.html). Redact SQL, hosts and identifiers before sharing output.

## SQL Server

```sql
SELECT @@VERSION;
EXEC sys.sp_help N'dbo.orders';
SELECT TOP (20) session_id, blocking_session_id, wait_type, wait_time,
       cpu_time, logical_reads, total_elapsed_time
FROM sys.dm_exec_requests WHERE database_id = DB_ID()
ORDER BY total_elapsed_time DESC;

SELECT i.name, i.is_unique, i.is_primary_key, u.user_seeks,
       u.user_scans, u.user_lookups, u.user_updates
FROM sys.indexes AS i
LEFT JOIN sys.dm_db_index_usage_stats AS u ON u.database_id = DB_ID()
 AND u.object_id = i.object_id AND u.index_id = i.index_id
WHERE i.object_id = OBJECT_ID(N'dbo.orders') AND i.index_id > 0;
```

Missing counters are inconclusive. Review Query Store history when available. Compare missing-index hints against existing definitions and the write workload. Use [estimated plan instructions](adv-performance.md) before requesting runtime IO and timings.

## Oracle

```sql
SELECT index_name, uniqueness, status FROM user_indexes WHERE table_name = 'ORDERS';
SELECT index_name, column_position, column_name FROM user_ind_columns
WHERE table_name = 'ORDERS' ORDER BY index_name, column_position;
-- Requires permission to inspect shared cursors
SELECT sql_id, child_number, executions, elapsed_time / 1000000 AS elapsed_seconds,
       buffer_gets, disk_reads
FROM v$sql WHERE executions > 0 ORDER BY elapsed_time DESC FETCH FIRST 10 ROWS ONLY;
SELECT * FROM TABLE(DBMS_XPLAN.DISPLAY_CURSOR(:sql_id, :child_no, 'ALLSTATS LAST'));
```

Check cursor age and executions before comparing totals. Verify availability of row-source statistics. Avoid enabling monitoring or licensed features without authorization.

## SQLite

```sql
SELECT sqlite_version();
PRAGMA foreign_keys;
PRAGMA table_info('orders');
PRAGMA index_list('orders');
EXPLAIN QUERY PLAN SELECT order_id FROM orders WHERE tenant_id = 42;
PRAGMA page_size;
PRAGMA page_count;
PRAGMA freelist_count;
```

Check the application's actual connection. Estimate file pages in bytes using page count × page size. For an authorized integrity check on a copy run `PRAGMA quick_check;` or the more extensive `PRAGMA integrity_check;` and separately `PRAGMA foreign_key_check;`. Expect “ok” for integrity and no FK violations. These can be expensive. Free pages are reusable space. A file rewrite requires its own availability and storage review.
