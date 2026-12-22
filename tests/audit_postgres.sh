#!/bin/sh
# Audit integration test on a disposable PostgreSQL container. No ports, host database or shared volume.
# Usage: sh tests/audit_postgres.sh [major] [snapshot-output-path]
set -eu
cd "$(dirname "$0")/.."
major=${1:-16}
case "$major" in
  ''|*[!0-9]*) echo 'Supply a PostgreSQL major version' >&2; exit 2 ;;
esac
out=${2:-}
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

docker run --rm -i --network none --user postgres --entrypoint /bin/sh \
  --mount "type=bind,source=$PWD/assets/audit,target=/audit,readonly" \
  --mount "type=bind,source=$PWD/tests/fixtures/audit,target=/fixtures,readonly" \
  "postgres:$major-alpine" -eu > "$work/snapshot.json" <<'LAB'
data=$(mktemp -d)
initdb -D "$data" --auth-local=trust --auth-host=reject >/dev/null
pg_ctl -D "$data" -o "-k /tmp -c listen_addresses=''" -l "$data/server.log" -w start >/dev/null
export PGHOST=/tmp
createdb audit_lab
export PGDATABASE=audit_lab
run_sql() { psql -X -q -v ON_ERROR_STOP=1 "$@"; }

run_sql -f /fixtures/planted_postgresql.sql >/dev/null
# A failed concurrent build leaves an invalid index behind.
if run_sql -c 'CREATE UNIQUE INDEX CONCURRENTLY events_kind_key ON shop.events (kind)' 2>/dev/null; then
  echo 'Expected the concurrent unique build to fail' >&2; exit 1
fi
# Unenforced constraints exist from version 18.
if [ "$(run_sql -Atc 'SHOW server_version_num')" -ge 180000 ]; then
  run_sql -c 'CREATE TABLE shop.refunds (id bigint PRIMARY KEY, order_id bigint NOT NULL
    CONSTRAINT refunds_order_fk REFERENCES shop.orders (id) NOT ENFORCED,
    amount numeric(12,2) NOT NULL CONSTRAINT refunds_amount_check CHECK (amount > 0) NOT ENFORCED)'
fi
run_sql -c 'ANALYZE' >/dev/null

# Profile templates must run once placeholders are filled, and return counts only.
sed -e 's/{{table}}/shop.customers/g' -e 's/{{key_columns}}/signup_source/g' \
    -e 's/{{determinant}}/signup_source/g' -e 's/{{dependent}}/name/g' \
    -e 's/{{child}}/shop.orders/g' -e 's/{{child_key}}/customer_id/g' \
    -e 's/{{parent}}/shop.customers/g' -e 's/{{parent_key}}/id/g' \
    -e 's/{{copy_column}}/customer_email/g' -e 's/{{source_column}}/email/g' \
    -e 's/{{column}}/name/g' -e 's/{{json_column}}/to_jsonb(t)/g' -e 's/{{sample_pct}}/100/g' \
    /audit/profile_postgresql.sql > /tmp/profile.sql
run_sql -A -t -f /tmp/profile.sql > /tmp/profile.out
grep -q . /tmp/profile.out

psql -X -q -A -t -v ON_ERROR_STOP=1 -f /audit/snapshot_postgresql.sql
LAB

python3 -I scripts/audit_schema.py findings "$work/snapshot.json" --format json > "$work/findings.json"
python3 -I tests/check_audit.py postgresql "$work/findings.json"
if [ "$major" -ge 18 ]; then
  for name in refunds_order_fk refunds_amount_check; do
    grep -A1 '"rule": "constraint-not-enforced"' "$work/findings.json" | grep -q "$name" ||
      { echo "Unenforced constraint $name was not reported" >&2; exit 1; }
  done
  if grep '"object": "shop.refunds' "$work/findings.json" | grep -q 'fk-not-validated'; then exit 1; fi
fi
if [ -n "$out" ]; then cp "$work/snapshot.json" "$out"; fi
echo "PostgreSQL $major audit snapshot, linter and profile templates passed."
