-- dba audit profiling templates for PostgreSQL. Opt-in: unlike the snapshot, these read table data.
-- Replace every {{placeholder}} with correctly quoted, schema-qualified identifiers and delete the
-- probes you do not need. Each probe returns counts or JSON key names only, never row values.
-- Run with a read-only role on a replica or restored copy. TABLESAMPLE SYSTEM samples whole pages:
-- fast but clustered. A sample can miss rare conflicts, so confirm a clean result on all rows
-- before relying on it for a constraint. Probes 4 and 5 scan every row.
\set ON_ERROR_STOP on
SET statement_timeout = '60s';
SET lock_timeout = '2s';
BEGIN TRANSACTION READ ONLY;

-- 1. Duplicate rows on a candidate business key. Any duplicate group blocks a UNIQUE constraint.
--    GROUP BY treats NULLs as equal; UNIQUE does not unless NULLS NOT DISTINCT. Filter NULL keys to match.
SELECT 'duplicate_key' AS probe, count(*) AS duplicate_groups, COALESCE(sum(n - 1), 0) AS surplus_rows
FROM (SELECT count(*) AS n FROM {{table}} GROUP BY {{key_columns}} HAVING count(*) > 1) AS d;

-- 2. Functional dependency: does {{determinant}} decide {{dependent}}? Zero conflicting values over
--    representative data suggests {{dependent}} belongs in a table keyed by {{determinant}}.
--    Conflicting values measure drift that a normalization must resolve first.
SELECT 'dependency' AS probe, count(*) AS determinant_values,
       count(*) FILTER (WHERE conflicting) AS conflicting_values
FROM (
    SELECT count(DISTINCT {{dependent}}) > 1
           OR count({{dependent}}) BETWEEN 1 AND count(*) - 1 AS conflicting
    FROM {{table}} TABLESAMPLE SYSTEM ({{sample_pct}})
    WHERE {{determinant}} IS NOT NULL
    GROUP BY {{determinant}}
) AS g;

-- 3. Copied column drift: how often does the child's copy differ from the parent's current value?
--    Intentional point-in-time copies (price paid, address shipped to) should differ over time.
SELECT 'copy_drift' AS probe, count(*) AS compared,
       count(*) FILTER (WHERE c.{{copy_column}} IS DISTINCT FROM p.{{source_column}}) AS mismatched
FROM {{child}} AS c TABLESAMPLE SYSTEM ({{sample_pct}})
JOIN {{parent}} AS p ON p.{{parent_key}} = c.{{child_key}};

-- 4. Orphans before adding an inferred foreign key. Cast one side if the key types differ.
SELECT 'orphans' AS probe, count(*) AS child_rows,
       count(*) FILTER (WHERE NOT EXISTS (
           SELECT FROM {{parent}} AS p WHERE p.{{parent_key}} = c.{{child_key}})) AS orphan_rows
FROM {{child}} AS c
WHERE c.{{child_key}} IS NOT NULL;

-- 5. Exact NULLs, distinct values and width before NOT NULL, a narrower type or a column drop.
SELECT 'column_profile' AS probe, count(*) AS total_rows, count(*) - count({{column}}) AS null_rows,
       count(DISTINCT {{column}}) AS distinct_values, max(octet_length(({{column}})::text)) AS max_bytes
FROM {{table}};

-- 6. Keys stored inside a JSON column. Keys that queries filter or join on are candidates for real,
--    typed and constrained columns.
SELECT 'json_keys' AS probe, k.key AS json_key, count(*) AS documents
FROM {{table}} AS t TABLESAMPLE SYSTEM ({{sample_pct}})
CROSS JOIN LATERAL jsonb_object_keys(CASE WHEN jsonb_typeof(({{json_column}})::jsonb) = 'object'
                                          THEN ({{json_column}})::jsonb ELSE '{}' END) AS k(key)
GROUP BY k.key
ORDER BY documents DESC, json_key
LIMIT 50;

COMMIT;
