# Distributed and non-relational stores

Choose by invariants and access pattern. Record the actual topology, partition placement, consistency and durability settings. Show a logical Mermaid ER diagram before schema definitions and a separate physical key/document layout. Label constraints enforced in code. Use native APIs, commands or DDL and pair changes with [rollback and reconciliation](adv-changes.md).

## DynamoDB

- Model each access pattern with table or index, partition key, sort condition, order, projected attributes, item size and expected read/write units. For tenant orders, consider PK `TENANT#t#DAY#d` and SK `instant#orderId`. A busy tenant-day can be hot. Consider write buckets only with a bounded fan-out, merge and pagination plan. Check [partition key distribution](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/bp-partition-key-design.html) on every index.
- Compare Query and Scan, consumed capacity, evaluated vs returned items, pagination, throttling and hot keys. Filters applied after reads can still consume significant capacity. Price GSI projections and write amplification. [GSI reads are eventually consistent](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/HowItWorks.ReadConsistency.html). For read-after-write use an appropriate base-key read and verify regional guarantees.
- Use conditional writes with a version or request ID and transactions when invariants span items. [TTL removal is asynchronous](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/TTL.html). Enforce expiry at read/write time if required. For repartitioning build a new table, pair a consistent export with captured changes and retention coverage, validate deletes, drain and switch. Keep reverse mapping and replay before switching back.

## MongoDB

Use the [MongoDB guide](adv-mongodb.md) for modeling, indexes, problems that appear only under load, explain output, audits, plan checks and reversible changes.

## Redis

- Determine whether Redis is a cache or the system of record. Specify key prefixes, data structures, per-key size, cluster slots for multi-key commands, memory headroom, eviction, persistence and failover loss budget. Check `INFO memory`, `INFO stats`, `INFO replication`, `INFO commandstats` and sanitized slow-command evidence. Look for evictions, expensive commands, large values, hot keys and network round trips. Pipeline bounded independent requests.
- [Cache-aside](https://redis.io/docs/latest/develop/use-cases/cache-aside/) needs a miss budget and stampede protection. Use versioned keys, one refresher per key and bounded expiry. Test cache loss against origin capacity. [Asynchronous replication](https://redis.io/docs/latest/operate/oss_and_stack/management/replication/) can lose acknowledged writes on failover.
- [MULTI/EXEC has no transaction rollback](https://redis.io/docs/latest/develop/using-commands/transactions/). Prepare compensation with original value, version and remaining expiry. Avoid resurrecting expired keys. For rekeying use a versioned namespace and incremental [SCAN](https://redis.io/docs/latest/commands/scan/) with duplicate-safe processing and concurrent-write handling. A cache may be rebuilt from the origin. An authoritative store needs tested persistence and replay.

## ClickHouse

- Define analytical grain, retention, arrival order and common filters. For MergeTree, choose [ORDER BY and sparse primary key](https://clickhouse.com/docs/best-practices/choosing-a-primary-key) for pruning, compression and locality. These do not enforce relational uniqueness. Choose [partition boundaries](https://clickhouse.com/docs/best-practices/choosing-a-partitioning-key) for lifecycle and merge behavior. High-cardinality partitions and tiny inserts can multiply active parts.
- Inspect `EXPLAIN indexes = 1 SELECT ...` on supported versions, read rows/bytes in `system.query_log`, active parts in `system.parts`, merge pressure, replication queues and distributed fan-out. Compare batching, ordering, projections and materialized aggregates against insert and merge costs.
- For [ReplacingMergeTree](https://clickhouse.com/docs/engines/table-engines/mergetree-family/replacingmergetree) define stable sorting keys, version and delete policy. Background merges may leave multiple versions visible. Test query-time deduplication and its cost. Keep versions intended to merge in the same partition. Reconcile late events and corrections in dependent views.
- For large changes compare a replacement table or partition with [mutations](https://clickhouse.com/docs/best-practices/avoid-mutations). Verify visibility, mutations, replicas and materialized-view effects before routing traffic. Retain old parts or source events for recovery and account for writes after the switch.

For any cross-store move, state which source guarantees the destination cannot represent. Supply a compensating design or flag a blocker. Use the [migration guide](adv-migrations.md) for cutover and failback.
