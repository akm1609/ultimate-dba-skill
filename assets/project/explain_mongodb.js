// Runs the project's reviewed queries with explain("executionStats") and prints a report for check_plans.py.
//   mongosh --quiet "$FIXTURE_URI" explain_mongodb.js > plans-report.json
// DBA_QUERIES names the query file (default .dba/queries.js, see queries.example.js). Reads are executed.
// Updates and deletes are planned and matched but not applied. Use a disposable fixture, never a live database.
// Query values, filters and server details are removed from the output.
(() => {
  load(process.env.DBA_QUERIES || ".dba/queries.js");
  const { context, queries } = globalThis.dba;
  const DROP = new Set([
    "command", "parsedQuery", "filter", "indexBounds", "serverInfo", "serverParameters", "slotBasedPlan",
    "rejectedPlans", "allPlansExecution", "$clusterTime", "operationTime", "connectionString", "host",
    "seekKeyLow", "seekKeyHigh", "expressions", "projections",
  ]);
  const VALUES = new Set(["$match", "$lookup", "$graphLookup", "$unionWith", "$facet", "$mergeCursors"]);
  const strip = (node) => {
    if (Array.isArray(node)) return node.map(strip);
    if (node === null || typeof node !== "object" || node._bsontype) return node;
    return Object.fromEntries(Object.entries(node).filter(([key]) => !DROP.has(key))
      .map(([key, value]) => [key, VALUES.has(key) ? {} : strip(value)]));
  };
  const plans = {};
  for (const [name, explain] of Object.entries(queries)) plans[name] = strip(explain());
  print(EJSON.stringify({ context, plans }, null, 1));
})();
