// A test suite's queries, good and bad, for the recorder. Comments name the case and are not part of the shape.
db.customers.insertMany(Array.from({ length: 100 }, (_, i) => ({ _id: i, code: i, ref: i })));
db.customers.createIndex({ ref: 1 });
db.orders.insertMany(Array.from({ length: 4000 }, (_, i) => ({ _id: i, t: i % 20, s: i % 2 ? "open" : "closed", at: i, c: i % 100, x: i % 97, note: "CANARY" })));
db.orders.createIndex({ t: 1, s: 1, at: -1 });
const o = db.orders;
const join = (field, extra = {}) => [{ $match: { t: 7 } }, { $limit: 20 }, { $lookup: { from: "customers", localField: "c", foreignField: field, as: "q", ...extra } }];
// Good
o.find({ t: 7, s: "open" }).sort({ at: -1 }).limit(5).toArray();
o.find({ t: 8, s: "CANARY" }).sort({ at: -1 }).limit(5).toArray(); // same shape, other values
o.find({ t: { $in: [1, 2] } }).batchSize(50).toArray();
o.findOne({ _id: 5 }); o.findOne();
o.aggregate(join("_id")).toArray(); o.aggregate(join("ref")).toArray();
o.aggregate([{ $match: { t: 7 } }, { $group: { _id: "$s", n: { $sum: 1 } } }, { $sort: { n: -1 } }]).toArray();
o.countDocuments({ t: 7 });
o.updateOne({ _id: 3 }, { $set: { y: "CANARY" } });
o.find({ _id: { $in: Array.from({ length: 20000 }, (_, i) => i) } }).toArray();
db.missing.find({ a: "CANARY" }).toArray();
db.createView("active", "customers", [{ $match: { code: { $gte: 0 } } }]);
const first = [{ $match: { t: 7 } }, { $limit: 5 }];
const graph = (field) => [...first, { $graphLookup: { from: "customers", startWith: "$c", connectFromField: "code", connectToField: field, as: "q", maxDepth: 1 } }];
const inner = (field, op = "$eq") => ({ $lookup: { from: "customers", let: { k: "$c" }, pipeline: [{ $match: { $expr: { [op]: [`$${field}`, "$$k"] } } }], as: "q" } });
o.aggregate(graph("ref")).toArray();
o.aggregate([...first, inner("ref")]).toArray();
o.aggregate([...first, { $unionWith: { coll: "customers", pipeline: [{ $match: { ref: 5 } }] } }]).toArray();
o.aggregate([...first, { $unionWith: { coll: "customers", pipeline: [{ $limit: 2 }] } }]).toArray();
o.aggregate([...first, { $lookup: { from: "active", localField: "c", foreignField: "ref", as: "q" } }]).toArray();
o.aggregate([...first, { $lookup: { from: "customers", let: { k: "$c", d: { $add: [new Date(0), "$at"] } }, pipeline: [{ $match: { $expr: { $and: [ // only a date stand-in works
  { $eq: ["$ref", "$$k"] }, { $ne: ["$at", { $dateAdd: { startDate: "$$d", unit: "day", amount: 1 } }] }] } } }], as: "q" } }]).toArray();
o.aggregate([...first, { $lookup: { from: "absent", localField: "c", foreignField: "z", as: "q" } }]).toArray(); // only a note
db.scratch.insertOne({ a: 1 }); db.scratch.deleteMany({});
// Bad
o.find({ note: "CANARY2" }).toArray();
o.find({ t: 7 }).sort({ x: 1 }).toArray();
o.aggregate(join("code")).toArray();
o.aggregate([{ $match: { t: 7 } }, { $limit: 20 }, { $lookup: { from: "customers", let: { k: "$c" }, pipeline: [{ $match: { $expr: { $eq: ["$code", "$$k"] } } }], as: "q" } }]).toArray();
o.aggregate(graph("code")).toArray();
o.aggregate([...first, { $unionWith: { coll: "customers", pipeline: [{ $match: { code: 5 } }] } }]).toArray();
o.aggregate([...first, { $unionWith: "scratch" }]).toArray();
o.aggregate([...first, { $facet: { a: [inner("code", "$lt")] } }]).toArray();
o.aggregate([...first, { $lookup: { from: "active", localField: "c", foreignField: "code", as: "q" } }]).toArray();
o.aggregate([...first, { $lookup: { from: "customers", let: { k: "$c" }, pipeline: [{ $match: { $expr: { $eq: ["$ref", "$$k"] } } }, inner("code", "$gt")], as: "q" } }]).toArray();
o.updateMany({ t: 7, x: 5 }, { $set: { y: 1 } });
o.deleteMany({ x: 96 });
db.runCommand({ count: "orders", query: { x: 3 } });
