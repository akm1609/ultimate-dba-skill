-- PostgreSQL 16 lab only. Use a fresh psql -X session in autocommit mode.
-- Revert only this migration's writes. Advance revisions to preserve concurrency tokens.
-- A conflict blocks recovery. Keep the ledger and reconcile before proceeding.
\set ON_ERROR_STOP on
SET lock_timeout = '500ms';
SET statement_timeout = '30s';
DO $restore$
DECLARE
    first_id integer;
    expected integer;
    restored integer;
BEGIN
    IF current_database() <> 'dba_lab' OR EXISTS (
        SELECT FROM dba_demo.order_state_v1 AS b
        LEFT JOIN dba_demo.orders AS o ON o.id = b.id
        WHERE o.revision IS DISTINCT FROM b.written_revision
           OR o.state IS DISTINCT FROM 'pending'
    ) THEN
        RAISE EXCEPTION 'Unexpected target or intervening write';
    END IF;

    FOR first_id IN REVERSE 901..1 BY 100 LOOP
        SELECT count(*) INTO expected FROM dba_demo.order_state_v1
        WHERE id BETWEEN first_id AND first_id + 99;
        WITH changed AS (
            UPDATE dba_demo.orders AS o
            SET state = b.old_state, revision = o.revision + 1
            FROM dba_demo.order_state_v1 AS b
            WHERE b.id BETWEEN first_id AND first_id + 99
              AND o.id = b.id AND o.revision = b.written_revision
              AND o.state = 'pending'
            RETURNING o.id
        )
        DELETE FROM dba_demo.order_state_v1 AS b USING changed AS c
        WHERE b.id = c.id;
        GET DIAGNOSTICS restored = ROW_COUNT;
        IF restored <> expected THEN
            RAISE EXCEPTION 'Rollback conflict at %', first_id;
        END IF;
        COMMIT;
        PERFORM pg_sleep(0.05);
    END LOOP;
END
$restore$;

BEGIN;
LOCK TABLE dba_demo.order_state_v1 IN ACCESS EXCLUSIVE MODE NOWAIT;
DO $verify$
BEGIN
    IF EXISTS (SELECT FROM dba_demo.order_state_v1) THEN
        RAISE EXCEPTION 'Unresolved changes remain';
    END IF;
END
$verify$;
-- ACCESS EXCLUSIVE on the empty, dedicated lab ledger only.
DROP TABLE dba_demo.order_state_v1 RESTRICT;
COMMIT;
