-- dba schema snapshot for MySQL 8.0.16+. Read-only. Output: one JSON document for the current database.
--
-- Captures names, types, keys, constraints, indexes, size estimates and AUTO_INCREMENT usage as a
-- percentage. It never selects row values and skips column histograms, which contain values.
-- MySQL keeps no per-column null or distinct statistics here, so the stats-based checks need the
-- profile probes. Row estimates, sizes and comments can be business-sensitive. Review before sharing.
--
-- Run with a read-only account, preferably on a replica, and save stdout:
--   mysql --batch --raw --skip-column-names --database=app < snapshot_mysql.sql > snapshot.json
-- TABLE_ROWS is an InnoDB estimate. Expiry 0 asks for current statistics instead of cached values.
SET SESSION group_concat_max_len = 1048576;
SET SESSION information_schema_stats_expiry = 0;
SET SESSION TRANSACTION READ ONLY;
SELECT JSON_OBJECT(
    'format', 'dba-schema-snapshot/1',
    'engine', 'mysql',
    'version', VERSION(),
    'captured_at', DATE_FORMAT(UTC_TIMESTAMP(), '%Y-%m-%dT%H:%i:%sZ'),
    'stats_since', NULL,
    'in_recovery', NULL,
    'tables', (SELECT COALESCE(JSON_ARRAYAGG(obj), JSON_ARRAY()) FROM (
        SELECT JSON_OBJECT(
            'schema', t.TABLE_SCHEMA, 'name', t.TABLE_NAME,
            'kind', IF(t.CREATE_OPTIONS LIKE '%partitioned%', 'partitioned', 'table'),
            'rows', t.TABLE_ROWS, 'bytes', t.DATA_LENGTH + t.INDEX_LENGTH,
            'partitions', (SELECT NULLIF(COUNT(*), 0) FROM information_schema.PARTITIONS AS p
                           WHERE p.TABLE_SCHEMA = t.TABLE_SCHEMA AND p.TABLE_NAME = t.TABLE_NAME
                             AND p.PARTITION_NAME IS NOT NULL),
            'analyzed', NULL, 'storage_engine', t.ENGINE, 'collation', t.TABLE_COLLATION,
            'comment', NULLIF(LEFT(t.TABLE_COMMENT, 200), '')) AS obj
        FROM information_schema.TABLES AS t
        WHERE t.TABLE_SCHEMA = DATABASE() AND t.TABLE_TYPE = 'BASE TABLE') AS x),
    'columns', (SELECT COALESCE(JSON_ARRAYAGG(obj), JSON_ARRAY()) FROM (
        SELECT JSON_OBJECT(
            'schema', c.TABLE_SCHEMA, 'table', c.TABLE_NAME, 'name', c.COLUMN_NAME,
            'position', c.ORDINAL_POSITION, 'type', c.COLUMN_TYPE, 'base_type', c.COLUMN_TYPE,
            'type_kind', 'base', 'nullable', c.IS_NULLABLE = 'YES', 'default', c.COLUMN_DEFAULT,
            'identity', c.EXTRA LIKE '%auto_increment%', 'generated', c.GENERATION_EXPRESSION <> '',
            'charset', c.CHARACTER_SET_NAME,
            'null_frac', NULL, 'n_distinct', NULL, 'avg_width', NULL, 'correlation', NULL,
            'comment', NULLIF(LEFT(c.COLUMN_COMMENT, 200), '')) AS obj
        FROM information_schema.COLUMNS AS c
        JOIN information_schema.TABLES AS t
          ON t.TABLE_SCHEMA = c.TABLE_SCHEMA AND t.TABLE_NAME = c.TABLE_NAME
        WHERE c.TABLE_SCHEMA = DATABASE() AND t.TABLE_TYPE = 'BASE TABLE') AS x),
    'constraints', (SELECT COALESCE(JSON_ARRAYAGG(obj), JSON_ARRAY()) FROM (
        SELECT JSON_OBJECT(
            'schema', tc.TABLE_SCHEMA, 'table', tc.TABLE_NAME, 'name', tc.CONSTRAINT_NAME,
            'kind', CASE tc.CONSTRAINT_TYPE WHEN 'PRIMARY KEY' THEN 'p' WHEN 'UNIQUE' THEN 'u'
                                            WHEN 'FOREIGN KEY' THEN 'f' ELSE 'c' END,
            -- GROUP_CONCAT keeps key order, which JSON_ARRAYAGG does not guarantee.
            'columns', (
                SELECT CAST(CONCAT('[', GROUP_CONCAT(JSON_QUOTE(k.COLUMN_NAME)
                                   ORDER BY k.ORDINAL_POSITION SEPARATOR ','), ']') AS JSON)
                FROM information_schema.KEY_COLUMN_USAGE AS k
                WHERE k.CONSTRAINT_SCHEMA = tc.CONSTRAINT_SCHEMA AND k.TABLE_NAME = tc.TABLE_NAME
                  AND k.CONSTRAINT_NAME = tc.CONSTRAINT_NAME),
            'ref_schema', rc.UNIQUE_CONSTRAINT_SCHEMA, 'ref_table', rc.REFERENCED_TABLE_NAME,
            'ref_columns', (
                SELECT CAST(CONCAT('[', GROUP_CONCAT(JSON_QUOTE(k.REFERENCED_COLUMN_NAME)
                                   ORDER BY k.ORDINAL_POSITION SEPARATOR ','), ']') AS JSON)
                FROM information_schema.KEY_COLUMN_USAGE AS k
                WHERE k.CONSTRAINT_SCHEMA = tc.CONSTRAINT_SCHEMA AND k.TABLE_NAME = tc.TABLE_NAME
                  AND k.CONSTRAINT_NAME = tc.CONSTRAINT_NAME AND k.REFERENCED_COLUMN_NAME IS NOT NULL),
            'on_delete', LOWER(rc.DELETE_RULE), 'on_update', LOWER(rc.UPDATE_RULE),
            'validated', NULL, 'definition', cc.CHECK_CLAUSE) AS obj
        FROM information_schema.TABLE_CONSTRAINTS AS tc
        LEFT JOIN information_schema.REFERENTIAL_CONSTRAINTS AS rc
          ON rc.CONSTRAINT_SCHEMA = tc.CONSTRAINT_SCHEMA AND rc.TABLE_NAME = tc.TABLE_NAME
         AND rc.CONSTRAINT_NAME = tc.CONSTRAINT_NAME
        LEFT JOIN information_schema.CHECK_CONSTRAINTS AS cc
          ON tc.CONSTRAINT_TYPE = 'CHECK' AND cc.CONSTRAINT_SCHEMA = tc.CONSTRAINT_SCHEMA
         AND cc.CONSTRAINT_NAME = tc.CONSTRAINT_NAME
        WHERE tc.TABLE_SCHEMA = DATABASE()) AS x),
    'indexes', (SELECT COALESCE(JSON_ARRAYAGG(obj), JSON_ARRAY()) FROM (
        SELECT JSON_OBJECT(
            'schema', s.TABLE_SCHEMA, 'table', s.TABLE_NAME, 'name', s.INDEX_NAME,
            'method', LOWER(MAX(s.INDEX_TYPE)), 'unique', MAX(s.NON_UNIQUE) = 0,
            'primary', s.INDEX_NAME = 'PRIMARY', 'valid', TRUE, 'visible', MAX(s.IS_VISIBLE) = 'YES',
            'partial', FALSE, 'predicate', NULL,
            'columns', CAST(CONCAT('[', GROUP_CONCAT(JSON_OBJECT(
                    'name', CASE WHEN s.COLUMN_NAME IS NULL THEN s.EXPRESSION
                                 WHEN s.SUB_PART IS NULL THEN s.COLUMN_NAME
                                 ELSE CONCAT(s.COLUMN_NAME, '(', s.SUB_PART, ')') END,
                    'desc', s.COLLATION = 'D', 'expression', s.COLUMN_NAME IS NULL)
                ORDER BY s.SEQ_IN_INDEX SEPARATOR ','), ']') AS JSON),
            'include', JSON_ARRAY(), 'scans', NULL, 'bytes', NULL, 'definition', NULL) AS obj
        FROM information_schema.STATISTICS AS s
        WHERE s.TABLE_SCHEMA = DATABASE()
        GROUP BY s.TABLE_SCHEMA, s.TABLE_NAME, s.INDEX_NAME) AS x),
    'sequences', (SELECT COALESCE(JSON_ARRAYAGG(obj), JSON_ARRAY()) FROM (
        SELECT JSON_OBJECT(
            'schema', c.TABLE_SCHEMA, 'table', c.TABLE_NAME, 'column', c.COLUMN_NAME, 'name', NULL,
            'column_type', c.COLUMN_TYPE,
            -- Percentage of the column's limit. The raw counter is omitted.
            'used_pct', ROUND((t.AUTO_INCREMENT - 1) / (
                CASE CONCAT(c.DATA_TYPE, IF(c.COLUMN_TYPE LIKE '%unsigned%', ' unsigned', ''))
                    WHEN 'tinyint' THEN 127 WHEN 'tinyint unsigned' THEN 255
                    WHEN 'smallint' THEN 32767 WHEN 'smallint unsigned' THEN 65535
                    WHEN 'mediumint' THEN 8388607 WHEN 'mediumint unsigned' THEN 16777215
                    WHEN 'int' THEN 2147483647 WHEN 'int unsigned' THEN 4294967295
                    WHEN 'bigint' THEN 9223372036854775807 ELSE 18446744073709551615 END) * 100, 2)) AS obj
        FROM information_schema.COLUMNS AS c
        JOIN information_schema.TABLES AS t
          ON t.TABLE_SCHEMA = c.TABLE_SCHEMA AND t.TABLE_NAME = c.TABLE_NAME
        WHERE c.TABLE_SCHEMA = DATABASE() AND c.EXTRA LIKE '%auto_increment%'
          AND t.AUTO_INCREMENT IS NOT NULL) AS x)
) AS snapshot;
