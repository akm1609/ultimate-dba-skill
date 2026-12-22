// Opt-in data probes for MongoDB. Each one scans a whole collection, so run it only with separate authorization,
// on an analytics node or a restored copy. Copy one probe, replace its {{placeholders}} and run it with mongosh.
// Results hold types, counts and sizes only, never field values.
const options = { maxTimeMS: 60000, allowDiskUse: true };
const show = (name, rows) => print(name + " " + EJSON.stringify(rows));

// 1. Exact BSON types of a field, including missing and null. The snapshot only samples.
show("field_types", db.getCollection("{{collection}}").aggregate([
  { $group: { _id: { $type: "${{field}}" }, documents: { $sum: 1 } } }, { $sort: { documents: -1 } },
], options).toArray());

// 2. Largest documents and array lengths. A random sample usually misses the few outliers that hurt.
show("extremes", db.getCollection("{{collection}}").aggregate([
  { $group: {
    _id: null, documents: { $sum: 1 }, max_bytes: { $max: { $bsonSize: "$$ROOT" } },
    max_elements: { $max: { $cond: [{ $isArray: "${{array_field}}" }, { $size: "${{array_field}}" }, 0] } },
    over_1_mib: { $sum: { $cond: [{ $gt: [{ $bsonSize: "$$ROOT" }, 1048576] }, 1, 0] } },
  } }, { $project: { _id: 0 } },
], options).toArray());

// 3. References without a target, split by type: a type mismatch looks exactly like an orphan.
show("orphans", db.getCollection("{{collection}}").aggregate([
  { $match: { "{{reference}}": { $ne: null } } },
  { $lookup: { from: "{{target}}", localField: "{{reference}}", foreignField: "_id", as: "hit",
    pipeline: [{ $project: { _id: 1 } }] } },
  { $match: { hit: { $size: 0 } } },
  { $group: { _id: { $type: "${{reference}}" }, documents: { $sum: 1 } } },
], options).toArray());

// 4. Duplicates that would block a unique index. Missing and null count as one shared value.
show("duplicate_key", db.getCollection("{{collection}}").aggregate([
  { $group: { _id: "${{field}}", n: { $sum: 1 } } }, { $match: { n: { $gt: 1 } } },
  { $group: { _id: null, duplicate_keys: { $sum: 1 }, documents: { $sum: "$n" }, largest: { $max: "$n" } } },
  { $project: { _id: 0 } },
], options).toArray());
