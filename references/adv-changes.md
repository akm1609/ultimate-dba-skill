# Deployment and mandatory rollback

For **every** DDL, index, data migration or backfill, deliver the forward and rollback artifacts together. Match the user's runner (plain SQL, Flyway, Liquibase, framework migration or native API). Include file names and order, transaction boundaries, required privileges, timeouts, expected output and a stop condition. For design/refactoring, place the Mermaid ER diagram before DDL. Generate the scripts and rehearse on an isolated compatible fixture when possible. Never label an untested artifact deployable.

## Release checklist

| Artifact | Required content |
| --- | --- |
| Risk assessment | Engine/version, environment, affected objects and rows, reader/writer compatibility, lock levels and duration budget, rewrites, temporary space, WAL/redo, replica effects, data exposure/loss, point of no return and recovery owner |
| Preflight | Verify target identity, schema fingerprint, dependencies, row/key bounds, current definitions and grants, conflicting indexes and feature support. Capture a recovery point and prove restoration for destructive work. Set abort thresholds for locks, latency, errors, free space and lag. |
| Forward | Schema-qualify objects, bind values, enforce bounds and expected affected counts. Fail fast on unexpected state. Distinguish already applied from same name with wrong definition. Preserve old data, definitions and checkpoints for the rollback window. |
| Verify | Check definitions, index validity, constraint enforcement, changed keys, business totals, orphan/duplicate counts, old/new clients, plans, latency, locks and replica catch-up. Give each check an expected result and failure action. |
| Rollback | Give explicit target-specific rollback SQL or native commands in reverse dependency order. State trigger, deadline, compatibility and expected duration. Fence writers or use version guards. Keep pending recovery records on conflict. Include a plan for partial application and failed rollback. |
| Verify rollback | Compare to preflight, allowing for documented concurrent writes and version changes. Confirm restored behavior, grants, query plans, dependent objects, data and application health. Retain artifacts through the rollback window. |

Rehearse from a known starting state. Apply → verify → rollback → verify → reapply. Test duplicate execution, lock timeout, partial batches and an intervening writer. Record engine, fixture, commands, counts, failures and observed recovery time. A successful tiny fixture proves only the cases exercised. Require production-scale lock, timing and capacity evidence before claiming zero downtime. If any step is unavailable, say **untested, not ready for deployment** and give the exact missing test.

## Choose a reversible path

- **New objects and indexes** — confirm they did not exist before the change. Before removing them verify identity, definition, dependencies and absence of new data. Keep the old index until replacement plans and writes meet budgets. Restore previous definitions and grants for replaced routines or views.
- **Rename, type change or drop** — expand with a compatible representation, synchronize all writers, backfill, reconcile and switch reads. Keep the old form current until rollback expires. Validate reverse conversion for new values. Separate destructive cleanup and its recovery proof from deployment.
- **Data changes** — record stable keys, before-images, after-versions and migration ID durably with each batch. Use explicit upper and lower bounds, short transactions and a checkpoint. After each commit, sleep or throttle based on measured pressure. Limit retries and stop on drift. Never rely on OFFSET over changing rows. Restore only rows still at the migration version. Do not reverse an insert by a broad timestamp predicate.
- **Irreversible work** — flag lossy casts, truncation, purges, external side effects and post-cutover writes. A down script that recreates an empty column cannot restore its values. Provide an executable restore-to-isolated-target, selective replay and reconciliation path where supported. Without the necessary backups, keys or compatible inverse, block the irreversible step and offer a reversible staging change. Never fabricate recovery evidence.

## Engine-specific deployment decisions

- **PostgreSQL 16+** — [CREATE INDEX CONCURRENTLY](https://www.postgresql.org/docs/16/sql-createindex.html) and [DROP INDEX CONCURRENTLY](https://www.postgresql.org/docs/16/sql-dropindex.html) require separate nontransactional runner steps. Verify support for partitioned tables and constraint dependencies. Check `pg_index.indisvalid`, `indisready` and `pg_get_indexdef` before retrying or removing an invalid build. Budget for long snapshots, extra scans and disk usage.
- **PostgreSQL 19** — `REPACK (CONCURRENTLY)` replaces `VACUUM FULL` for live tables, and unenforced constraints need their own path. See the [PostgreSQL 19 guide](adv-postgresql19.md).
- **PostgreSQL deferred validation** — for a required column, align writers first. Stage a named `CHECK (col IS NOT NULL) NOT VALID` once updates can satisfy it. It applies to new and changed rows. Repair existing NULLs in bounded batches, then `VALIDATE CONSTRAINT` separately. A validated proof can let `SET NOT NULL` skip the scan. Keep the check until that statement completes. [ALTER TABLE](https://www.postgresql.org/docs/16/sql-altertable.html) still requires ACCESS EXCLUSIVE for adding this check, setting NOT NULL and removing the check. Validation uses SHARE UPDATE EXCLUSIVE. Never queue blocking DDL behind traffic. Use a staged replacement or schedule unavoidable exclusive steps on a quiesced target, with fail-fast lock limits. On rollback restore original nullability and remove only the new check before restoring authorized NULLs.
- **MySQL/InnoDB** — check the [operation matrix](https://dev.mysql.com/doc/refman/8.4/en/innodb-online-ddl-operations.html) before specifying ALGORITHM and LOCK. Require a supported online path, account for metadata locks and stop on unsupported options. Many [DDL operations commit implicitly](https://dev.mysql.com/doc/refman/8.4/en/implicit-commit.html).
- **SQL Server** — check version, edition, data types and restrictions for [online operations](https://learn.microsoft.com/en-us/sql/relational-databases/indexes/guidelines-for-online-index-operations). Account for schema locks, log growth and version storage. Bound waits. Inspect constraint trust after validation.
- **Oracle** — account for [implicit DDL commits](https://docs.oracle.com/en/database/oracle/oracle-database/19/sqlrf/COMMIT.html), invalidated dependents and edition-specific online redefinition. Capture old definitions and grants separately.
- **SQLite** — verify the library version and [supported ALTER operations](https://www.sqlite.org/lang_altertable.html). For a rebuild use a consistent backup including committed WAL contents, an isolated writer window and the documented recreation sequence. Preserve indexes, triggers and dependent views. Check foreign keys and integrity before release.
- **Distributed stores** — use the [store-specific guide](adv-stores.md) for version checks, TTLs, replay and compensation.

## PostgreSQL 16 rehearsal example

The lab has 1,100 orders, immutable IDs and a revision incremented on every write. No ID reuse, other writers, triggers or row filtering are allowed during the basic rehearsal. The migration creates a private ledger. The relationship below is logical so that deletion conflicts can be detected during recovery.

```mermaid
erDiagram
    orders ||..o| order_state_v1 : tracks
    orders {
        bigint id PK
        text state
        bigint revision
    }
    order_state_v1 {
        bigint id PK
        text old_state
        bigint written_revision
    }
```

- **Preflight** — in an isolated database named `dba_lab`, schema `dba_demo`, IDs 1 through 1100 start at revision 1. Every tenth state is shipped, the rest NULL. The dedicated ledger must be absent. Use fresh psql sessions with autocommit. From the source repository run `sh tests/postgres.sh` with Docker for the disposable fixture.
- **Forward** — [up.sql](../assets/postgresql/up.sql) processes ten 100-key ranges with 50 ms pauses. Only NULL states in IDs 1–1000 become pending. Expect 900 ledger entries, 900 updates and 200 unchanged rows. On interruption earlier ranges remain committed. Stop and inspect the ledger, then undo completed work before restarting.
- **Rollback** — [down.sql](../assets/postgresql/down.sql) checks versions, restores eligible states in bounded transactions, then removes the empty ledger. Expect 900 states restored, their revisions advanced to 3 and all other rows unchanged. A later write blocks reversal. Reconcile conflicting rows before retrying. Preserve outstanding ledger records after any partial rollback.
- **Data loss/risk assessment** — short row locks and log volume, changed business states and monotonic revision changes. The final ACCESS EXCLUSIVE lock targets only the lab ledger. The example cannot restore external effects or detect ID reuse. Never point it at a live system. Adapt bounds, writer contract, ledger protection and budgets before rehearsing a different workload.
