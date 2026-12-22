// Copy to .dba/queries.js. One entry per hot query, written exactly as the application sends it, with
// parameters that match documents in the fixture. Names must equal those in .dba/plans.json.
globalThis.dba = {
  context: "mongodb-orders-fixture-v1",
  queries: {
    tenant_feed: () => db.orders.find({ tenantId: 7, state: "open" }).sort({ createdAt: -1, _id: -1 }).limit(50)
      .explain("executionStats"),
    order_with_customer: () => db.orders.explain("executionStats").aggregate([
      { $match: { tenantId: 7, state: "open" } }, { $sort: { createdAt: -1, _id: -1 } }, { $limit: 20 },
      { $lookup: { from: "customers", localField: "customerId", foreignField: "_id", as: "customer" } },
    ]),
    close_stale: () => db.runCommand({
      explain: { update: "orders", updates: [{ q: { tenantId: 7, state: "stale" }, u: { $set: { state: "closed" } }, multi: true }] },
      verbosity: "executionStats",
    }),
  },
};
