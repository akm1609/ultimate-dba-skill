# Performance architecture and SQL tuning

## Identify where the time goes

1. Define the metric at risk, such as p95 endpoint latency under peak concurrency, batch completion time, CPU saturation or writes per second. Compare the same interval, calls, concurrency, returned rows and cache state. Rank statements by total demand (frequency × work per call) and tail impact. A rare slow query and a cheap query issued millions of times call for different changes.
2. Separate application queueing, connection pool waits, network transfer and N+1 calls from server execution. Distinguish lock waits and long transactions from CPU, logical reads, physical I/O, log flushes, spills, replication pressure and hot keys. Use [diagnostics](adv-diagnostics.md) for workload evidence. An index may have little effect on time waiting for another transaction.
3. When inputs are missing, provide the safest useful rewrite under explicit assumptions first, then adapt the [diagnostic commands](adv-diagnostics.md) to the supplied query. Preserve an already optimal query if no justified rewrite exists. Collect exact SQL, parameter **types and representative distributions**, indexes with definitions, constraints, table sizes, statistics age, partitioning, plans and recent changes. Sanitize literals while retaining skew. Test common and rare values, empty results, largest tenant and peak write load. If only SQL is available, offer ranked hypotheses and the smallest plan or measurement that can distinguish them.

## Read the plan

Start with an existing plan or an estimate. Use authorized, bounded execution on a representative copy for runtime evidence. Confirm what the tool will execute, especially for DML or functions.

| Engine | Collect and interpret |
| --- | --- |
| PostgreSQL | [EXPLAIN](https://www.postgresql.org/docs/current/sql-explain.html) with `(FORMAT JSON)` for estimates. `(ANALYZE, BUFFERS, TIMING OFF)` executes and reports actual rows and buffer activity. Check loops, rows removed, heap fetches on index-only scans, sort spills, hash batches and pruning. Shared reads alone do not prove a physical disk bottleneck. |
| MySQL | [EXPLAIN FORMAT=JSON](https://dev.mysql.com/doc/refman/8.4/en/explain.html) for estimated access type, key parts, rows and attached conditions. On supported versions, `EXPLAIN ANALYZE` runs the query. Check loops, sort volume, temporary tables and index condition pushdown. Filesort can run in memory. |
| SQL Server | [SET SHOWPLAN_XML ON](https://learn.microsoft.com/en-us/sql/t-sql/statements/set-showplan-xml-transact-sql) in its own batch in a dedicated session for estimates, then OFF in its own batch. Actual plans and `STATISTICS IO, TIME` require execution. Check residual predicates, repeated lookups, implicit conversions, memory grants, spills, waits and plans for different parameters. |
| Oracle | Prefer an authorized cached cursor via [DBMS_XPLAN.DISPLAY_CURSOR](https://docs.oracle.com/en/database/oracle/oracle-database/19/arpls/DBMS_XPLAN.html). Identify SQL ID and child cursor. Use `ALLSTATS LAST` when row-source statistics were collected. Compare Starts, E-Rows, A-Rows and buffers. `EXPLAIN PLAN` writes a plan table and may differ from the runtime cursor. |
| SQLite | [EXPLAIN QUERY PLAN](https://www.sqlite.org/eqp.html) shows loop nesting, SCAN/SEARCH, covering indexes and temporary B-trees. Measure elapsed time separately. Check the SQLite library version used by the application. |
| MongoDB | `explain("queryPlanner")` for the plan, `explain("executionStats")` to run it and count keys and documents examined per result. Reading order and stage names are in the [MongoDB guide](adv-mongodb.md). |

Trace from the leaf inputs to the result. Find the **first material divergence** in cardinality or work, then show how it propagates. Normalize per-loop vs total counters. For example, 400 rows per inner scan over 5,000 loops means about 2 million rows processed. Avoid summing inclusive parent and child time. Compare estimates with actuals on the same basis. Check statistics, correlated columns, skew, join fan-out and parameter sensitivity before forcing a plan. A scan can be best for a small table or a broad result. A seek with many lookups can cost more.

## Preserve semantics when rewriting

- Prefer predicates usable by the target access path. For a date filter, bind typed lower and exclusive upper bounds in the intended time zone. Use consecutive local midnights converted to instants for a business day crossing a daylight-saving change. Check casts, collation and expression indexes before attributing a scan to a function.
- Check multiplicity before replacing a join with `EXISTS` or the reverse. Inspect NULLs on both sides of `NOT IN`. Prove branches are disjoint, including NULL cases, before using `UNION ALL` to split an OR. Pre-aggregate large child sets only at the intended join grain. Compare repeated probes with a grouped CTE or window function. For top-one-per-group, define deterministic tie-breaking and test groups with no match.
- Reduce rows and projected width early where legal. Verify optimizer behavior for CTEs, correlated lookups and pushed filters. For large exports, compare streaming or batching with repeated queries. Avoid introducing a round trip per key.
- Compare output **multisets** in both directions on the same snapshot, including duplicate counts, NULLs, types, precision and column order. Compare ordered sequences where ordering is promised. For writes, compare changed keys, values, trigger effects and errors in isolation.

## Choose the smallest useful index set

For each hot query, list equality predicates, join direction, ranges, required sort and limit, projected columns and expected selectivity. Inventory actual indexes, including constraint-backed ones, key directions, filters, expressions, collations and included columns.

1. Start with Equality → Sort → Range (ESR) for ordered top-N queries on a compound index. For B-trees try stable equality keys first. Order those keys for reuse by other queries and tenant scope. Compare narrowing a range early with preserving order for early termination. Later columns may still help filtering or coverage. Verify the chosen path.
2. Consider a partial/filtered index if a small subset dominates and the optimizer can establish the predicate for real prepared queries. Evaluate expression or generated-column indexes for fixed transformations. For PostgreSQL consider BRIN for large physically correlated ranges and GIN for supported containment operators. Match operator class to predicate.
3. Add included columns where supported only if saved lookups justify extra bytes and update churn. Estimate build time, space, lock window, log and replica load, sustained writes and cache cost. A wider index sharing a prefix may have different uniqueness, ordering, filtering or read cost.
4. Return ranked candidates with target DDL, the query served, expected plan change, costs, rejected alternatives and validation criteria. Include the option of no new index. Check usage windows, constraints and periodic jobs before proposing removal. Supply a [change and recovery plan](adv-changes.md) for DDL.

### Example — latest orders per tenant

For PostgreSQL, assume non-null immutable timestamps, unique IDs per tenant and a client that can accept a cursor. Use the last pair from the previous page. Omit the cursor predicate for page one.

```sql
SELECT order_id, created_at, total
FROM orders
WHERE tenant_id = $1
  AND (created_at, order_id) < ($2, $3)
ORDER BY created_at DESC, order_id DESC
LIMIT 50;
```

Test a B-tree on `orders (tenant_id, created_at DESC, order_id DESC)` against existing paths. A timestamp-only cursor skips ties. Compare a backward scan of an existing ascending index before building. Consider `INCLUDE (total)` only if lookup savings outweigh frequent changes to totals. A cursor changes the API for arbitrary page jumps. If users need a repeatable export during writes, define a snapshot or stable high-water boundary and update/delete policy.

## Decide whether to ship

Compare baseline, rewrite alone, index alone and the combination when feasible. Use repeated runs with the same dataset, parameter mix and concurrency, separating cold and warm results. Report measured p50/p95, throughput, rows read and returned, logical reads, spills and write impact as available. Include a competing query and update workload. State the acceptance and rollback thresholds, the observation window and which measurements remain outstanding. Do not invent benchmark results.
