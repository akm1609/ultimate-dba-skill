// Good and bad plans for the check_plans.py test. The example workload is included unchanged.
load("/repo/assets/project/queries.example.js");
const run = "executionStats";
const orders = db.orders;
const write = (command) => () => db.runCommand({ explain: command, verbosity: run });
Object.assign(globalThis.dba.queries, {
  by_id: () => orders.find({ _id: orders.findOne()._id }).explain(run),
  covered_count: () => orders.explain(run).count({ tenantId: 7 }),
  grouped: () => orders.explain(run).aggregate([{ $match: { tenantId: 7 } }, { $group: { _id: "$state", n: { $sum: 1 } } }]),
  delete_stale: write({ delete: "orders", deletes: [{ q: { tenantId: 7, state: "stale" }, limit: 0 }] }),
  update_by_id: write({ update: "orders", updates: [{ q: { _id: orders.findOne()._id }, u: { $set: { state: "x" } } }] }),
  collection_scan: () => orders.find({ note: "CANARY" }).explain(run),
  scan_delete: write({ delete: "orders", deletes: [{ q: { note: "CANARY" }, limit: 0 }] }),
  memory_sort: () => orders.find({ tenantId: 7 }).sort({ total: 1 }).limit(5)
    .hint("tenantId_1_state_1_createdAt_-1__id_-1").explain(run),
  pipeline_sort: () => orders.explain(run).aggregate([
    { $match: { tenantId: 7 } }, { $group: { _id: "$customerId", n: { $sum: 1 } } }, { $sort: { n: -1 } }]),
  unselective: () => orders.find({ tenantId: 7, total: 3 }).explain(run),
  lookup_scan: () => orders.explain(run).aggregate([
    { $match: { tenantId: 7, state: "stale" } },
    { $lookup: { from: "customers", localField: "customerId", foreignField: "code", as: "c" } }]),
  no_results: () => orders.find({ tenantId: 999 }).explain(run),
  all_shards: () => orders.find({ total: { $gte: 0 } }).hint({ total: 1 }).explain(run),
});
