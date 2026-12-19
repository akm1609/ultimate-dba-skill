# Review SQL and database objects

## Establish the contract

Identify the dialect and relevant session settings, dependencies, caller privileges, expected output shape and ordering, permitted side effects, transaction owner and error behavior. Review both the definition and representative call sites. Trace a write through all affected objects, including cascades and background jobs. If the contract is ambiguous, show the alternative outcomes and label the assumption.

Lead with findings in descending impact. Locate each at a file and line, object and clause, or quoted expression. Give the failure condition and evidence, user impact, smallest safe correction and regression check. Label uncertain findings and identify the evidence that would settle them.

| Priority | Use when |
| --- | --- |
| Critical | Credible data loss, wrong durable state, unintended exposure or outage blocks release |
| High | A reproducible result error, concurrency defect or consequential regression needs correction |
| Medium | A bounded issue or plausible risk needs a test or mitigation |
| Low | A concrete maintainability or efficiency improvement has limited immediate impact |

Avoid severity based solely on a plan operator or style. If the review is clean, state what was checked, what could not be checked and any remaining test gaps. Separate improvements from defects.

## Inspect by object

| Object | Questions and checks |
| --- | --- |
| SELECT, CTE, reporting SQL | What is unique before and after each join? Check outer-join predicates, missing tenant keys, fan-out, NULL and three-valued logic, duplicate elimination, empty groups, integer division, rounding and time boundaries. Verify stable ordering, window frames and tie behavior. |
| INSERT, UPDATE, DELETE, upsert, MERGE | Bound the affected keys. Check missing filters, non-unique source matches, lost updates, uniqueness races, retry safety and the intended conflict target. Verify affected counts and generated IDs. Test two writers, a failed batch and a replay. |
| Stored procedures and packages | Check parameter types/defaults and output/result-set contracts, caller transactions, savepoints, exception propagation and partial commits. Review lock order, isolation, retries, set-based alternatives to per-row work, temporary state in pooled sessions and parameter-sensitive plans. Catching an error without signaling failure can leave a caller believing the write succeeded. |
| Functions and generated expressions | Check NULL behavior, deterministic/volatility declarations, dependencies on session state, implicit reads or writes and repeated calls per row. Confirm eligibility for indexes, persistence and parallel execution on the target version. |
| Views | Expand nested definitions, verify one row's meaning, column names/types, filter placement, aggregation and update/check-option behavior. Check callers' ordering, predicate pushdown, dependency invalidation, ownership and grants after replacement. |
| Materialized views and summaries | Specify the freshness contract, refresh locking, failure visibility and full rebuild cost. Reconcile updates, deletes and late arrivals with source totals. Verify refresh prerequisites on the target. |
| Triggers and cascades | Identify timing and row vs statement scope. Test zero, one and many affected rows, NULL transitions, recursion, fan-out and failure halfway through the parent statement. Include indirect effects during imports and replay. |
| Tables, constraints, sequences, partitions and indexes | Verify business uniqueness, key widths, FK actions, nullable checks, constraint enforcement and validation state, generated values after imports and partition boundaries. Check overlapping indexes against the full workload before removal. |
| Jobs, events and policies | Check time zone, overlapping runs, retry/skip behavior, job ownership after failover, retention bounds, effective roles and tenant visibility. Verify old and new systems cannot both perform a scheduled effect. |

Use typed parameters for values. For dynamic identifiers, map allowed choices to correctly quoted target names. Review invoker/definer rights, name resolution, least privilege and result visibility. Avoid disclosing literals from production data in findings.

## Dialect checks that change the review

- **SQL Server** — [DML triggers see sets](https://learn.microsoft.com/en-us/sql/relational-databases/triggers/create-dml-triggers-to-handle-multiple-rows-of-data). Group changes from `inserted` and `deleted` by affected key. Inspect `TRY/CATCH`, `XACT_STATE()`, caller transaction depth and rethrow behavior. Check whether dirty reads via `NOLOCK` violate the report contract.
- **PostgreSQL** — inspect volatility, strictness, search path and transaction-control context. Check for trigger recursion and planned behavior for prepared parameters. A function returning NULL for NULL inputs may violate a defaulting contract.
- **MySQL** — verify SQL mode, engine, version-specific constraint enforcement, definer existence and privileges at restore time. Consider per-row trigger cost and implicit commits.
- **Oracle** — check empty strings treated as NULL, implicit conversions affected by session settings, package state, and the [mutating-table restriction](https://docs.oracle.com/en/database/oracle/oracle-database/19/lnpls/trigger-restrictions.html) in row triggers. Consider a compound trigger with after-statement work. Autonomous commits can outlive a failed caller.
- **SQLite** — verify foreign-key enforcement on the actual connection, storage classes, trigger recursion settings and effects of conflict resolution. Account for application-defined functions and collations on every client.

Prefer declarative constraints for shared invariants. For external effects such as notifications, consider recording an outbox entry in the same transaction and delivering it with idempotent consumers. Verify rollback and duplicate delivery.

## Example finding

**High — `customer_totals` view, join to `payment`.** A $20 order with two $10 payments contributes $40 to `SUM(o.total)` after the join. `SUM(DISTINCT o.total)` also loses legitimate equal-priced orders. If only paid orders qualify, use an existence test at the order grain. If the report needs payment totals, aggregate payments by the complete order key before joining. Test two tenants sharing an order number, two equal-priced orders, multiple payments and an unpaid order. State whether zero-payment orders should appear.
