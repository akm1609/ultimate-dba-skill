-- dba schema snapshot for PostgreSQL 12+. Read-only. Output: one JSON document.
--
-- Captures names, types, keys, constraints, indexes, size estimates, planner statistics
-- (null fraction, distinct estimate, average width, correlation) and sequence usage as a
-- percentage. It never selects row values, most_common_vals or histogram bounds.
-- Row estimates, sizes and comments can still be business-sensitive. Review before sharing.
--
-- Run with a read-only role, preferably on a replica, and save stdout:
--   psql -X -q -A -t -v ON_ERROR_STOP=1 -f snapshot_postgresql.sql -o snapshot.json "$DATABASE_URL"
-- Statistics are visible only for tables the role can SELECT. Index usage counters are local to the
-- server that answers, so a replica shows replica reads only.
\set ON_ERROR_STOP on
SET statement_timeout = '120s';
SET lock_timeout = '2s';
BEGIN TRANSACTION READ ONLY;
WITH rel AS (
    SELECT c.oid, n.nspname AS schema_name, c.relname, c.relkind
    FROM pg_class AS c
    JOIN pg_namespace AS n ON n.oid = c.relnamespace
    WHERE c.relkind IN ('r', 'p') AND NOT c.relispartition
      AND n.nspname <> 'information_schema' AND n.nspname !~ '^pg_'
      AND NOT EXISTS (
          SELECT FROM pg_depend AS d
          WHERE d.classid = 'pg_class'::regclass AND d.objid = c.oid AND d.deptype = 'e')
)
SELECT json_build_object(
    'format', 'dba-schema-snapshot/1',
    'engine', 'postgresql',
    'version', current_setting('server_version'),
    'captured_at', to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"'),
    'stats_since', (
        SELECT to_char(COALESCE(d.stats_reset, pg_postmaster_start_time()) AT TIME ZONE 'UTC',
                       'YYYY-MM-DD"T"HH24:MI:SS"Z"')
        FROM pg_stat_database AS d WHERE d.datname = current_database()),
    'in_recovery', pg_is_in_recovery(),
    'tables', COALESCE((
        SELECT json_agg(json_build_object(
            'schema', r.schema_name, 'name', r.relname,
            'kind', CASE r.relkind WHEN 'p' THEN 'partitioned' ELSE 'table' END,
            'rows', leaf.rows, 'bytes', leaf.bytes,
            'partitions', CASE r.relkind WHEN 'p' THEN leaf.leaves END,
            'analyzed', leaf.analyzed,
            'comment', left(obj_description(r.oid, 'pg_class'), 200)
        ) ORDER BY r.schema_name, r.relname)
        FROM rel AS r
        CROSS JOIN LATERAL (
            SELECT sum(GREATEST(pc.reltuples, 0))::bigint AS rows,
                   sum(pg_total_relation_size(t.relid))::bigint AS bytes,
                   count(*) AS leaves,
                   bool_and(pg_stat_get_last_analyze_time(t.relid) IS NOT NULL
                         OR pg_stat_get_last_autoanalyze_time(t.relid) IS NOT NULL) AS analyzed
            -- pg_partition_tree returns no rows for a plain table, so list it directly.
            FROM (SELECT pt.relid FROM pg_partition_tree(r.oid) AS pt
                  WHERE pt.isleaf AND r.relkind = 'p'
                  UNION ALL SELECT r.oid WHERE r.relkind = 'r') AS t(relid)
            JOIN pg_class AS pc ON pc.oid = t.relid
        ) AS leaf), '[]'),
    'columns', COALESCE((
        SELECT json_agg(json_build_object(
            'schema', r.schema_name, 'table', r.relname, 'name', a.attname, 'position', a.attnum,
            'type', format_type(a.atttypid, a.atttypmod),
            'base_type', CASE WHEN t.typtype = 'd' THEN format_type(t.typbasetype, t.typtypmod)
                              ELSE format_type(a.atttypid, a.atttypmod) END,
            'type_kind', CASE t.typtype WHEN 'e' THEN 'enum' WHEN 'd' THEN 'domain'
                                        WHEN 'c' THEN 'composite' ELSE 'base' END,
            'nullable', NOT a.attnotnull,
            'default', pg_get_expr(ad.adbin, ad.adrelid),
            'identity', a.attidentity <> '' OR COALESCE(pg_get_expr(ad.adbin, ad.adrelid) LIKE 'nextval(%', false),
            'generated', a.attgenerated <> '',
            'null_frac', s.null_frac, 'n_distinct', s.n_distinct,
            'avg_width', s.avg_width, 'correlation', s.correlation,
            'comment', left(col_description(r.oid, a.attnum), 200)
        ) ORDER BY r.schema_name, r.relname, a.attnum)
        FROM rel AS r
        JOIN pg_attribute AS a ON a.attrelid = r.oid AND a.attnum > 0 AND NOT a.attisdropped
        JOIN pg_type AS t ON t.oid = a.atttypid
        LEFT JOIN pg_attrdef AS ad ON ad.adrelid = a.attrelid AND ad.adnum = a.attnum
        LEFT JOIN LATERAL (
            -- Planner summaries only. Value lists are deliberately not selected.
            SELECT ps.null_frac, ps.n_distinct, ps.avg_width, ps.correlation
            FROM pg_stats AS ps
            WHERE ps.schemaname = r.schema_name AND ps.tablename = r.relname
              AND ps.attname = a.attname
            ORDER BY ps.inherited DESC LIMIT 1
        ) AS s ON true), '[]'),
    'constraints', COALESCE((
        SELECT json_agg(json_build_object(
            'schema', r.schema_name, 'table', r.relname, 'name', con.conname, 'kind', con.contype,
            'columns', (
                SELECT json_agg(a.attname ORDER BY k.ord)
                FROM unnest(con.conkey) WITH ORDINALITY AS k(attnum, ord)
                JOIN pg_attribute AS a ON a.attrelid = con.conrelid AND a.attnum = k.attnum),
            'ref_schema', fn.nspname, 'ref_table', fc.relname,
            'ref_columns', (
                SELECT json_agg(a.attname ORDER BY k.ord)
                FROM unnest(con.confkey) WITH ORDINALITY AS k(attnum, ord)
                JOIN pg_attribute AS a ON a.attrelid = con.confrelid AND a.attnum = k.attnum),
            'on_delete', CASE con.confdeltype WHEN 'a' THEN 'no action' WHEN 'r' THEN 'restrict'
                WHEN 'c' THEN 'cascade' WHEN 'n' THEN 'set null' WHEN 'd' THEN 'set default' END,
            'on_update', CASE con.confupdtype WHEN 'a' THEN 'no action' WHEN 'r' THEN 'restrict'
                WHEN 'c' THEN 'cascade' WHEN 'n' THEN 'set null' WHEN 'd' THEN 'set default' END,
            'validated', con.convalidated,
            -- NOT ENFORCED exists from version 18. Older servers have no such column.
            'enforced', COALESCE((to_jsonb(con) ->> 'conenforced')::boolean, true),
            'definition', pg_get_constraintdef(con.oid)
        ) ORDER BY r.schema_name, r.relname, con.conname)
        FROM rel AS r
        JOIN pg_constraint AS con ON con.conrelid = r.oid
        LEFT JOIN pg_class AS fc ON fc.oid = con.confrelid
        LEFT JOIN pg_namespace AS fn ON fn.oid = fc.relnamespace
        -- conparentid excludes internal clones created for partitioned references.
        WHERE con.contype IN ('p', 'u', 'f', 'c', 'x') AND con.conparentid = 0), '[]'),
    'indexes', COALESCE((
        SELECT json_agg(json_build_object(
            'schema', r.schema_name, 'table', r.relname, 'name', ic.relname, 'method', am.amname,
            'unique', i.indisunique, 'primary', i.indisprimary,
            'valid', i.indisvalid AND i.indisready, 'visible', true,
            'partial', i.indpred IS NOT NULL,
            'predicate', pg_get_expr(i.indpred, i.indrelid),
            'columns', (
                SELECT json_agg(json_build_object(
                    'name', pg_get_indexdef(i.indexrelid, k, true),
                    'desc', (i.indoption[k - 1] & 1) = 1,
                    'expression', i.indkey[k - 1] = 0) ORDER BY k)
                FROM generate_series(1, i.indnkeyatts) AS k),
            'include', COALESCE((
                SELECT json_agg(pg_get_indexdef(i.indexrelid, k, true) ORDER BY k)
                FROM generate_series(i.indnkeyatts + 1, i.indnatts) AS k), '[]'),
            'scans', usage.scans, 'bytes', usage.bytes,
            'definition', pg_get_indexdef(i.indexrelid)
        ) ORDER BY r.schema_name, r.relname, ic.relname)
        FROM rel AS r
        JOIN pg_index AS i ON i.indrelid = r.oid
        JOIN pg_class AS ic ON ic.oid = i.indexrelid
        JOIN pg_am AS am ON am.oid = ic.relam
        CROSS JOIN LATERAL (
            SELECT sum(pg_stat_get_numscans(t.relid))::bigint AS scans,
                   sum(pg_relation_size(t.relid))::bigint AS bytes
            FROM (SELECT pt.relid FROM pg_partition_tree(i.indexrelid) AS pt
                  WHERE pt.isleaf AND ic.relkind = 'I'
                  UNION ALL SELECT i.indexrelid WHERE ic.relkind = 'i') AS t(relid)
        ) AS usage), '[]'),
    'sequences', COALESCE((
        SELECT json_agg(json_build_object(
            'schema', r.schema_name, 'table', r.relname, 'column', a.attname,
            'name', sn.nspname || '.' || sc.relname,
            'column_type', format_type(a.atttypid, a.atttypmod),
            -- Percentage of the smaller of the sequence and column limits. Raw values are omitted.
            'used_pct', round(100.0 * ps.last_value / LEAST(ps.max_value,
                CASE a.atttypid WHEN 'int2'::regtype THEN 32767
                                WHEN 'int4'::regtype THEN 2147483647
                                ELSE 9223372036854775807 END)::numeric, 2)
        ) ORDER BY r.schema_name, r.relname, a.attname)
        FROM pg_depend AS d
        JOIN pg_class AS sc ON sc.oid = d.objid AND sc.relkind = 'S'
        JOIN pg_namespace AS sn ON sn.oid = sc.relnamespace
        JOIN rel AS r ON r.oid = d.refobjid
        JOIN pg_attribute AS a ON a.attrelid = d.refobjid AND a.attnum = d.refobjsubid
        JOIN pg_sequences AS ps ON ps.schemaname = sn.nspname AND ps.sequencename = sc.relname
        WHERE d.classid = 'pg_class'::regclass AND d.refclassid = 'pg_class'::regclass
          AND d.deptype IN ('a', 'i') AND ps.increment_by > 0), '[]')
);
COMMIT;
