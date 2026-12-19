-- PostgreSQL 16 lab only. Run with psql -X in autocommit mode.
-- Approved scope: fill NULL states for IDs 1..1000. Preserve prior state and revision.
-- Risk: short row locks, WAL and changed business state. Rollback: down.sql.
\set ON_ERROR_STOP on
SET lock_timeout = '500ms';
SET statement_timeout = '30s';
DO $guard$
BEGIN
    IF current_database() <> 'dba_lab' OR
       (SELECT count(*) FROM dba_demo.orders WHERE id BETWEEN 1 AND 1000) <> 1000 THEN
        RAISE EXCEPTION 'Unexpected target or cohort';
    END IF;
END
$guard$;

-- A name collision must stop the runner. Never adopt a prior change record blindly.
CREATE TABLE dba_demo.order_state_v1 (
    id bigint PRIMARY KEY CHECK (id BETWEEN 1 AND 1000),
    old_state text CHECK (old_state IS NULL),
    written_revision bigint NOT NULL
);

-- Each range commits independently. After interruption, inspect the ledger.
DO $backfill$
DECLARE
    first_id integer;
    updated_count integer;
BEGIN
    FOR first_id IN 1..1000 BY 100 LOOP
        WITH batch AS (
            SELECT id, state FROM dba_demo.orders
            WHERE id BETWEEN first_id AND first_id + 99 AND state IS NULL
            ORDER BY id FOR UPDATE
        ), changed AS (
            UPDATE dba_demo.orders AS o
            SET state = 'pending', revision = o.revision + 1
            FROM batch AS b WHERE o.id = b.id
            RETURNING o.id, b.state, o.revision
        )
        INSERT INTO dba_demo.order_state_v1 (id, old_state, written_revision)
        SELECT id, state, revision FROM changed;
        GET DIAGNOSTICS updated_count = ROW_COUNT;
        IF updated_count > 100 OR EXISTS (
            SELECT FROM dba_demo.orders
            WHERE id BETWEEN first_id AND first_id + 99 AND state IS NULL
        ) THEN
            RAISE EXCEPTION 'Batch validation failed at %', first_id;
        END IF;
        COMMIT;
        PERFORM pg_sleep(0.05);
    END LOOP;
END
$backfill$;

SELECT count(*) AS recorded_changes FROM dba_demo.order_state_v1;
