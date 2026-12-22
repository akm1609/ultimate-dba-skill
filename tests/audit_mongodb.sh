#!/bin/sh
# Audit and query plan integration test on disposable MongoDB servers: standalone with access control, and a
# two-shard cluster, in one container. No ports, host database or shared volume.
# Usage: sh tests/audit_mongodb.sh [image-tag] [fixture-output-directory]
set -eu
cd "$(dirname "$0")/.."
tag=${1:-8.0}
case "$tag" in
  ''|*[!0-9.]*) echo 'Supply a MongoDB image tag such as 8.0' >&2; exit 2 ;;
esac
out=${2:-}
name="dba-audit-mongodb-$$"
work=$(mktemp -d)
trap 'docker rm -f "$name" >/dev/null 2>&1 || true; rm -rf "$work"' EXIT

docker run -d --rm --init --name "$name" --network none --entrypoint sleep \
  --mount "type=bind,source=$PWD,target=/repo,readonly" "mongo:$tag" 1800 >/dev/null
docker exec "$name" bash /repo/tests/fixtures/mongodb_servers.sh
login() { echo "mongodb://$1:$1@127.0.0.1:27100/$2?authSource=admin"; }
run_js() { docker exec -e DBA_QUERIES=/repo/tests/fixtures/plans/queries_mongodb.js "$name" mongosh --quiet "$@"; }
no_values() { if grep -q CANARY "$1"; then echo "Field values leaked into $1" >&2; exit 1; fi; }

topology() {
  shop=$2; plans=$3; loader=$4; planner=$5
  run_js "$loader" /repo/tests/fixtures/audit/planted_mongodb.js >/dev/null
  run_js "$shop" /repo/assets/audit/snapshot_mongodb.js > "$work/$1.json"
  no_values "$work/$1.json"
  python3 -I scripts/audit_schema.py findings "$work/$1.json" --format json > "$work/$1-findings.json"
  python3 -I tests/check_audit.py "$1" "$work/$1-findings.json"
  run_js "$planner" /repo/tests/fixtures/plans/seed_mongodb.js >/dev/null
  run_js "$plans" /repo/assets/project/explain_mongodb.js > "$work/$1-plans.json"
  no_values "$work/$1-plans.json"
  if [ -n "$out" ]; then
    mkdir -p "$out/audit" "$out/plans"
    if [ "$1" = mongodb-sharded ]; then cp "$work/$1.json" "$out/audit/snapshot_mongodb.json"; fi
    cp "$work/$1-plans.json" "$out/plans/$1-$tag.json"
  fi
  python3 -I tests/check_mongo_plans.py "$([ "$1" = mongodb ] && echo standalone || echo sharded)" "$work/$1-plans.json"
}
cluster=mongodb://127.0.0.1:27110
topology mongodb "$(login auditor shop)" "$(login root plans)" "$(login root shop)" "$(login root plans)" & alone=$!
topology mongodb-sharded "$cluster/shop" "$cluster/plans" "$cluster/shop" "$cluster/plans" & sharded=$!
failed=0
wait "$alone" || failed=1
wait "$sharded" || failed=1
[ "$failed" -eq 0 ] || exit 1

# Record a workload with the profiler, then judge every query it ran.
record() { docker exec -e DBA_RECORD="$1" -e DBA_DISPOSABLE="$2" -e DBA_PROFILE_MB="${3:-256}" "$name" \
  mongosh --quiet "$(login root recorded)" /repo/assets/project/record_mongodb.js; }
if record start other >/dev/null 2>&1; then echo 'The recorder ran without a matching database name' >&2; exit 1; fi
record start recorded >/dev/null
run_js "$(login root recorded)" /repo/tests/fixtures/plans/workload_mongodb.js >/dev/null
record report recorded > "$work/recorded.json"
no_values "$work/recorded.json"
python3 -I tests/check_mongo_recorded.py "$work/recorded.json"
if [ -n "$out" ]; then cp "$work/recorded.json" "$out/plans/recorded-$tag.json"; fi
# A profile that wrapped is incomplete and must not pass.
record start recorded 1 >/dev/null
run_js "$(login root recorded)" --eval 'for (let i = 0; i < 3000; i++) db.orders.findOne({_id: i})' >/dev/null
if record report recorded > "$work/wrapped.json" 2>&1; then echo 'A wrapped profile was accepted' >&2; exit 1; fi
grep -q 'incomplete recording' "$work/wrapped.json"
# A test that turns the profiler off must not look like a pass.
record start recorded >/dev/null
run_js "$(login root recorded)" --eval 'db.setProfilingLevel(0); db.orders.find({nope: 1}).toArray()' >/dev/null
if record report recorded > "$work/off.json" 2>&1; then echo 'A recording that was turned off was accepted' >&2; exit 1; fi
grep -q 'incomplete recording' "$work/off.json"

# The read role alone still gives a snapshot, without index usage.
run_js "$(login reader shop)" /repo/assets/audit/snapshot_mongodb.js > "$work/reader.json"
python3 -I scripts/audit_schema.py findings "$work/reader.json" | grep -q 'no counters in the snapshot'
sed -e 's/{{collection}}/orders/g' -e 's/{{field}}/status/g' -e 's/{{array_field}}/items/g' \
    -e 's/{{reference}}/customer_id/g' -e 's/{{target}}/customers/g' assets/audit/profile_mongodb.js > "$work/profile.js"
docker exec -i "$name" sh -c 'cat > /tmp/profile.js' < "$work/profile.js"
run_js "$(login reader shop)" /tmp/profile.js > "$work/profile.out"
no_values "$work/profile.out"
grep -q '^field_types .*"int","documents":30' "$work/profile.out"
grep -q '^extremes .*"max_elements":2' "$work/profile.out"
grep -q '^orphans \[{"_id":"string","documents":300}\]' "$work/profile.out"
grep -q '^duplicate_key .*"duplicate_keys":2' "$work/profile.out"
echo "MongoDB $tag audit snapshot, linter, probes and plan checks passed."
