// Planted defects for the audit test. Every value carries CANARY, so any leak into a snapshot is visible.
const oid = (n) => ObjectId(n.toString(16).padStart(24, "0"));
const sharded = db.hello().msg === "isdbgrid";
const day = (n) => new Date(Date.UTC(2026, 0, 1) + n * 3600000);
const many = (n, make) => Array.from({ length: n }, (_, i) => make(i));

// Clean control collections.
db.createCollection("categories", { validator: { $jsonSchema: { bsonType: "object", required: ["name"] } } });
db.categories.insertMany(many(50, (i) => ({ _id: oid(i), name: "CANARY" + i, rank: i % 2 ? i : i + 0.5 })));
db.categories.createIndex({ name: 1 }, { unique: true });
db.createCollection("customers", { validator: { $jsonSchema: { bsonType: "object" } } });
db.customers.insertMany(many(200, (i) => ({ _id: oid(i), email: `CANARY${i}@example.test`, joined_at: day(i) })));

// Mixed types on an indexed field, null and missing, double money, text dates, string references to ObjectIds.
db.orders.insertMany(many(300, (i) => {
  const order = {
    _id: oid(i), customer_id: "CANARY" + i, status: i % 10 ? "CANARY" : 42, total: i % 2 ? 10.5 : NumberDecimal("10.5"),
    placed_date: "CANARY-2026", items: many(i % 3, (n) => ({ sku: "CANARY", category_id: oid(n) })), tags: ["CANARY"],
  };
  if (i % 3 === 0) order.coupon = null;
  if (i % 3 === 1) order.coupon = "CANARY";
  return order;
}));
db.orders.createIndex({ status: 1 });
db.orders.createIndex({ status: 1, placed_date: -1 });
db.orders.createIndex({ customer_id: 1 }, { name: "customer_a" });
db.orders.createIndex({ customer_id: 1 }, { name: "customer_b", sparse: true });
db.orders.createIndex({ customer_id: 1 }, { name: "customer_c", collation: { locale: "en", strength: 2 } });
db.orders.createIndex({ total: 1 }, { name: "open_a", partialFilterExpression: { status: "CANARY" } });
db.orders.createIndex({ total: 1 }, { name: "open_b", partialFilterExpression: { status: 42 } });
db.orders.createIndex({ coupon: 1 }, { hidden: true });

// An unbounded, indexed array in a large document, and a validator that only warns.
db.createCollection("threads", { validator: { $jsonSchema: { bsonType: "object" } }, validationAction: "warn" });
db.threads.insertMany(many(20, (i) => ({
  _id: oid(i), comments: many(i ? 3 : 12000, (n) => ({ by: oid(n), text: "CANARY".repeat(20) })),
})));
db.threads.createIndex({ "comments.by": 1 });

// Two arrays under one compound index: legal until one document holds both.
db.products.insertMany(many(40, (i) => ({ _id: oid(i), ...(i % 2 ? { sizes: ["CANARY"] } : { colors: ["CANARY"] }) })));
db.products.createIndex({ sizes: 1, colors: 1 });

// Data used as field names, by shape and by number.
db.scores.insertMany(many(120, (i) => ({
  _id: oid(i), by_user: { [`CANARY${i}@example.test`]: { points: i } }, by_word: { ["CANARYword" + i]: i },
})));

// A TTL index on text never expires anything. The one on a date is correct.
db.sessions.insertMany(many(30, (i) => ({ _id: oid(i), expires_at: "CANARY", seen_at: new Date(Date.now() + 9e8) })));
db.sessions.createIndex({ expires_at: 1 }, { expireAfterSeconds: 0 });
db.sessions.createIndex({ seen_at: 1 }, { expireAfterSeconds: 86400 });
db.createView("order_view", "orders", []);
db.createCollection("metrics", { timeseries: { timeField: "at", metaField: "host" } });
db.metrics.insertMany(many(20, (i) => ({ at: day(i), host: "CANARY", load: i })));

if (sharded) {
  sh.shardCollection(db.getName() + ".events", { created_at: 1 });
  sh.shardCollection(db.getName() + ".visits", { tenant_id: "hashed" });
  db.visits.insertMany(many(400, (i) => ({ tenant_id: i % 40, seq: i })));
  db.visits.createIndex({ seq: 1 });
}
db.events.insertMany(many(100, (i) => ({ _id: oid(i), created_at: day(i), kind: "CANARY" })));
