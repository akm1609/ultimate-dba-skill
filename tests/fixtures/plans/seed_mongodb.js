// 4,000 orders over 20 tenants. On a cluster, orders is sharded by hashed tenant.
if (db.hello().msg === "isdbgrid") sh.shardCollection(db.getName() + ".orders", { tenantId: "hashed" });
db.customers.insertMany(Array.from({ length: 100 }, (_, i) => ({ _id: i, code: i })));
db.orders.insertMany(Array.from({ length: 4000 }, (_, i) => ({
  tenantId: i % 20, state: i % 200 < 100 ? "open" : i % 200 < 120 ? "stale" : "closed", createdAt: new Date(1e12 + i * 1000),
  customerId: i % 100, total: i % 97, note: i % 50 ? "x" : "CANARY",
})));
db.orders.createIndex({ tenantId: 1, state: 1, createdAt: -1, _id: -1 });
db.orders.createIndex({ total: 1 });
