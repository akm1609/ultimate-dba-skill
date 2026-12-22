#!/usr/bin/env python3
"""A SQL workload with known verdicts. Prints it for the Docker harness, or checks the recording made from it."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.check_plans import read, recorded_problems
from scripts.record_sql import shape_of

# (statement, expected problems, expected problems on MySQL when they differ). Most tables hold under ten rows on purpose:
# a planner ignores indexes there, and the verdict must not depend on that.
CASES = [
    # Good queries
    ("SELECT * FROM customers WHERE id = 1", ""),
    ("SELECT * FROM customers WHERE email = 'CANARY1@x.com'", ""),
    ("SELECT * FROM customers WHERE email IN ('CANARY1@x.com', 'd@x.com')", ""),
    ("SELECT * FROM orders WHERE customer_id = 1 ORDER BY id", ""),
    ("SELECT * FROM orders WHERE status = 'new' AND note = 'CANARY'", ""),
    ("SELECT * FROM orders WHERE tenant = 1 ORDER BY total LIMIT 2", ""),
    ("SELECT * FROM orders WHERE id > 2 ORDER BY id LIMIT 3", ""),
    ("SELECT id FROM customers WHERE email = 'd@x.com' ORDER BY id LIMIT 1", ""),
    ("SELECT o.id, c.name FROM orders o JOIN customers c ON c.id = o.customer_id WHERE o.status = 'new'", ""),
    ("SELECT o.id, c.name FROM orders o LEFT JOIN customers c ON c.id = o.customer_id WHERE o.id = 3", ""),
    ("SELECT c.name, count(*) FROM customers c JOIN orders o ON o.customer_id = c.id WHERE c.email = 'd@x.com' GROUP BY c.name", ""),
    ("SELECT * FROM customers c WHERE c.id = 2 AND EXISTS (SELECT 1 FROM orders o WHERE o.customer_id = c.id)", ""),
    ("SELECT * FROM customers ORDER BY email DESC LIMIT 2", ""),
    ("SELECT id, note FROM orders WHERE customer_id = 4 ORDER BY total LIMIT 1", ""),
    ("SELECT id FROM orders WHERE id = 1 UNION ALL SELECT id FROM customers WHERE email = 'd@x.com'", ""),
    ("WITH w AS (SELECT * FROM orders WHERE tenant = 2) SELECT * FROM w WHERE note = 'y'", ""),
    ("SELECT * FROM customers WHERE id = 1 OR email = 'd@x.com'", ""),
    ("SELECT * FROM codes LIMIT 2", ""),
    ("SELECT max(id) FROM orders", ""),
    ("SELECT EXISTS (SELECT 1 FROM orders WHERE status = 'paid')", ""),
    ("UPDATE orders SET total = 11 WHERE id = 1", ""),
    ("DELETE FROM orders WHERE customer_id = 99", ""),
    ("INSERT INTO codes VALUES ('CANARY', 'x'), ('e', 'y')", ""),
    ("DELETE FROM codes", ""),
    ("SELECT * FROM events WHERE tenant = 1", ""),
    # No index fits
    ("SELECT * FROM customers WHERE city = 'CANARY'", "full_scan"),
    ("SELECT * FROM orders WHERE note = 'CANARY' ORDER BY id LIMIT 2", "full_scan"),
    ("SELECT * FROM customers WHERE lower(email) = 'canary1@x.com'", "full_scan"),
    ("SELECT * FROM customers WHERE email LIKE '%CANARY%'", "full_scan"),
    ("SELECT * FROM orders WHERE total = 10", "full_scan"),
    ("SELECT * FROM customers", "full_scan"),
    ("SELECT count(*) FROM orders", "full_scan"),
    ("SELECT * FROM orders WHERE status = 'new' OR note = 'x'", "full_scan"),
    ("SELECT o.id, c.name FROM orders o JOIN customers c ON c.id = o.customer_id WHERE o.note = 'x'", "full_scan"),
    ("SELECT o.id, c.name FROM orders o JOIN customers c ON c.id = o.customer_id", "full_scan"),
    ("SELECT o.id, d.label FROM orders o JOIN codes d ON d.code = o.note WHERE o.id = 1", "full_scan"),
    ("SELECT * FROM customers c WHERE c.id = 2 AND EXISTS (SELECT 1 FROM codes d WHERE d.code = c.name)", "full_scan"),
    ("UPDATE orders SET total = total WHERE note = 'CANARY'", "full_scan"),
    ("DELETE FROM customers WHERE city = 'nowhere'", "full_scan"),
    ("SELECT id FROM orders WHERE id = 1 UNION ALL SELECT id FROM customers WHERE city = 'q'", "full_scan"),
    ("SELECT * FROM customers ORDER BY name LIMIT 2", "full_scan sort"),
    ("SELECT * FROM customers WHERE city = 'p' ORDER BY email LIMIT 2", "full_scan"),
    ("SELECT status, sum(total) FROM orders GROUP BY status", "full_scan"),
    # An index fits but reads far more than it returns
    ("SELECT * FROM events WHERE tenant = 0 AND kind = 'rare'", "examined"),
    ("SELECT * FROM events WHERE tenant = 0 ORDER BY id LIMIT 5 OFFSET 400", "examined sort", "examined"),
    ("SELECT * FROM events WHERE tenant = 0 ORDER BY amount LIMIT 5", "examined sort"),
    # The page is small, but every order of the tenant is sorted first
    ("SELECT * FROM orders WHERE customer_id = 1 ORDER BY total LIMIT 1", "sort"),
    # MySQL does not report rows for each step, so it cannot see this one
    ("SELECT count(*) FROM events WHERE tenant = 0 AND kind = 'rare'", "examined", ""),
    ("UPDATE events SET amount = amount + 1 WHERE tenant = 0 AND kind = 'rare'", "examined"),
]
# PostgreSQL checks foreign keys with queries. MySQL creates the missing index itself.
FOREIGN_KEY = 'foreign key check: SELECT ? FROM ONLY "public"."tags" x WHERE ? OPERATOR(pg_catalog.=) "order_id"'
MYSQL_ONLY = [("SELECT id FROM customers WHERE email = 5", "full_scan")]


def cases(engine):
    listed = CASES + (MYSQL_ONLY if engine == "mysql" else [])
    return [(c[0], set(c[-1 if engine == "mysql" else 1].split())) for c in listed]


def wrong_verdicts(report):
    engine = report["recorded"]["engine"]
    found = {s["shape"]: set(recorded_problems(s, 10, 100, "sql")) for s in report["recorded"]["shapes"]}
    wrong = []
    for sql, expected in cases(engine):
        actual = found.pop(shape_of(sql, engine), set())
        if actual != expected:
            wrong.append(f"{sql}: expected {sorted(expected)}, got {sorted(actual)}")
    keys = [found.pop(s) for s in list(found) if s.startswith(FOREIGN_KEY)]
    if engine == "postgresql" and keys != [{"full_scan"}]:
        wrong.append(f"the unindexed foreign key was not reported: {keys}")
    return wrong + [f"not expected: {s}: {sorted(p)}" for s, p in found.items() if p]


if __name__ == "__main__":
    if sys.argv[1] == "workload":
        print("".join(sql + ";\n" for sql, _ in cases(sys.argv[2])) + "DELETE FROM orders WHERE id = 8;")
    else:
        problems = wrong_verdicts(read(Path(sys.argv[1])))
        if problems:
            sys.exit("\n".join(problems))
        print("Recorded SQL verdicts match every case.")
