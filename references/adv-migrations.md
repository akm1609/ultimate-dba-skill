# Cross-engine migrations and live refactoring

## Define the move

Record source and target versions, editions, extensions, managed restrictions, topology, ownership, bytes and row counts by object, change rate, growth and longest transactions. Establish the maximum write pause, allowed data loss (RPO), recovery time (RTO), compatibility window and reconciliation tolerances. A downtime target needs rehearsal evidence.

Inventory schema and application dependencies in creation order. Include types, sequences, tables, constraints, indexes, partitions, generated fields, views, routines, triggers, jobs, grants, extensions, drivers, ORM mappings and SQL embedded in reports. Record unsupported features, owners and replacements. For an upgrade, test compatibility settings, old clients, restore format, optimizer regressions and changes to defaults.

| Condition | Approach | Evidence needed before committing |
| --- | --- | --- |
| Writes can pause through final load and validation | Quiesce all writers, take a consistent export, transform, load and reconcile | Timed full rehearsal including restore, index builds, checks and restart |
| Writes must continue during copy | Consistent snapshot paired with log-based change data capture (CDC) | Proven snapshot/log handoff, keys, ordering, log retention, catch-up rate and final write fence |
| In-place schema evolution | Native DDL if lock/rewrite budget permits, otherwise expand, synchronize, backfill, switch and contract | Exact version and operation support, mixed-client tests, retained old representation and rollback limits |

Estimate copy time at measured end-to-end throughput. For 600 GB at 100 MB/s the lower bound is 6,000 seconds in decimal units. With 12 million pending changes, 8,000 applied/s and 5,000 incoming/s, catch-up alone takes about 4,000 seconds at sustained rates. If apply cannot outpace incoming writes, revise the plan. Include verification and cutover time and reserve log capacity for interruptions.

## Build a conversion ledger

For each source object or column, give its target definition, transformation, loss or ambiguity, rejection policy, inverse if possible and test. Make the source and target dialect explicit on every code block. Translate behavior with fixtures.

| Area | Resolve before loading |
| --- | --- |
| Numbers and flags | Profile signed ranges, precision, scale, rounding, overflow, special values and all distinct flag values. Reject or quarantine outliers with a count and reason. |
| IDs and sequences | Preserve parent and child IDs consistently, including composite and tenant keys. Check identity overrides, sequence ownership, increments and ranges. Reserve a non-colliding next value after final replay, including previously allocated high-water marks. Test the next insert on a copy. |
| Text and binary | Compare encoding, length in bytes vs characters, case, accent, normalization, trailing spaces, empty strings and NULLs. Group staged values under the target collation to find new uniqueness collisions. Preserve LOB bytes separately from text conversion. |
| Time | Classify local wall time, date-only and instant. Pin session zones, calendars, fractional precision and invalid-date handling. Test DST gaps and overlaps, boundaries and defaults. |
| SQL and database logic | Translate upsert conflict semantics, concatenation with NULL, pagination and tie order, functions, procedural exceptions, transactions, isolation, generated fields and trigger effects. Review views, access roles and scheduled jobs before enabling them. |
| Physical layout | Redesign indexes, partitions and storage around target queries and plans. Validate enforcement and trusted state of imported constraints. Refresh statistics through an authorized change. |

### Example — MySQL 8.4 to PostgreSQL

Suppose `orders.id` is an externally supplied [unsigned BIGINT](https://dev.mysql.com/doc/refman/8.4/en/integer-types.html), `paid` is a nullable tiny integer and `placed_at` is a [DATETIME(6)](https://dev.mysql.com/doc/refman/8.4/en/datetime.html) documented as UTC wall time. Profile on a consistent copy. A full scan can be costly.

```sql
-- MySQL source
SELECT MIN(id), MAX(id), COUNT(*),
       COUNT(CASE WHEN paid NOT IN (0, 1) THEN 1 END) AS invalid_flags,
       COUNT(CASE WHEN paid IS NULL THEN 1 END) AS unknown_flags
FROM orders;
```

The [PostgreSQL bigint](https://www.postgresql.org/docs/current/datatype-numeric.html) range ends at 9223372036854775807. Check future allocations as well as current maxima. For the full unsigned domain use an exact decimal, reject fractional input before casting, and preserve exact IDs in drivers and exports. For this example, assume valid, non-null source times after staging.

| Source | Proposed PostgreSQL target | Enforced contract |
| --- | --- | --- |
| id | numeric(20,0) | Primary key with CHECK between 0 and 18446744073709551615 inclusive |
| paid | boolean | Nullable, only 0, 1 and NULL accepted at conversion |
| placed_at | timestamptz(6) | Required instant, UTC interpretation established at staging |

When generating the target schema, draw the proposed ER diagram first, then pair every forward script with rollback and evidence from a rehearsal.

Apply the same key type to references. Load only after accounting for invalid flags, dates and duplicate keys. For a typed staging row, `paid = 1` preserves NULL and maps valid 0/1 values. Use `placed_at AT TIME ZONE 'UTC'` for a staged timestamp **without** a zone only when the UTC contract is established. If the time zone is unknown, keep the raw value until resolved. Verify boundary IDs, null counts, fractional seconds and round trips through the application.

Other high-risk translations include [SQL Server rowversion](https://learn.microsoft.com/en-us/sql/t-sql/data-types/rowversion-transact-sql) (a change token, even when named timestamp), [Oracle's handling of empty strings](https://docs.oracle.com/en/database/oracle/oracle-database/19/sqlrf/Nulls.html) and SQLite mixed storage classes within one declared column. Profile actual values and preserve missing distinctions with an explicit representation if required.

## Copy and synchronize

1. Rehearse on a representative copy. Capture definitions and recovery points. Provision target capacity, roles, schemas and staging. Prevent duplicate triggers, side effects and jobs while loading. Define a strategy for FK cycles, generated values and schema drift.
2. Pair the consistent snapshot with a durable source commit position using the chosen connector's documented procedure. Retain changes from that position through validation. For a paused migration verify every writer is fenced. Without a reliable handoff, use a controlled pause or change the method.
3. Copy in bounded stable key ranges. Record snapshot ID, key bounds, counts, rejected rows and completion state. With no stable key, define a stable snapshot partition or reload boundary. Stage data so retry can replace just that range. Throttle on latency, locks, log space, lag and errors.
4. Replay inserts, updates, key changes and deletes, respecting commit order and transaction boundaries. Prevent an old snapshot row from overwriting a newer change or resurrecting a deletion. One option is to buffer changes until snapshot load completes. Persist the apply checkpoint with target writes or use a proven deduplication protocol. Test crashes between write and acknowledgement, duplicates and out-of-order delivery.
5. For an in-place change, establish synchronization **before** historical backfill. Make writes atomic or use durable replay with version checks. Backfill only still-eligible rows under concurrency. Verify both representations, switch reads gradually and maintain compatibility with old writers. For a shadow table account for inbound FKs, names, grants, sequences, dependencies and swap locks. Retire old storage in a separate authorized change.

## Prove equivalence and switch

- Compare the same logical snapshot or commit boundary. Reconcile counts per partition and tenant, key sets both ways, missing/extra rows, duplicate keys, NULL counts, min/max, exact totals by currency and business invariants. Validate foreign keys and reject counts. Compare normalized values by stable key, preserving scale, timestamps, encoding and NULL vs empty distinctions. Equal counts alone can hide substitutions. [Compare canonical exports](../scripts/compare_exports.py) when local Python and prepared files are available.
- Test old and new clients, representative routines, reports, permission boundaries, failover, peak load and query plans. Set explicit go/no-go gates, owners and deadlines. Require zero unexplained discrepancies for exact data. State any approved tolerance for approximate values.
- Freeze schema changes and fence every source writer including jobs. Drain in-flight transactions. Record the final commit position, replay through it and repeat final checks. A lag display of zero alone is insufficient. Confirm generators and constraints. Switch routing, recycle clients, run smoke checks, enable a single writer and monitor correctness, latency, errors, backlog and saturation.
- **Before target writes**, undo routing with the target fenced and resume the intact source after checks. **After target writes**, fence the target and account for every new commit via a rehearsed reverse path, compatible transformations, conflict handling and reconciliation before returning traffic. If impossible, keep the target authoritative and repair forward or invoke the agreed recovery plan with explicit data-loss implications. Restoring a pre-cutover backup alone loses later writes.
- Keep the source protected through the rollback window. Record the last reversible step, evidence, cleanup owner and retention deadline. Use the [script guide](adv-changes.md) for executable phases.

## Optional local comparison

From the skill folder run `python3 scripts/compare_exports.py source.jsonl target.jsonl` on separate, authorized UTF-8 exports from the same logical point. Each line is a JSON array like `["000042","12.50",null,""]`. Put a nonempty unique string key first, followed by at least one string or JSON null in fixed column order. Encode composite keys unambiguously. Sort strictly by the decoded key in Unicode code point order on both sides. Normalize decimals, zones and text per the conversion ledger before export. Keep NULL distinct from empty text.

The helper streams one row per side, reports only counts and exits 0 for equality, 1 for differences, 2 for invalid input. Verify expected nonzero counts separately. Two empty exports compare equal. It cannot prove export completeness, column meaning or snapshot alignment. Keep raw data local and follow the approved retention policy.
