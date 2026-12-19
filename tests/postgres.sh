#!/bin/sh
# Exercise only a disposable container. No ports, host database or shared data volume.
set -eu
cd "$(dirname "$0")/.."
major=${1:-16}
case "$major" in
  ''|*[!0-9]*) echo 'Supply a PostgreSQL major version' >&2; exit 2 ;;
esac
docker run --rm -i --network none --user postgres --entrypoint /bin/sh \
  --mount "type=bind,source=$PWD/assets/postgresql,target=/example,readonly" \
  "postgres:$major-alpine" -eu <<'LAB'
data=$(mktemp -d)
initdb -D "$data" --auth-local=trust --auth-host=reject >/dev/null
pg_ctl -D "$data" -o "-k /tmp -c listen_addresses=''" -l "$data/server.log" -w start
export PGHOST=/tmp
createdb dba_lab
export PGDATABASE=dba_lab
run_sql() { psql -X -q -v ON_ERROR_STOP=1 "$@"; }
assert_true() { test "$(run_sql -Atc "SELECT ($1)")" = t || { echo "Failed: $1"; exit 1; }; }

run_sql <<'SQL'
SELECT version();
CREATE SCHEMA dba_demo;
CREATE TABLE dba_demo.orders (id bigint PRIMARY KEY, state text, revision bigint NOT NULL);
INSERT INTO dba_demo.orders
SELECT n, CASE WHEN n % 10 = 0 THEN 'shipped' END, 1 FROM generate_series(1,1100) n;
SQL

# Missing keys must stop before ledger creation.
run_sql -c 'UPDATE dba_demo.orders SET id=2000 WHERE id=1'
if run_sql -f /example/up.sql 2>/tmp/error; then exit 1; fi
grep -F 'Unexpected target or cohort' /tmp/error
assert_true "to_regclass('dba_demo.order_state_v1') IS NULL"
run_sql -c 'UPDATE dba_demo.orders SET id=1 WHERE id=2000'

run_sql -f /example/up.sql
assert_true "(SELECT count(*) = 900 FROM dba_demo.order_state_v1)"
assert_true "(SELECT count(*) = 900 FROM dba_demo.orders WHERE state='pending' AND revision=2)"
assert_true "(SELECT bool_and(revision=1) FROM dba_demo.orders WHERE id>1000 OR id%10=0)"
if run_sql -f /example/up.sql 2>/tmp/error; then exit 1; fi
grep -F 'already exists' /tmp/error
run_sql -f /example/down.sql
assert_true "to_regclass('dba_demo.order_state_v1') IS NULL"
assert_true "(SELECT bool_and(state IS NOT DISTINCT FROM CASE WHEN id%10=0 THEN 'shipped' END
    AND revision=CASE WHEN id<=1000 AND id%10<>0 THEN 3 ELSE 1 END) FROM dba_demo.orders)"

# Simulate an interrupted deployment. Only three ranges should have committed.
run_sql -c 'ALTER TABLE dba_demo.orders ADD CONSTRAINT injected_failure CHECK (id <> 305 OR state IS NULL)'
if run_sql -f /example/up.sql 2>/tmp/error; then exit 1; fi
grep -F 'injected_failure' /tmp/error
assert_true "(SELECT count(*)=270 AND max(id)<301 FROM dba_demo.order_state_v1)"
assert_true "(SELECT count(*)=270 FROM dba_demo.orders WHERE state='pending')"
run_sql -f /example/down.sql
assert_true "(SELECT count(*)=0 FROM dba_demo.orders WHERE state='pending')"
assert_true "to_regclass('dba_demo.order_state_v1') IS NULL"
run_sql -c 'ALTER TABLE dba_demo.orders DROP CONSTRAINT injected_failure'

# A later write with the same business value must still block rollback.
run_sql -f /example/up.sql
run_sql -c 'UPDATE dba_demo.orders SET revision=revision+1 WHERE id=11'
if run_sql -f /example/down.sql 2>/tmp/error; then exit 1; fi
grep -F 'intervening write' /tmp/error
assert_true "(SELECT count(*) = 900 FROM dba_demo.order_state_v1)"
assert_true "(SELECT state='pending' AND revision=7 FROM dba_demo.orders WHERE id=11)"
echo 'PostgreSQL forward, rollback, scope and conflict checks passed.'
LAB
