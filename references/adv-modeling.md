# Modeling for scale

## Conceptual → logical → physical

Move from business entities and lifecycle to keys and 1:1, 1:N or M:N relationships, then to engine-specific storage, partitions and access paths. For OLTP start in third normal form (3NF) and consider BCNF where decomposition preserves the required dependencies. For OLAP compare a star with snowflaked dimensions, join cost and update complexity. Justify each denormalization with a read target and maintenance plan.

### ER diagram before DDL

For every design or refactor, produce a fenced Mermaid `erDiagram` of the proposed state **before any DDL**. Use the same names as the DDL. Split more than 12 entities by bounded context, repeating boundary keys and stating cross-context dependencies. For stores without physical FKs show logical relationships and distinguish application enforcement. For a single table include its attribute block.

- Use [Mermaid ER notation](https://mermaid.js.org/syntax/entityRelationshipDiagram.html). `PARENT ||--o{ CHILD : owns` means each child has exactly one parent and a parent can have zero or many children. `||--||` requires both sides, `||--o|` permits an absent child, and `}o..o{` allows zero or many at both ends. Reserve `}|--|{` for mandatory participation on both sides. Use solid identifying and dotted non-identifying relationships. Model physical M:N via a junction.
- List typed attributes with `PK`, `FK`, `UK` and combined tags such as `PK, FK` only when applicable. Identify composite key groups in comments or adjacent prose. A composite unique constraint does not imply individual uniqueness. Use parser-safe type tokens such as `numeric` with exact precision in a quoted comment. Ensure every FK maps to a key of matching type and scope.
- Check both ends against nullability, uniqueness and actual business rules. A non-null FK alone cannot ensure every parent has a child. Parse with Mermaid if available and fix syntax errors.

## Derive the design from the workload

1. Define the grain, owner and lifecycle of each entity. Record natural and surrogate keys, cardinality, optionality, uniqueness scope, history requirements and delete behavior. Show which rules the schema enforces and how concurrent writers enforce the remainder.
2. List the critical reads **and writes**. For each, capture the filter and join keys, sort order, columns returned, typical and worst fan-out, rows touched, throughput, concurrency, latency target and consistency need. Separate point lookups, ordered feeds, ingestion, bulk jobs and analytics. Model the largest tenant and busiest time range separately from averages.
3. Estimate retained rows from arrival rate × retention, allowing for peaks, growth, purges and late data. Estimate table and index bytes separately from sampled row and key widths, page occupancy and measured overhead. Budget working set, log volume, replicas, backups, temporary build space and restore time separately. Show units and uncertainty.
4. Start transactional models with one authoritative representation of each fact. Use bridge tables for many-to-many relationships and enforce uniqueness at the business grain. For analytics, define the fact grain before choosing dimensions, history intervals and additive measures. Avoid summing a balance across snapshots or multiplying amounts across joins.
5. For each derived column, summary or materialized view, specify its source, refresh owner, allowed staleness, failure behavior, correction for late updates/deletes and rebuild test. Where analytical scans interfere with writes, compare a read replica or separate analytical store against indexing the primary. Account for lag and read-after-write requirements.

## Choose a physical design

- **Keys and constraints.** Choose the smallest accurate type with growth headroom, including INT vs BIGINT. Evaluate PRIMARY KEY, UNIQUE, NOT NULL, CHECK and FOREIGN KEY enforcement. For each ON DELETE action quantify cascade size, child lookup path, lock order and retention effects. Preserve natural uniqueness when adding a surrogate key. Include tenant scope on both sides of tenant-local foreign keys. Test NULL semantics of unique and check constraints on the target. Consider the width and write locality of clustered keys and their effect on secondary indexes. Compare UUIDv7 with random UUIDv4 for B-tree locality, hot-page contention and timestamp exposure. Verify generator support and binary sort behavior on the actual version.
- **Type contracts.** Use exact NUMERIC(p,s) or defined integer minor units plus currency for money. Avoid floating point for exact monetary values. Prefer PostgreSQL timestamptz for instants. Establish precision, scale, rounding and overflow behavior. Distinguish an instant from a wall-clock appointment, retain a zone identifier when rules matter, and test daylight-saving boundaries. Choose collation and length semantics before enforcing uniqueness. Keep frequently joined or constrained fields addressable outside opaque JSON.
- **History.** Define who sets created_at and updated_at. For soft deletes, include deleted_at in visibility and retention rules. Consider a unique partial index on the business key WHERE deleted_at IS NULL where supported. Test restore after key reuse. For financial or compliance history consider append-only entries with immutable event IDs, actor, occurrence and recording times, source references and compensating entries. Specify reconciliation, access and retention.
- **Access paths.** Map each proposed index to a query and account for maintenance on insert, update and delete. Check the indexes the engine already creates for constraints. Test both lookup directions of relationships and parent changes. Isolate rarely read wide payloads when measurements justify the extra lookup.
- **Partitioning.** Compare range by time for retention, hash for distribution and list for known categories. Specify the pruning predicate, partition size and count, late-arrival policy, lifecycle automation and queries that span partitions. Verify pruning in plans. Check global uniqueness, FK support, routing on key changes and lock costs for retention operations. For example, a [PostgreSQL partitioned unique key](https://www.postgresql.org/docs/current/ddl-partitioning.html) must include all partition key columns. Adding time to a business key can silently permit duplicates across months.
- **Distribution.** Identify the measured single-node bottleneck first. Compare vertical headroom, batching, caching, read distribution and sharding. For sharding, quantify skew and cross-shard fan-out, choose a stable routing key, co-locate transactional rows and define ID allocation, global uniqueness, rebalancing, migration of high-traffic tenants and failure recovery. Explain how retries avoid duplicate effects.

## Worked design decision

A tenant feed ingests 2,000 events/s on average, peaks at 8,000/s and retains 90 days. This implies about 15.55 billion live rows. At an assumed 240 bytes per row plus 80 bytes of indexes per event, the initial estimate is 4.98 TB decimal before extra storage headroom. A 20% tenant at peak would drive 1,600 events/s. Check the assumed tenant share against real bursts.

Suppose the application supplies immutable per-tenant event IDs and must reject retries with the same ID. The PostgreSQL logical design uses a composite primary key on event (tenant_id, event_id).

```mermaid
erDiagram
    tenant ||--o{ event : owns
    tenant {
        bigint tenant_id PK
        text slug UK
    }
    event {
        bigint tenant_id PK, FK
        bigint event_id PK
        timestamptz occurred_at
        text kind
    }
```

Use a required, unique tenant slug, non-null event time and kind, and restricted tenant deletion to protect retained history. Test a B-tree on `event (tenant_id, occurred_at DESC, event_id DESC)`. When generating DDL, include the [paired rollout and rollback](adv-changes.md).

The primary key enforces deduplication within retained data. Check whether a retry with a different payload should be rejected. The feed index serves per-tenant ordered reads using a two-column cursor. The design lacks an efficient global time purge path. Compare bounded time-indexed deletes with time partitions plus a separate deduplication ledger keyed by tenant and event. Give the ledger a retention policy covering the retry window and update it atomically with ingestion. A key on tenant, event and time alone weakens the original invariant.

Deliver target-specific DDL or a logical model at the requested level. State which alternative you rejected and why. Validate with realistic skew, concurrent writes, cold and warm reads, expiration, restore and growth beyond memory. Include a migration path for existing rows and clients.
