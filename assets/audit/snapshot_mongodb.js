// Read-only schema snapshot for MongoDB 7.0+ (self-managed or Atlas). Prints one JSON document.
//   mongosh --quiet "$MONGODB_URI" assets/audit/snapshot_mongodb.js > snapshot.json
// The URI must name the database. The read role is enough. clusterMonitor adds index usage and shard keys.
// MongoDB has no declared schema, so this reads a random sample of documents into the mongosh process:
// at most DBA_SAMPLE (default 1000) documents or about 64 MB per collection, 30 seconds each.
// Only field names, BSON types, counts and sizes are printed, never field values. Literals in partial index
// filters become ?1, ?2. Keys that look like data (IDs, emails, dates, numbers) are printed as *.
// Review the file before sharing it: other names can still be sensitive.
(() => {
  const SAMPLE = Math.max(1, Math.floor(Number(process.env.DBA_SAMPLE) || 1000));
  const SAMPLE_BYTES = 64 * 1024 * 1024;
  const MAX_MS = 30000;
  const MAX_DEPTH = 10;
  const DATA_KEY = /@|^\d+$|^[0-9a-f]{24}$|^[0-9a-f]{8}-[0-9a-f]{4}-|^\d{4}-\d{2}|^\+?\d[\d\s-]{6,}$|^.{65,}$/i;
  const name = db.getName();
  if (["admin", "config", "local"].includes(name)) {
    console.error(`Name the application database in the URI, not ${name}.`);
    quit(2);
  }
  const hello = db.hello();
  const sharded = hello.msg === "isdbgrid";
  const out = {
    format: "dba-schema-snapshot/1", engine: "mongodb", version: db.version(),
    captured_at: new Date().toISOString().replace(/\.\d+Z$/, "Z"), stats_since: null,
    in_recovery: hello.secondary === true, sharded, sample_limit: SAMPLE,
    tables: [], columns: [], constraints: [], indexes: [], sequences: [], skipped: [],
  };
  const attempt = (collection, probe, run) => {
    try {
      const value = run(); // mongosh awaits an assignment, but not a bare return, so errors would escape here
      return value;
    } catch (error) {
      out.skipped.push({ collection, probe, reason: error.codeName || error.name || "error" });
      return null;
    }
  };
  const typeOf = (v) => {
    if (v === null) return "null";
    if (v === undefined) return "undefined";
    const names = {
      ObjectId: "objectId", Int32: "int", Long: "long", Double: "double", Decimal128: "decimal", Timestamp: "timestamp",
      BSONRegExp: "regex", Code: "javascript", BSONSymbol: "symbol", MinKey: "minKey", MaxKey: "maxKey", DBRef: "dbRef",
    };
    if (v._bsontype === "Binary" || v._bsontype === "UUID") return v.sub_type === 4 ? "uuid" : "binData";
    if (names[v._bsontype]) return names[v._bsontype];
    const tag = Object.prototype.toString.call(v).slice(8, -1);
    return { String: "string", Boolean: "bool", Date: "date", Array: "array", RegExp: "regex", Number: "double" }[tag]
      || "object";
  };
  const count = (map, key) => { map[key] = (map[key] || 0) + 1; };

  function profile(docs, collapsed) {
    const fields = new Map();
    const objects = new Map();
    const visit = (object, prefix, depth) => {
      let level = objects.get(prefix);
      if (!level) objects.set(prefix, level = { seen: 0, keys: new Map(), data: false });
      level.seen += 1;
      for (const [key, value] of Object.entries(object)) {
        level.keys.set(key, (level.keys.get(key) || 0) + 1);
        const hidden = collapsed.has(prefix) || DATA_KEY.test(key);
        level.data = level.data || hidden;
        const path = (prefix ? prefix + "." : "") + (hidden ? "*" : key);
        let field = fields.get(path);
        if (!field) {
          fields.set(path, field = {
            parent: prefix, hidden, present: 0, types: Object.create(null), elements: Object.create(null), max: null,
          });
        }
        const type = typeOf(value);
        field.present += 1;
        count(field.types, type);
        if (type === "object" && depth < MAX_DEPTH) visit(value, path, depth + 1);
        if (type === "array") {
          field.max = Math.max(field.max || 0, value.length);
          for (const item of value) {
            const itemType = typeOf(item);
            count(field.elements, itemType);
            if (itemType === "object" && depth < MAX_DEPTH) visit(item, path, depth + 1);
          }
        }
      }
    };
    for (const doc of docs) visit(doc, "", 0);
    return { fields, objects };
  }

  // Many distinct keys that each appear rarely are data used as field names. Collapse them and look again.
  function shape(docs) {
    const collapsed = new Set();
    for (;;) {
      const result = profile(docs, collapsed);
      const before = collapsed.size;
      for (const [prefix, level] of result.objects) {
        const uses = [...level.keys.values()].reduce((a, b) => a + b, 0);
        if (level.keys.size > 50 && uses / level.keys.size < level.seen * 0.2) collapsed.add(prefix);
      }
      if (collapsed.size === before) return result;
    }
  }

  const infos = db.getCollectionInfos().filter((c) => c.type !== "view" && !c.name.startsWith("system."));
  for (const info of infos.sort((a, b) => (a.name < b.name ? -1 : 1))) {
    const coll = db.getCollection(info.name);
    const options = info.options || {};
    const stats = attempt(info.name, "size", () =>
      coll.aggregate([{ $collStats: { storageStats: {} } }], { maxTimeMS: MAX_MS }).toArray()
        .map((s) => s.storageStats)) || [];
    const sum = (key) => (stats.length ? stats.reduce((n, s) => n + Number(s[key] || 0), 0) : null);
    const rows = sum("count");
    const average = rows ? sum("size") / rows : 0;
    const limit = Math.max(1, Math.min(SAMPLE, average ? Math.floor(SAMPLE_BYTES / average) : SAMPLE));
    const docs = attempt(info.name, "sample", () => coll.aggregate(
      [{ $sample: { size: limit } }, { $replaceRoot: { newRoot: { d: "$$ROOT", b: { $bsonSize: "$$ROOT" } } } }],
      { maxTimeMS: MAX_MS, promoteValues: false }).toArray());
    const { fields, objects } = shape((docs || []).map((d) => d.d));

    const shard = sharded ? attempt(info.name, "shard key", () => {
      const catalog = db.getSiblingDB("config").collections;
      return catalog.findOne({ _id: `${name}.${info.name}` })
        || catalog.findOne({ _id: `${name}.system.buckets.${info.name}` });
    }) : null;
    out.tables.push({
      schema: name, name: info.name, kind: info.type || "collection", comment: null, rows,
      bytes: stats.length ? sum("size") + sum("totalIndexSize") : null,
      avg_doc_bytes: rows ? Math.round(average) : null,
      max_doc_bytes: docs && docs.length ? Math.max(...docs.map((d) => Number(d.b))) : null,
      sampled: docs ? docs.length : null, capped: options.capped === true,
      validator: options.validator ? {
        json_schema: Boolean(options.validator.$jsonSchema),
        level: options.validationLevel || "strict", action: options.validationAction || "error",
      } : null,
      shard_key: shard ? Object.entries(shard.key).map(([field, kind]) => ({ name: field, hashed: kind === "hashed" }))
        : null,
      dynamic_keys: [...objects].filter(([, level]) => level.data)
        .map(([path, level]) => ({ path: path || "(root)", distinct: level.keys.size })),
    });
    let position = 0;
    for (const [path, field] of fields) {
      const parents = objects.get(field.parent).seen;
      out.columns.push({
        schema: name, table: info.name, name: path, position: position += 1,
        type: Object.keys(field.types).filter((t) => t !== "null").sort().join("|") || "null",
        types: field.types, elements: field.max === null ? null : field.elements, max_elements: field.max,
        present: field.present, missing: field.hidden ? 0 : parents - field.present,
        nullable: Boolean(field.types.null) || (!field.hidden && parents > field.present),
      });
    }
    out.constraints.push({ schema: name, table: info.name, name: "_id_", kind: "p", columns: ["_id"] });

    const usage = attempt(info.name, "index usage", () =>
      coll.aggregate([{ $indexStats: {} }], { maxTimeMS: MAX_MS }).toArray());
    const literals = new Map();
    const redact = (value, key) => {
      if (key === "$exists" || key === "$type") return value;
      if (Array.isArray(value)) return value.map((v) => redact(v));
      if (typeOf(value) === "object") {
        return Object.fromEntries(Object.entries(value).map(([k, v]) => [k, redact(v, k)]));
      }
      const literal = EJSON.stringify(value);
      if (!literals.has(literal)) literals.set(literal, `?${literals.size + 1}`);
      return literals.get(literal);
    };
    for (const index of attempt(info.name, "indexes", () => coll.getIndexes()) || []) {
      const text = Boolean(index.weights);
      const keys = text ? Object.keys(index.weights).map((k) => [k, "text"]) : Object.entries(index.key);
      const special = keys.map(([, v]) => v).find((v) => typeof v === "string");
      const used = usage ? usage.filter((u) => u.name === index.name) : [];
      const since = used.map((u) => u.accesses.since.toISOString()).sort().pop();
      out.indexes.push({
        schema: name, table: info.name, name: index.name,
        method: special || (keys.some(([k]) => k.endsWith("$**")) ? "wildcard" : "btree"),
        columns: keys.map(([k, v]) => ({ name: k, desc: Number(v) < 0, expression: false })), include: [],
        unique: index.unique === true || index.name === "_id_", primary: index.name === "_id_", valid: true,
        visible: index.hidden !== true, partial: Boolean(index.partialFilterExpression || index.sparse),
        predicate: index.partialFilterExpression ? JSON.stringify(redact(index.partialFilterExpression))
          : index.sparse ? "sparse" : null,
        collation: index.collation ? `${index.collation.locale}/${index.collation.strength}` : null,
        ttl_seconds: index.expireAfterSeconds === undefined ? null : Number(index.expireAfterSeconds),
        scans: used.length ? used.reduce((n, u) => n + Number(u.accesses.ops), 0) : null,
        stats_since: since ? since.replace(/\.\d+Z$/, "Z") : null,
        bytes: stats.length && stats[0].indexSizes
          ? stats.reduce((n, s) => n + Number((s.indexSizes || {})[index.name] || 0), 0) : null,
      });
    }
  }
  print(EJSON.stringify(out, null, 1));
})();
