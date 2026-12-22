#!/bin/sh
# Record a workload with known verdicts on a disposable server. No ports, host database or network.
# Usage: sh tests/record_sql.sh postgresql|mysql [image-tag] [report-output-path]
set -eu
cd "$(dirname "$0")/.."
engine=${1:-postgresql}
case "$engine" in
  postgresql) tag=${2:-18}; image="postgres:$tag-alpine" ;;
  mysql) tag=${2:-8.4}; image="mysql:$tag" ;;
  *) echo 'Supply postgresql or mysql' >&2; exit 2 ;;
esac
case "$tag" in ''|*[!0-9.]*) echo 'Supply an image tag such as 18 or 8.4' >&2; exit 2 ;; esac
name="dba-record-$engine-$$"
work=$(mktemp -d)
trap 'docker rm -f "$name" >/dev/null 2>&1 || true; rm -rf "$work"' EXIT

docker run -d --rm --name "$name" --network none -e POSTGRES_HOST_AUTH_METHOD=trust -e POSTGRES_DB=app_test \
  -e MYSQL_ALLOW_EMPTY_PASSWORD=yes -e MYSQL_DATABASE=app_test "$image" >/dev/null
# Both entrypoints start a temporary server first. Wait for the final one.
if [ "$engine" = mysql ]; then ready='ready for connections.*port: 3306'; else ready='init process complete'; fi
tries=0
until docker logs "$name" 2>&1 | grep -q "$ready"; do
  tries=$((tries + 1)); [ "$tries" -lt 180 ] || { echo 'The server did not start' >&2; exit 1; }; sleep 1
done
client() {
  if [ "$engine" = mysql ]; then docker exec -i "$name" mysql -uroot "$@"
  else docker exec -i "$name" psql -U postgres -d app_test -v ON_ERROR_STOP=1 -q "$@"; fi
}
app() { if [ "$engine" = mysql ]; then client app_test; else client; fi; }
until echo 'SELECT 1;' | app >/dev/null 2>&1; do
  tries=$((tries + 1)); [ "$tries" -lt 180 ] || { echo 'The server does not answer' >&2; exit 1; }; sleep 1
done
record() {
  step=$1; shift
  if [ "$engine" = mysql ]; then python3 -I scripts/record_sql.py "$step" mysql "$@" -- docker exec -i "$name" mysql -uroot
  else python3 -I scripts/record_sql.py "$step" postgresql "$@" -- docker exec -i "$name" psql -U postgres -d app_test; fi
}
report() { if [ "$engine" = mysql ]; then record report; else record report --log-command "docker logs $name"; fi; }
refused() {
  if "$@" > "$work/refused" 2>&1; then echo "Accepted: $wanted" >&2; exit 1; fi
  grep -q "$wanted" "$work/refused" || { cat "$work/refused" >&2; exit 1; }
}

app < tests/fixtures/plans/seed_sql.sql
wanted='must name every database'; refused record start --disposable other
wanted='was not started'; refused report

record start --disposable app_test >/dev/null
python3 -I tests/check_sql_recorded.py workload "$engine" | app >/dev/null
report > "$work/recorded.json"
if grep -qi canary "$work/recorded.json"; then echo 'A value reached the report' >&2; exit 1; fi
python3 -I tests/check_sql_recorded.py "$work/recorded.json"
if [ -n "${3:-}" ]; then cp "$work/recorded.json" "$3"; fi

# Tests that never query a table must not pass.
record start --disposable app_test >/dev/null
echo 'SELECT VERSION();' | app >/dev/null
report > "$work/empty.json"
wanted='holds no queries'
refused python3 -I scripts/check_plans.py assets/project/recorded-sql.example.json "$work/empty.json"

# A recording that was switched off, or whose database is gone, must not pass.
record start --disposable app_test >/dev/null
if [ "$engine" = mysql ]; then echo 'SET GLOBAL slow_query_log = 0;' | app
else echo 'ALTER SYSTEM RESET enable_seqscan; SELECT pg_reload_conf(); SELECT pg_sleep(0.5);' | app >/dev/null; fi
wanted='incomplete recording'; refused report
record start --disposable app_test >/dev/null
echo 'SELECT * FROM orders WHERE id = 1;' | app >/dev/null
if [ "$engine" = mysql ]; then echo 'DROP DATABASE app_test;' | app
else docker exec "$name" psql -U postgres -d postgres -qc 'ALTER DATABASE app_test RENAME TO gone' ; fi
if [ "$engine" = mysql ]; then wanted='was dropped'; refused report
else wanted='was dropped'; refused python3 -I scripts/record_sql.py report postgresql --log-command "docker logs $name" -- docker exec -i "$name" psql -U postgres -d postgres; fi
echo "$engine $tag recording passed."
