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
  // Keep names and operators, replace every value. In expressions, "$field" paths stay because they define the shape.
  const path = (v) => typeof v === "string" && /^\$\$?[A-Za-z_][\w.]*$/.test(v);
  const mask = (v, paths) => {
    if (Array.isArray(v)) return v.some((x) => plain(x) || (paths && path(x))) ? v.map((x) => mask(x, paths)) : "?";
    if (plain(v)) return Object.fromEntries(Object.entries(v).map(([k, x]) => [k, k === "$literal" ? "?" : mask(x, paths || k === "$expr")]));
    return paths && path(v) ? v : "?";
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
    if (name === "$graphLookup") {
      const kept = Object.fromEntries(["from", "connectFromField", "connectToField"].map((k) => [k, body[k]]));
      return { $graphLookup: body.restrictSearchWithMatch ? { ...kept, restrictSearchWithMatch: mask(body.restrictSearchWithMatch) } : kept };
    }
    if (name === "$unionWith") {
      const { coll, pipeline } = plain(body) ? body : { coll: body };
      return { $unionWith: { ...(coll ? { coll } : {}), ...(pipeline ? { pipeline: pipeline.map(stage) } : {}) } };
    }
    if (name === "$facet") return { $facet: Object.fromEntries(Object.entries(body).map(([k, v]) => [k, v.map(stage)])) };
    return { [name]: mask(body, true) };
  };
  // Every collection a pipeline joins, at any depth. The profiler names only the outer collection's index, and 7.0 can
  // leave out the documents a join reads, so each joined collection is judged on its own.
  const JOINS = ["$lookup", "$graphLookup", "$unionWith", "$facet"];
  const joins = (pipeline, vars = []) => pipeline.flatMap((s) => {
    const name = Object.keys(s)[0], body = s[name];
    if (name === "$facet") return Object.values(body).flatMap((x) => joins(x, vars));
    if (name === "$graphLookup") return [{ from: body.from, field: body.connectToField }];
    if (name === "$unionWith") {
      const { coll, pipeline: inner = [] } = plain(body) ? body : { coll: body };
      return [{ from: coll, inner, vars: [] }, ...joins(inner)];
    }
    if (name !== "$lookup") return [];
    const seen = [...vars, ...Object.keys(body.let || {})], inner = body.pipeline || [];
    return [body.foreignField ? { from: body.from, field: body.foreignField } : { from: body.from, inner, vars: seen }, ...joins(inner, seen)];
  });
  const scans = (node) => node !== null && typeof node === "object"
    && (node.stage === "COLLSCAN" || Object.entries(node).some(([k, v]) => k !== "rejectedPlans" && scans(v)));
  // Plan a joined pipeline without running it. Values from the outer document are unknown, so try stand-ins of each type.
  const planned = (from, inner, vars) => {
    const cut = inner.findIndex((s) => JOINS.includes(Object.keys(s)[0]));
    const pipeline = cut < 0 ? inner : inner.slice(0, cut);
    for (const value of [1, "x", new Date(), [1], new ObjectId(), null]) {
      try {
        return scans(db.runCommand({ explain: { aggregate: from, pipeline, cursor: {}, let: Object.fromEntries(vars.map((v) => [v, value])) },
          verbosity: "queryPlanner" })) ? "scan" : "ok";
      } catch (error) { /* a stand-in of the wrong type */ }
    }
    return "unknown";
  };
  const collections = new Map(db.getCollectionInfos().map((c) => [c.name, c.type]));
  const leading = new Map(), judged = new Map();
  const judge = ({ from, field, inner, vars }) => {
    if (typeof from !== "string" || field === "_id") return {}; // $documents has no collection
    if (!collections.has(from)) return { unjudged: `${from} did not exist when the report was made` };
    if (field && collections.get(from) === "collection") {
      if (!leading.has(from)) {
        leading.set(from, db.getCollection(from).getIndexes().filter((i) => !i.hidden && !i.partialFilterExpression).map((i) => Object.keys(i.key)[0]));
      }
      return leading.get(from).some((k) => k === field || k === "$**") ? {} : { scan: `${from}.${field}` };
    }
    // Taking the first few documents without a filter is not a scan.
    if (!field && inner.length && "$limit" in inner[0]) return {};
    const pipeline = field ? [{ $match: { [field]: 1 } }] : inner, key = EJSON.stringify([from, pipeline, vars || []]);
    if (!judged.has(key)) judged.set(key, planned(from, pipeline, vars || []));
    const verdict = judged.get(key), label = field ? `${from}.${field}` : `${from} (joined pipeline)`;
    return verdict === "ok" ? {} : { scan: verdict === "scan" ? label : `${label}, whose plan could not be read` };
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
    const seen = shapes.get(id) || { shape: id, calls: 0, plans: [], scan: false, sort: false, lookup_scan: [], unjudged: [], examined: [] };
    shapes.set(id, seen);
    if (p.op !== "getmore") seen.calls += 1;
    if (!seen.plans.includes(p.planSummary)) seen.plans.push(p.planSummary);
    // Reading the first few documents of a collection without a filter is not a scan.
    const first = empty && !c.sort && (kind === "find" && c.limit || kind === "findAndModify" || kind === "update" && !c.multi);
    if (/COLLSCAN/.test(p.planSummary) && !first) seen.scan = true;
    // A sort on computed groups cannot use an index.
    if (p.hasSortStage && (group < 0 || sorted >= 0 && sorted < group)) seen.sort = true;
    if (p.op !== "getmore") {
      for (const { scan, unjudged } of joins(pipeline).map(judge)) {
        if (scan && !seen.lookup_scan.includes(scan)) seen.lookup_scan.push(scan);
        if (unjudged && !seen.unjudged.includes(unjudged)) seen.unjudged.push(unjudged);
      }
    }
    const results = p.op === "update" || kind === "findAndModify" ? p.nMatched : p.op === "remove" ? p.ndeleted
      : ["count", "distinct"].includes(kind) || group >= 0 ? undefined : p.nreturned;
    if (results !== undefined) {
      const pair = [Number(p.docsExamined || 0), Number(results)];
      if (!seen.examined.some((x) => x[0] === pair[0] && x[1] === pair[1])) seen.examined.push(pair);
    }
  });
  print(JSON.stringify({ recorded: { operations, shapes: [...shapes.values()] } }, null, 1));
})();
