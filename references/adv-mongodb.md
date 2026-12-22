# MongoDB design, load behavior and safe change

A flexible schema moves constraints from the server into every writer. Drift, missing indexes and growing documents work fine on a small collection and fail under load. Look for them on purpose. Examples were exercised on MongoDB 7.0, 8.0 and 9.0. Check [the target version](versions.md), topology, feature compatibility version and provider limits first.

## Model for the reads, bound the growth

- [Embed or reference](https://www.mongodb.com/docs/manual/data-modeling/concepts/embedding-vs-references/) by joint reads, bounded growth, independent update rates and atomicity. State the maximum length of every embedded array. Without one, use a separate collection or fixed-size buckets.
- Give each field one BSON type and one meaning for absent. `{status: 42}` never matches `"42"`, and `$lookup` between a string and an ObjectId returns nothing without an error. Store money as Decimal128 or integer minor units, and instants as dates.
- Enforce the parts queries depend on with a [$jsonSchema validator](https://www.mongodb.com/docs/manual/core/schema-validation/): keys, references, money, dates and discriminators. Leave the truly variable part open.
- Do not use data as field names (`{scores: {"user42": 5}}`). Use an array of `{k, v}` pairs with a compound index, or one document per key.
- Duplicate a field from another collection only with an owner, an update path and a drift check. A price paid is a snapshot. A customer's phone is a copy that goes stale.

## Index for the query shape

Start with [equality, sort, range](https://www.mongodb.com/docs/manual/tutorial/equality-sort-range-guideline/) and compare a very selective range placed before the sort. For the feed `find({tenantId, state}).sort({createdAt: -1, _id: -1})` use `{tenantId: 1, state: 1, createdAt: -1, _id: -1}`.

- **Multikey** — an index on an array holds one entry per element, so writes multiply. One document can hold an array in at most one array path of a compound index, or the write fails. For several conditions on one element use `$elemMatch`.
- **Partial and sparse** — used only if the query itself implies the filter. A query without that predicate silently ignores the index.
- **Collation** — a string comparison uses the index only when the query has the same collation. Prefer a case-insensitive collation over `/x/i`, which cannot seek.
- **TTL** — expires dates only, in the background. Enforce expiry in the read as well. Adding one to an old collection deletes the backlog at once.
- `$ne`, `$nin` and unanchored regexes examine most of the index. Large `skip` examines everything skipped: paginate by the last sort key.

## Problems that appear only under load

| Symptom at scale | Cause that small data hides | Evidence | Caught before release by |
| --- | --- | --- | --- |
| Latency grows with the collection | COLLSCAN, or an index that filters little | Documents examined per result | Plan check |
| Memory spikes, disk spills | Blocking SORT or `$group` over many documents | SORT stage, `usedDisk` | Plan check for SORT |
| Adding shards does not help | Query lacks the shard key and goes to every shard | Shards in the explain output | Plan check on a sharded fixture |
| Some results missing | Mixed types, string references | Type shares | Schema audit |
| Slow writes, large oplog | Growing arrays, multikey fan-out, unused indexes | Array lengths, index list, document size | Schema audit |
| One shard hot | Shard key that only grows, or a few dominant values | Per-shard operations and data | Audit for growing keys. Skew needs data |
| Sudden cliff after months | Working set no longer fits the WiredTiger cache | Cache read rate, dirty percentage, eviction by application threads | **Load test only** |
| Throughput stops rising | Read or write tickets exhausted, conflicts on one document | Queues in `serverStatus`, write conflicts | **Load test only** |
| Same query fast, then slow | Cached plan chosen for unrepresentative values | Several `planCacheKey` entries, examined counts in slow logs | **Load test with skewed parameters** |

A clean audit and passing plan checks do not predict capacity. For the last three rows run a benchmark with production-like size, skew and concurrency against [reviewed budgets](project-guard.md).

## Collect evidence

Metadata reads are cheap. `explain("executionStats")` executes reads, so run it on a copy or with `maxTimeMS`. Raising the profiler level writes data and adds load: treat it as a change that needs authorization.

```js
db.orders.find({tenantId: 42, state: "open"}).sort({createdAt: -1, _id: -1}).limit(50).explain("executionStats")
db.orders.aggregate([{$indexStats: {}}])            // per member, reset at restart
db.orders.aggregate([{$collStats: {storageStats: {}}}])
db.currentOp({active: true, secs_running: {$gte: 5}})
db.serverStatus().wiredTiger.cache
db.getProfilingStatus()                             // existing level and slowms, changes nothing
```

Read an explain in this order:

1. **Winning plan** — on newer versions it sits under `winningPlan.queryPlan` with a `slotBasedPlan` beside it. IXSCAN then FETCH is normal, COLLSCAN reads everything and SORT blocks until all input arrives. `IDHACK` and `EXPRESS_*` stages are fast lookups.
2. **Ratios** — compare `totalKeysExamined` and `totalDocsExamined` with `nReturned`. Near 1 is efficient. Many keys with few documents means the key order is wrong. Many documents with few results means a filter runs after the fetch.
3. **Index bounds** — `[MinKey, MaxKey]` on a field means the index does not narrow on it.
4. **Aggregations** — read each `$lookup` for `collectionScans` and `indexesUsed`. A `$lookup` on the merging node of a cluster reports no cost at all. Explain the same join as a separate find.
5. **Shards** — SINGLE_SHARD is targeted. SHARD_MERGE over every shard costs more with each shard added.

Slow query log lines carry the same counters for real traffic. Rank shapes by total examined documents, not by the slowest call.

## Audit and gate

- **Existing database** — take the [snapshot](../assets/audit/snapshot_mongodb.js) and follow the [audit](adv-audit.md). It samples documents, so confirm rare types and maximum sizes with the [probes](../assets/audit/profile_mongodb.js).
- **Every pull request** — [record](../assets/project/record_mongodb.js) every query the test suite runs and check them all, so nobody has to maintain a list. Then list hot queries in `.dba/queries.js` ([example](../assets/project/queries.example.js)) and their rules in `.dba/plans.json` ([example](../assets/project/plans.example.json)). The [runner](../assets/project/explain_mongodb.js) and [check_plans.py](../scripts/check_plans.py) fail scans, blocking sorts, wrong indexes, wasteful ratios and queries sent to every shard. See [project guard](project-guard.md).

Plan checks work on a small fixture because the planner uses an eligible index even on a small collection. That does not hold for the *choice between* two eligible indexes, which depends on the data. Keep the fixture's skew realistic and pin the expected index name.

## Change safely and roll back

| Change | Roll out | Roll back | Watch |
| --- | --- | --- | --- |
| Add an index | `createIndex` with `commitQuorum` on a replica set, one build at a time, off peak. Roll node by node only when the build's load is the problem | `dropIndex` by name | Brief exclusive locks at start and end, cache pressure, replication lag, disk |
| Drop an index | `hideIndex`, watch a full business cycle, then drop | `unhideIndex` is immediate. After the drop, only a full rebuild | A hidden index still costs writes and still enforces unique |
| Add a validator | `collMod` with `validationAction: "warn"`, read the log, repair, then `"error"` | `collMod` back to the previous validator, which you saved first | `collMod` takes an exclusive collection lock briefly. Existing documents are not checked |
| Make unique | Count duplicates (probe 4), repair, build | Drop the index | Missing and null count as one shared value |
| Change a type or shape | Expand, backfill, contract, as below | Switch readers back while both shapes exist | Old application versions still writing the old shape |
| Change a shard key | Rehearse `reshardCollection` with real volume | Abort before commit. Afterwards, reshard again | Free disk, a short write block at commit, targeted queries that change |

**Backfill** — first deploy readers that accept both shapes, then writers that produce the new one. Convert in `_id` ranges so work resumes after a stop. Repeat the old type in the filter, so concurrent new writes stay untouched and a rerun is harmless:

```js
// One batch. Untested against your data: rehearse on a copy, record lastId, pause between batches.
const batch = db.orders.find({_id: {$gt: lastId}, customerId: {$type: "string"}}, {_id: 1})
  .sort({_id: 1}).limit(1000).toArray().map((d) => d._id);
db.orders.updateMany(
  {_id: {$in: batch}, customerId: {$type: "string", $regex: /^[0-9a-f]{24}$/i}},
  [{$set: {customerIdOld: "$customerId", customerId: {$toObjectId: "$customerId"}, schemaVersion: 2}}],
  {writeConcern: {w: "majority"}});
// Roll back one batch: only documents still at version 2 that kept the old value.
db.orders.updateMany(
  {_id: {$in: batch}, schemaVersion: 2, customerIdOld: {$exists: true}},
  [{$set: {customerId: "$customerIdOld", schemaVersion: 1}}, {$unset: "customerIdOld"}],
  {writeConcern: {w: "majority"}});
```

Every writer that changes `customerId` must also unset `customerIdOld`, otherwise the rollback overwrites newer data. Throttle on replication lag. Contract, by unsetting `customerIdOld`, only after the agreed rollback window: that step cannot be undone without a backup. Count values the regex rejects and give them an owner.

## Consistency

[Single-document writes are atomic](https://www.mongodb.com/docs/manual/core/write-operations-atomicity/), so put an invariant in one document where possible. Use a version predicate to detect conflicting edits. Multi-document transactions need retry on `TransientTransactionError`, a stated read and write concern, and short duration. Secondary reads can be stale: use a causally consistent session, or the primary, for read-your-own-writes. For change streams keep the resume token, enough oplog for the longest outage, and a plan for deletes.
