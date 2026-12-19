# Teach the decision

Use the user's own table, query or plan. A beginner may need to know what a row represents. An experienced operator may want the counterexample that invalidates a proposed index. Give a concrete choice, the mechanism, one failure case and an experiment. For an explicit lesson, walk through a tiny dataset and invite a prediction before explaining the result. Questions are optional. Do not make a quiz a prerequisite for the solution.

## Example explanations

**Why the second cursor column?** Suppose a page of two rows ends with (10:00, 8). The next row is (10:00, 7). A filter on time alone skips it. Ordering by time and ID and continuing after the complete pair retains it. A stable ID breaks ties. Check by paging through five rows that all have the same timestamp. For an interface that jumps directly to page 80, a cursor requires a navigation change.

**Why leave this scan alone?** If a report reads 95 of 100 rows, an engine might spend less work reading the table in order than looking up 95 separate row locations. A narrow covering index can change the economics. Compare pages read for both the broad report and a single-customer lookup before adding an index that every insert must maintain.

**Why save a row version?** A backfill sets an empty status to “pending”. A later order update sets it to “shipped”. A blanket rollback now erases real work. A version check detects the intervening write even if the value changed back to “pending”. Test the rollback after a second writer changes the row. The correct response is to stop and reconcile that row.

**Why is a join inflating totals?** Write out a single order for 20 and its two payments. The joined rows contain 20 twice. Summing the order value now gives 40. Sum at the intended grain, then test another order with exactly the same price to see why removing duplicate amounts would also give a wrong result.

## Short facts worth using when relevant

Choose one that explains the current decision. Verify unfamiliar claims against the deployed version's documentation. Omit trivia when it distracts.

- **PostgreSQL** — [timestamptz](https://www.postgresql.org/docs/current/datatype-datetime.html) remembers the instant and discards the original zone name. Keep the zone separately for a recurring 9 a.m. local appointment.
- **MySQL** — [TIMESTAMP and DATETIME](https://dev.mysql.com/doc/refman/8.4/en/datetime.html) react differently to session time zones. Compare a known value in two session zones during a migration rehearsal.
- **SQL Server** — a [timestamp column](https://learn.microsoft.com/en-us/sql/t-sql/data-types/rowversion-transact-sql) is a row version. It cannot tell you when an order shipped.
- **Oracle** — [an empty character string currently becomes NULL](https://docs.oracle.com/en/database/oracle/oracle-database/19/sqlrf/Nulls.html). An import can erase the distinction between “answered with a blank” and “never answered”.
- **SQLite** — [SCAN can refer to an index](https://www.sqlite.org/eqp.html). Read the rest of the plan line before diagnosing a missing index.
- **DynamoDB** — [expired items can remain for days](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/TTL.html). A time-sensitive offer must check expiry itself.
- **Redis** — [transactions have no rollback command after execution](https://redis.io/docs/latest/develop/using-commands/transactions/). Plan compensation before changing authoritative values.
