-- dba audit profiling templates for MySQL 8.0.16+. Opt-in: unlike the snapshot, these read table data.
-- Replace every {{placeholder}} with backtick-quoted identifiers and delete the probes you do not need.
-- Each probe returns counts or JSON key names only, never row values. Run with a read-only account
-- on a replica or restored copy. MySQL has no TABLESAMPLE: bound large tables with a key-range
-- predicate in {{sample_filter}} (for example id BETWEEN 1 AND 200000) or {{child_filter}} on alias c,
-- or use TRUE for every row. A bounded sample can miss rare conflicts, so confirm a clean result on all
-- rows before relying on it for a constraint. Probes 4 and 5 scan every row.
SET SESSION TRANSACTION READ ONLY;
SET SESSION max_execution_time = 60000;

-- 1. Duplicate rows on a candidate business key. Any duplicate group blocks a UNIQUE constraint.
--    GROUP BY treats NULLs as equal; a MySQL UNIQUE index allows repeated NULLs. Filter NULL keys to match.
SELECT 'duplicate_key' AS probe, COUNT(*) AS duplicate_groups, COALESCE(SUM(n - 1), 0) AS surplus_rows
FROM (SELECT COUNT(*) AS n FROM {{table}} GROUP BY {{key_columns}} HAVING COUNT(*) > 1) AS d;

-- 2. Functional dependency: does {{determinant}} decide {{dependent}}? Zero conflicting values over
--    representative data suggests {{dependent}} belongs in a table keyed by {{determinant}}.
SELECT 'dependency' AS probe, COUNT(*) AS determinant_values, COALESCE(SUM(conflicting), 0) AS conflicting_values
FROM (
    SELECT COUNT(DISTINCT {{dependent}}) > 1
           OR COUNT({{dependent}}) BETWEEN 1 AND COUNT(*) - 1 AS conflicting
    FROM {{table}}
    WHERE {{determinant}} IS NOT NULL AND ({{sample_filter}})
    GROUP BY {{determinant}}
) AS g;

-- 3. Copied column drift with NULL-safe comparison. Intentional point-in-time copies should differ.
SELECT 'copy_drift' AS probe, COUNT(*) AS compared,
       COALESCE(SUM(NOT (c.{{copy_column}} <=> p.{{source_column}})), 0) AS mismatched
FROM {{child}} AS c
JOIN {{parent}} AS p ON p.{{parent_key}} = c.{{child_key}}
WHERE ({{child_filter}});

-- 4. Orphans before adding an inferred foreign key. Cast one side if the key types differ.
SELECT 'orphans' AS probe, COUNT(*) AS child_rows,
       COALESCE(SUM(NOT EXISTS (
           SELECT 1 FROM {{parent}} AS p WHERE p.{{parent_key}} = c.{{child_key}})), 0) AS orphan_rows
FROM {{child}} AS c
WHERE c.{{child_key}} IS NOT NULL;

-- 5. Exact NULLs, distinct values and width before NOT NULL, a narrower type or a column drop.
SELECT 'column_profile' AS probe, COUNT(*) AS total_rows, COUNT(*) - COUNT({{column}}) AS null_rows,
       COUNT(DISTINCT {{column}}) AS distinct_values, MAX(LENGTH({{column}})) AS max_bytes
FROM {{table}};

-- 6. Keys stored inside a JSON column. Keys that queries filter or join on are candidates for real,
--    typed and constrained columns.
SELECT 'json_keys' AS probe, k.json_key, COUNT(*) AS documents
FROM {{table}} AS t
JOIN JSON_TABLE(JSON_KEYS({{json_column}}), '$[*]' COLUMNS (json_key VARCHAR(255) PATH '$')) AS k
WHERE ({{sample_filter}})
GROUP BY k.json_key
ORDER BY documents DESC, k.json_key
LIMIT 50;
