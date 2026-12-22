# PostgreSQL 19: what changes the advice

PostgreSQL 19 was released on 2026-11-19 ([release notes](https://www.postgresql.org/docs/19/release-19.html)). Use this when the target or upgrade destination is 19. Confirm with `SHOW server_version_num`: older servers reject most of the syntax here. Statements marked ✓ were run on 19.0. Managed services can lag or disable features, so check the provider.

## Do not assume

These are often expected in 19 but **fail with a syntax error on 19.0** ✓: `GROUP BY ALL`, `ALTER TABLE ... MERGE PARTITIONS`, `ALTER TABLE ... SPLIT PARTITION` and `UPDATE ... FOR PORTION OF`-style temporal DML (absent from the documented syntax). To merge or split partitions, build the new partition, copy in batches, then detach and attach. Temporal keys (`WITHOUT OVERLAPS`, `PERIOD`) do exist.

## Remove bloat without a long lock

`REPACK` replaces `VACUUM FULL` and `CLUSTER`. Plain `REPACK` still holds ACCESS EXCLUSIVE throughout. The concurrent form ✓ works under SHARE UPDATE EXCLUSIVE and takes ACCESS EXCLUSIVE only for the final swap:

```sql
SET lock_timeout = '5s';                       -- the final swap still queues behind long transactions
REPACK (CONCURRENTLY, VERBOSE) shop.orders;    -- add USING INDEX name to order the rows
SELECT * FROM pg_stat_progress_repack;         -- from another session
```

- **Requires** a primary key or index-based replica identity ✓, the `MAINTAIN` privilege, a free slot in `max_repack_replication_slots` (default 5 ✓), and free disk for a full copy of the table and its indexes. It worked with `wal_level = replica` ✓.
- **Refuses** to run in a transaction block ✓, and on partitioned parents, unlogged tables, materialized views and system catalogs. Repack partitions one at a time. Use a nontransactional migration step.
- **Watch** WAL and replica lag, and vacuum held back for the whole run. Avoid other DDL on the table. A transaction with an older snapshot can see the table as **empty** after the swap, so finish repeatable-read jobs and dumps first.
- **Rollback** — cancelling leaves the original table in place. After the swap there is nothing to reverse, and no data changes. Fix the cause of the bloat first (autovacuum settings, long transactions), and prefer plain `VACUUM` when the space will be reused.

On 18 and older use the pg_repack extension or a staged copy.

## Constraints that are not enforced

`NOT ENFORCED` foreign keys and checks (from 18) document a rule without checking it: bad rows are accepted ✓. `VALIDATE CONSTRAINT` fails on them ✓. In 19, `ALTER TABLE t ALTER CONSTRAINT c ENFORCED` works for checks as well as foreign keys, and verifies every row. It takes **ACCESS EXCLUSIVE** on the table, plus SHARE ROW EXCLUSIVE on the referenced table for a foreign key ✓. On a large live table do this instead: count violations, repair them, add a second constraint as `NOT VALID`, validate it, then drop the unenforced one. Find them with `SELECT conrelid::regclass, conname FROM pg_constraint WHERE NOT conenforced`.

## Tune queries

- `EXPLAIN (ANALYZE, IO)` ✓ adds read-ahead activity to each scan.
- The planner can aggregate before a join (`enable_eager_aggregate`, on by default ✓) and turns more `NOT IN` into anti joins when no NULLs are possible. Recheck old rewrites that did this by hand.
- **JIT is off by default** ✓. Large analytical queries may slow down after an upgrade. Compare with `SET jit = on` before changing the server.
- `pg_plan_advice` ✓ can pin a plan: `EXPLAIN (PLAN_ADVICE)` prints advice, `pg_plan_advice.advice` applies it, and the output says whether it matched. `pg_stash_advice` stores it per query ID. Use it to stop an incident or to survive an upgrade, with an owner and a removal date. Fix statistics and indexes as the real cure.
- `INSERT ... ON CONFLICT (k) DO SELECT [FOR UPDATE] RETURNING *` ✓ returns the existing row. It replaces the no-op `DO UPDATE SET k = excluded.k` trick, which writes a dead row each time.

## Diagnose

| Question | Look at |
| --- | --- |
| Which lock types cost time? | `pg_stat_lock` ✓ (waits, wait time, fast-path overflows). `log_lock_waits` is now on by default ✓ |
| Why was this table (not) vacuumed? | `pg_stat_autovacuum_scores` ✓: score per reason, and whether vacuum or analyze is due |
| Is vacuum too slow on a huge table? | `autovacuum_max_parallel_workers` is 0 by default ✓. Raise it, then set the table's `autovacuum_parallel_workers` |
| Are statistics old enough to judge an index? | `stats_reset` now exists per table and per index |

## Upgrade to 19

Rehearse with `pg_upgrade --check` on a copy, then compare plans and results. Items that block or change behavior:

- **Block the upgrade** — btree_gist indexes on `inet` or `cidr`, line breaks in database, role or tablespace names, and `MULE_INTERNAL` databases. Dumps made by an older pg_dump with `standard_conforming_strings = off` do not load. RADIUS login is gone.
- **Reindex after it** — full-text search and pg_trgm indexes, and recompute stored `tsvector` columns, because character classification changed. Also indexes built on fuzzystrmatch functions.
- **Capacity** — `max_locks_per_transaction` defaults to 128 ✓, but one unit now holds half as much. **Double any value you set yourself.**
- **Behavior** — `json_array()` over no rows returns `[]`, not NULL. MD5 passwords log a warning. `io_workers` is replaced by `io_min_workers` and `io_max_workers`. `default_toast_compression` is lz4 ✓.
- **Monitoring** — wait events `BufferPin` and `BufferContent` were renamed, and `sync_error_count` became `sync_table_error_count`. Update dashboards and alerts. `log_autovacuum_min_duration` no longer covers analyze: set `log_autoanalyze_min_duration`.
- **Logical replication cutover** — publications can include `FOR ALL SEQUENCES` ✓ and subscribers can refresh them, which removes the manual sequence step when **both** sides are 19. From an older publisher, still set sequences by hand before opening writes.

Failback after new writes needs a rehearsed reverse replication path. `pg_upgrade --link` makes the old cluster unsafe to start once the new one has run. PostgreSQL 14 reached end of life on 2026-11-12.
