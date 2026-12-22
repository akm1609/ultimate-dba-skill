// Records every query a test suite runs, using the profiler, and prints a report for check_plans.py.
//   DBA_RECORD=start  DBA_DISPOSABLE=app_test mongosh --quiet "$TEST_URI" record_mongodb.js
//   ... run the tests against the same database ...
//   DBA_RECORD=report DBA_DISPOSABLE=app_test mongosh --quiet "$TEST_URI" record_mongodb.js > recorded-report.json
// For a disposable test database only: it drops system.profile and profiles every operation. DBA_DISPOSABLE must
// repeat the database name. Connect to a standalone or replica set, since mongos has no profiler.
// The report holds field names, index keys and counts, never query values.
(() => {
  const mode = process.env.DBA_RECORD;
  if (process.env.DBA_DISPOSABLE !== db.getName()) throw new Error("set DBA_DISPOSABLE to the name of this disposable database");
  if (db.hello().msg === "isdbgrid") throw new Error("mongos has no profiler: record on a standalone or replica set");
  const profile = db.getCollection("system.profile");
  const before = db.setProfilingLevel(0);

  if (mode === "start") {
    profile.drop();
    db.createCollection("system.profile", { capped: true, size: Number(process.env.DBA_PROFILE_MB || 256) * 1024 * 1024 });
    db.setProfilingLevel(2, { sampleRate: 1 });
    db.getCollection("dba_marker").find({}).comment("dba-record-start").toArray();
    print("recording " + db.getName());
    return;
  }
  if (mode !== "report") throw new Error("DBA_RECORD must be start or report");
  if (before.was !== 2 || before.sampleRate !== 1 || before.filter) {
    throw new Error("incomplete recording: the profiler was turned off or limited after start. Record again");
  }
  // The first entry is overwritten when the capped collection wraps, and lost when tests drop the database.
  if (!profile.findOne({ "command.comment": "dba-record-start" })) {
    throw new Error("incomplete recording: tests dropped the database, or the profile needs a larger DBA_PROFILE_MB");
  }

  const GROUPS = ["$group", "$count", "$sortByCount", "$bucket", "$bucketAuto", "$facet"];
  const plain = (v) => v !== null && typeof v === "object" && !Array.isArray(v) && !v._bsontype && !(v instanceof Date) && !(v instanceof RegExp);
  // Keep names and operators, replace every value. Outside filters, "$field" paths stay because they define the shape.
  const mask = (v, paths) => {
    if (Array.isArray(v)) return v.some(plain) ? v.map((x) => mask(x, paths)) : "?";
    if (plain(v)) return Object.fromEntries(Object.entries(v).map(([k, x]) => [k, mask(x, paths)]));
    return paths && typeof v === "string" && /^\$\$?[A-Za-z_][\w.]*$/.test(v) ? v : "?";
  };
  const directions = (sort) => Object.fromEntries(Object.entries(sort).map(([k, v]) => [k, plain(v) ? mask(v) : Number(v)]));
  const stage = (s) => {
    const name = Object.keys(s)[0], body = s[name];
    if (name === "$match") return { $match: mask(body) };
    if (name === "$sort") return { $sort: directions(body) };
    if (name === "$lookup") {
      const kept = Object.fromEntries(["from", "localField", "foreignField"].filter((k) => k in body).map((k) => [k, body[k]]));
      return { $lookup: Array.isArray(body.pipeline) ? { ...kept, pipeline: body.pipeline.map(stage) } : kept };
    }
    return { [name]: mask(body, true) };
  };
  const lookups = (pipeline) => pipeline.flatMap((s) => {
    const inner = Object.values(s).flatMap((b) => (plain(b) ? Object.values(b) : [])).filter((x) => Array.isArray(x) && x.some(plain));
    return (s.$lookup ? [s.$lookup] : []).concat(inner.flatMap(lookups));
  });
  const joined = new Map();
  const unindexed = ({ from, foreignField }) => {
    if (typeof from !== "string" || !foreignField || foreignField === "_id") return false;
    if (!joined.has(from)) {
      const real = db.getCollectionInfos({ name: from, type: "collection" }).length;
      joined.set(from, real ? db.getCollection(from).getIndexes().filter((i) => !i.hidden && !i.partialFilterExpression)
        .map((i) => Object.keys(i.key)[0]) : null);
    }
    const leading = joined.get(from);
    return leading !== null && !leading.includes(foreignField) && !leading.includes("$**");
  };

  const shapes = new Map();
  let operations = 0;
  profile.find({ planSummary: { $exists: true }, ns: { $not: /\.(system\.|dba_marker$)/ } }).forEach((p) => {
    const c = (p.op === "getmore" ? p.originatingCommand : p.command) || {};
    const ns = p.ns.slice(p.ns.indexOf(".") + 1);
    const kind = p.op === "update" || p.op === "remove" ? p.op : ["find", "aggregate", "count", "distinct", "findAndModify"].find((k) => k in c);
    if (!kind && !("$truncated" in c)) return;
    const filter = c.filter || c.query || c.q || {};
    const empty = Object.keys(filter).length === 0;
    if (kind === "remove" && empty) return; // fixture cleanup
    operations += 1;
    const pipeline = Array.isArray(c.pipeline) ? c.pipeline : [];
    const names = pipeline.map((s) => Object.keys(s)[0]);
    const group = names.findIndex((n) => GROUPS.includes(n)), sorted = names.indexOf("$sort");
    const shape = kind === undefined ? "(command too long for the profiler)"
      : kind === "aggregate" ? `aggregate ${JSON.stringify(pipeline.map(stage))}`
        : `${kind} ${JSON.stringify(mask(filter))}${c.key && kind === "distinct" ? ` key ${c.key}` : ""}`
          + (c.sort ? ` sort ${JSON.stringify(directions(c.sort))}` : "");
    const id = `${ns}.${shape}`;
    const seen = shapes.get(id) || { shape: id, calls: 0, plans: [], scan: false, sort: false, lookup_scan: [], examined: [] };
    shapes.set(id, seen);
    if (p.op !== "getmore") seen.calls += 1;
    if (!seen.plans.includes(p.planSummary)) seen.plans.push(p.planSummary);
    // Reading the first few documents of a collection without a filter is not a scan.
    const first = empty && !c.sort && (kind === "find" && c.limit || kind === "findAndModify" || kind === "update" && !c.multi);
    if (/COLLSCAN/.test(p.planSummary) && !first) seen.scan = true;
    // A sort on computed groups cannot use an index.
    if (p.hasSortStage && (group < 0 || sorted >= 0 && sorted < group)) seen.sort = true;
    seen.lookup_scan = [...new Set(lookups(pipeline).filter(unindexed).map((l) => `${l.from}.${l.foreignField}`))];
    const results = p.op === "update" || kind === "findAndModify" ? p.nMatched : p.op === "remove" ? p.ndeleted
      : ["count", "distinct"].includes(kind) || group >= 0 ? undefined : p.nreturned;
    if (results !== undefined) {
      const pair = [Number(p.docsExamined || 0), Number(results)];
      if (!seen.examined.some((x) => x[0] === pair[0] && x[1] === pair[1])) seen.examined.push(pair);
    }
  });
  print(JSON.stringify({ recorded: { operations, shapes: [...shapes.values()] } }, null, 1));
})();
