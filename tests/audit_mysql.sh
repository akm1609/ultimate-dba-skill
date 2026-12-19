#!/bin/sh
# Audit integration test on a disposable MySQL container. No ports, host database or shared volume.
# Usage: sh tests/audit_mysql.sh [image-tag] [snapshot-output-path]
set -eu
cd "$(dirname "$0")/.."
tag=${1:-8.4}
case "$tag" in
  ''|*[!0-9.]*) echo 'Supply a MySQL image tag such as 8.4' >&2; exit 2 ;;
esac
out=${2:-}
name="dba-audit-mysql-$$"
work=$(mktemp -d)
trap 'docker rm -f "$name" >/dev/null 2>&1 || true; rm -rf "$work"' EXIT

docker run -d --rm --name "$name" --network none -e MYSQL_ALLOW_EMPTY_PASSWORD=yes -e MYSQL_DATABASE=shop \
  --mount "type=bind,source=$PWD/assets/audit,target=/audit,readonly" \
  --mount "type=bind,source=$PWD/tests/fixtures/audit,target=/fixtures,readonly" \
  "mysql:$tag" >/dev/null
# The entrypoint starts a temporary server first. Wait for the final one on its normal port.
tries=0
until docker logs "$name" 2>&1 | grep -q 'ready for connections.*port: 3306'; do
  tries=$((tries + 1)); [ "$tries" -lt 90 ] || { echo 'MySQL did not start' >&2; exit 1; }; sleep 2
done
run_sql() { docker exec -i "$name" mysql --batch --raw --skip-column-names -uroot shop "$@"; }

run_sql < tests/fixtures/audit/planted_mysql.sql
sed -e 's/{{table}}/customers/g' -e 's/{{key_columns}}/email/g' \
    -e 's/{{determinant}}/email/g' -e 's/{{dependent}}/full_name/g' \
    -e 's/{{child}}/orders/g' -e 's/{{child_key}}/customer_id/g' \
    -e 's/{{parent}}/customers/g' -e 's/{{parent_key}}/id/g' \
    -e 's/{{copy_column}}/customer_email/g' -e 's/{{source_column}}/email/g' \
    -e 's/{{column}}/full_name/g' -e "s/{{json_column}}/JSON_OBJECT('email', t.email)/g" \
    -e 's/{{sample_filter}}/TRUE/g' -e 's/{{child_filter}}/TRUE/g' \
    assets/audit/profile_mysql.sql | run_sql > "$work/profile.out"
grep -q . "$work/profile.out"
run_sql < assets/audit/snapshot_mysql.sql > "$work/snapshot.json"

python3 -I scripts/audit_schema.py findings "$work/snapshot.json" --format json > "$work/findings.json"
python3 -I tests/check_audit.py mysql "$work/findings.json"
if [ -n "$out" ]; then cp "$work/snapshot.json" "$out"; fi
echo "MySQL $tag audit snapshot, linter and profile templates passed."
