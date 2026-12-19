# High concurrency and availability

## Define and budget the burst

Record peak arrival rate, burst duration, concurrent clients, read/write ratio, skew by key, transaction duration, retry rate, freshness and p95/p99 latency targets. Distinguish end-to-end and server time. For a stable workload, 10,000 database transactions/s × 8 ms mean database occupancy implies about 80 in flight on average. Size with measured queueing, peak variance and failover headroom. Increasing connection count can worsen saturation.

Map the path from pool through locks, execution, log flush, replication and response. Measure acquisition time, queue depth, lock chains, deadlocks, buffer reads, WAL/redo, commit latency, replica lag and rejected work during bursts. Bound queues, shed optional work, use deadlines and limit concurrent expensive queries. Design retry budgets so overload cannot multiply requests without limit.

## Protect write invariants

- State the anomaly that matters. Under READ COMMITTED check read-then-write races and changing snapshots. Under REPEATABLE READ check write skew, phantoms and engine-specific locking or snapshots. For SERIALIZABLE budget for blocking or serialization aborts. Compare the deployed engine's semantics with [PostgreSQL isolation behavior](https://www.postgresql.org/docs/16/transaction-iso.html) before translating a design.
- Prefer uniqueness, an atomic guarded write or a short row lock over read-check-write in separate transactions. For inventory, require a positive quantity and condition the debit on available stock in the same statement. Check affected rows. Tie the reservation and a unique request ID to the debit atomically. On an ambiguous commit, look up that request before retrying. A refund must compensate the original reservation once.
- Touch keys in a consistent order, keep network calls outside locks, index the lookup path and cap lock and statement waits. On a retryable abort, roll back and retry the **whole transaction** with bounded exponential backoff and jitter. Never replay non-idempotent external effects blindly. Investigate recurring deadlocks from the actual wait graph.
- For queues on supported engines, claim a bounded ordered set with [FOR UPDATE SKIP LOCKED](https://www.postgresql.org/docs/16/sql-select.html), record a worker token and lease in the same short transaction, then commit before processing. Fence stale completions using the token. Reclaim expired leases, cap retries and monitor starvation. Skipped rows make results incomplete. Do a final sweep for migrations.
- For MVCC pressure, correlate old snapshots, idle transactions, replication slots, churn, vacuum progress and table/index growth. On PostgreSQL compare estimated dead tuples and last autovacuum against change rates. Test per-table vacuum thresholds and cost budgets on busy tables. On InnoDB inspect purge backlog and long transactions. Rewrites require a separate change plan.

## Distribute load

- **Connections.** Set a server-wide budget across instances, pools, jobs and admin reserve. Measure checkout waits and reuse. With [PgBouncer transaction pooling](https://www.pgbouncer.org/features.html) check session SET, temporary objects, advisory locks, LISTEN and prepared statement support against the configured version. Check transaction pinning and session state with [ProxySQL multiplexing](https://proxysql.com/documentation/multiplexing/).
- **Replicas.** Classify reads by allowed staleness. Route immediately consistent reads to the writer or a replica proven caught up to the commit position. Set lag thresholds and capacity-aware fallback. Test stale routing, promotion, reconnects, old-writer fencing and failback. State what an acknowledged write survives under the configured replication mode.
- **Cache.** For cache-aside define the authoritative store, tenant-aware keys, expiry with jitter, invalidation after commit and protection against stale repopulation. For write-through define acknowledgement order, partial-failure repair and durability. Coalesce concurrent misses per key, limit refresh work and use bounded stale serving only where permitted. Test hot-key expiry, cold startup and total cache loss. Keep inventory checks and financial decisions authoritative.
- **Physical scale.** Use the [modeling guide](adv-modeling.md) to test partition pruning and shard-key skew. Hashing a hot tenant to one shard preserves the hotspot. Consider sub-buckets with a bounded merge cost or isolating that tenant.

## Prove it under load

Replay representative traffic at steady state, peak, sustained overload and recovery. Include simultaneous conflicting writes, cache expiry, replica lag and a lost response after commit. Compare accepted throughput, p50/p95/p99, pool waits, lock time, retry amplification, lost or duplicate effects and time to recover. Give explicit thresholds, a stop condition and a rollback route for each configuration or routing change. Limit disruptive tests to an authorized isolated environment.
