#!/bin/bash
# Runs inside the disposable test container: a standalone server with access control on 27100, and a cluster of
# one config server and two shards behind mongos on 27110. Everything listens on loopback only.
set -euo pipefail
start() { mkdir -p "/data/$1"; mongod --dbpath "/data/$1" --port "$2" --bind_ip 127.0.0.1 --wiredTigerCacheSizeGB 0.25 "${@:3}" >"/tmp/$1.log" 2>&1 & }
ready() {
  for _ in $(seq 120); do mongosh --quiet --port "$1" --eval 'db.hello().ok' >/dev/null 2>&1 && return; sleep 0.5; done
  echo "server on port $1 did not start" >&2; return 1
}
replica() {
  ready "$2"
  mongosh --quiet --port "$2" --eval "rs.initiate({_id: '$1', members: [{_id: 0, host: '127.0.0.1:$2'}]}); while (!db.hello().isWritablePrimary) sleep(100)" >/dev/null
}
start alone 27100 --auth
start config 27111 --configsvr --replSet config
start s1 27112 --shardsvr --replSet s1
start s2 27113 --shardsvr --replSet s2
pids=()
{ ready 27100 && mongosh --quiet --port 27100 admin --eval '
  db.createUser({user: "root", pwd: "root", roles: ["root"]}); db.auth("root", "root");
  db.createUser({user: "reader", pwd: "reader", roles: [{role: "read", db: "shop"}]});
  db.createUser({user: "auditor", pwd: "auditor", roles: [{role: "read", db: "shop"}, "clusterMonitor"]});' >/dev/null; } & pids+=($!)
replica config 27111 & pids+=($!)
replica s1 27112 & pids+=($!)
replica s2 27113 & pids+=($!)
for pid in "${pids[@]}"; do wait "$pid"; done
mongos --configdb config/127.0.0.1:27111 --port 27110 --bind_ip 127.0.0.1 >/tmp/mongos.log 2>&1 &
ready 27110
mongosh --quiet --port 27110 --eval 'sh.addShard("s1/127.0.0.1:27112"); sh.addShard("s2/127.0.0.1:27113")' >/dev/null
