#!/usr/bin/env python3
"""Audit a dba schema snapshot: list design findings, print a compact digest or split the schema
into review groups. Reads only the snapshot file. No database access."""

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

FORMAT = "dba-schema-snapshot/1"
SEVERITIES = ("critical", "high", "medium", "low", "info")
RANK = {name: rank for rank, name in enumerate(SEVERITIES)}

# rule: (why it matters, generic fix). Findings add the object-specific detail.
RULES = {
    "sequence-exhaustion": (
        "Inserts fail outright when the key reaches its type limit.",
        "Plan the bigint move now: new column, dual write, backfill, switch. Widening in place rewrites "
        "the table under an exclusive lock (PostgreSQL) or the COPY algorithm (MySQL). Widen referencing columns too."),
    "no-primary-key": (
        "Rows cannot be addressed reliably: duplicates creep in and replication, CDC and online schema "
        "tools degrade or refuse the table.",
        "Promote an existing NOT NULL unique key or add an identity key. Count duplicates on the business "
        "key first (profile probe 1)."),
    "non-transactional-engine": (
        "No transactions, crash recovery or foreign keys, and writes lock the whole table.",
        "Convert to InnoDB with a rehearsed rebuild and add a primary key in the same change."),
    "no-foreign-keys": (
        "Referential integrity relies entirely on application code: orphans and mismatched key types go undetected.",
        "Start with the inferred relationships listed under missing-foreign-key. Count orphans (probe 4), "
        "repair them, then add constraints in stages."),
    "fk-type-mismatch": (
        "A reference and the key it points to use different types: comparisons cast and the narrower side overflows first.",
        "Widen the narrower column to the referenced type with a staged change (references/adv-changes.md)."),
    "fk-missing-index": (
        "Deleting or updating a parent key scans the child table under lock, and parent-to-child joins scan too.",
        "Index the foreign key columns as the leading index columns, built online "
        "(CREATE INDEX CONCURRENTLY on PostgreSQL)."),
    "fk-not-validated": (
        "The constraint checks new writes only. Existing rows were never verified.",
        "Count orphans (probe 4), repair them, then VALIDATE CONSTRAINT (SHARE UPDATE EXCLUSIVE lock on PostgreSQL)."),
    "constraint-not-enforced": (
        "The constraint is declared NOT ENFORCED, so it documents a rule but accepts rows that break it.",
        "Count violations and repair them, add an enforced copy as NOT VALID, VALIDATE it, then drop the unenforced one. "
        "VALIDATE CONSTRAINT fails on the unenforced constraint itself."),
    "missing-foreign-key": (
        "The column looks like a reference but nothing enforces it: orphans and type drift go undetected.",
        "Confirm the relationship, count orphans (probe 4), then add the constraint: NOT VALID then VALIDATE "
        "on PostgreSQL; on MySQL plan for the COPY algorithm or an online schema tool."),
    "invalid-index": (
        "A failed or unfinished concurrent build: maintained on every write, ignored by queries.",
        "Check pg_stat_progress_create_index for a running build. Otherwise fix the cause, "
        "DROP INDEX CONCURRENTLY and rebuild."),
    "duplicate-index": (
        "Two identical indexes: double write cost and storage for no read benefit.",
        "Drop the redundant copy after checking that no hint, constraint or tool names it."),
    "redundant-index": (
        "Its key columns are a leading prefix of another index that can serve the same lookups.",
        "Confirm plans and usage, then drop it. On MySQL 8+ make it invisible first as a reversible test."),
    "copied-parent-column": (
        "The table stores a copy of a parent attribute, which drifts unless it is an intentional point-in-time value.",
        "Decide per column: a snapshot (price paid, address shipped to) should be documented and immutable; "
        "otherwise read it through the join. Measure drift with probe 3."),
    "repeating-group": (
        "Numbered columns model a list inside one row: a new item needs DDL and every query must check each column.",
        "Move the items to a child table with one row per item, a position column and a uniqueness rule."),
    "inconsistent-key-type": (
        "The same key name has different types across tables: joins cast, indexes go unused and values can overflow.",
        "Pick one type, normally the referenced key's, and migrate the others in stages."),
    "float-money": (
        "Binary floating point cannot represent most decimal amounts exactly, so totals and comparisons drift.",
        "Use numeric/decimal with explicit scale, or integer minor units (paise, cents) plus a currency column."),
    "temporal-as-text": (
        "Dates in text accept invalid values, sort as strings and cannot use date arithmetic or range scans well.",
        "Profile invalid values, then add a date/timestamp column, backfill, switch readers and retire the text column."),
    "mysql-timestamp-2038": (
        "MySQL TIMESTAMP ends at 2038-01-19 03:14:07 UTC. Far-future values such as expiry dates fail first.",
        "Use DATETIME(6) holding UTC by convention. The change rebuilds the table: use an online schema change tool."),
    "uuid-as-text": (
        "Text UUIDs take 36+ bytes instead of 16, compare with collation rules and bloat every index carrying the key.",
        "Use native uuid (PostgreSQL) or BINARY(16) (MySQL). Prefer time-ordered UUIDv7 for insert locality."),
    "legacy-utf8": (
        "utf8mb3 stores at most 3 bytes per character, so emoji and some scripts fail, and the alias is deprecated.",
        "Convert to utf8mb4 with a planned rebuild. Check index prefix limits and collation changes on unique keys first."),
    "timestamp-without-zone": (
        "Instants stored as wall-clock time become ambiguous across session zones and daylight-saving changes.",
        "Use timestamptz for instants. PostgreSQL 12+ skips the rewrite when the session TimeZone is UTC, "
        "which is correct only if stored values are UTC. Verify on a copy."),
    "always-null-column": (
        "No non-NULL values in the planner sample: likely a dead column.",
        "Confirm with probe 5 and a code search, then drop it in a later change, after a release that stops reading it."),
    "never-null-column": (
        "Nullable, but the planner sample has no NULLs: NOT NULL would document and enforce the invariant.",
        "Confirm with probe 5 and the writers, then add NOT NULL in stages "
        "(CHECK ... NOT VALID, VALIDATE, SET NOT NULL on PostgreSQL)."),
    "low-cardinality-text": (
        "A few distinct strings repeated across many rows: typos become new values and every row stores the full text.",
        "Enforce the domain with a CHECK constraint, an enum or a lookup table. A small integer key also "
        "shrinks rows and indexes."),
    "unused-index": (
        "No recorded scans in the counter window: pure write and storage cost if the window is representative.",
        "Check uniqueness, FK support, seasonal jobs and replicas before dropping. Never decide on a short window."),
    "invisible-index": (
        "Maintained on writes but ignored by the optimizer.",
        "Finish the drop test: drop it, or make it visible again."),
    "no-statistics": (
        "The planner has no statistics for this table, so estimates and stats-based checks are unreliable.",
        "Run an authorized ANALYZE and review autovacuum or persistent statistics settings."),
    "wide-table": (
        "Many columns in one row: wide rows, cold columns read with hot ones and frequent schema churn.",
        "Group columns by access pattern and lifecycle. Move cold or optional groups to 1:1 side tables "
        "when measurements justify the join."),
    "mixed-bson-types": (
        "One field holds several BSON types. Equality and range predicates match one type only, so queries silently "
        "miss documents, and sorts group values by type.",
        "Fix the writer first, count types with probe 1, convert in bounded batches, then enforce bsonType in a validator."),
    "reference-type-mismatch": (
        "The reference and the _id it points to use different BSON types, so $lookup and finds return nothing, "
        "without an error.",
        "Fix the writer, convert the reference to the target's type in batches, then check with probe 3."),
    "missing-and-null": (
        "Some documents omit the field and others store null. {field: null} matches both, while $exists, sparse "
        "indexes and most drivers tell them apart.",
        "Pick one meaning for absent, normally omitting the field, backfill and enforce it in the validator."),
    "unbounded-array": (
        "The array grows with use. Every read and rewrite carries all of it, and an index on it holds one entry "
        "per element.",
        "Move elements to their own collection or fixed-size buckets, and keep only a capped recent subset embedded "
        "($push with $slice). Measure the real maximum with probe 2."),
    "large-document": (
        "Large documents fill the cache and the network on every read. Writes fail at the 16 MiB limit.",
        "Split out the growing or cold part. Measure the real maximum with probe 2."),
    "dynamic-field-names": (
        "Data is used as field names, so no ordinary index can serve lookups by that key and documents grow with "
        "every new key.",
        "Store an array of {k, v} subdocuments with a compound index (the attribute pattern), or one document per key."),
    "parallel-array-index": (
        "Two fields of one compound index hold arrays in different documents. MongoDB rejects the first write that "
        "makes both arrays in one document.",
        "Split the index, or enforce in the validator that at most one of the fields is an array."),
    "ttl-on-non-date": (
        "A TTL index only expires dates. Documents where the field is another type stay forever, without an error.",
        "Convert the field to a date and plan the purge that follows: the first pass deletes the whole backlog."),
    "monotonic-shard-key": (
        "New documents always sort last, so one shard takes every insert however many shards exist.",
        "Compare a hashed key or a compound key led by a well-spread field used in most queries, then rehearse "
        "reshardCollection. Hashing loses targeted range queries."),
    "no-validator": (
        "Nothing stops a writer from adding a new type or shape, and the drift stays hidden until a query misses data.",
        "Add $jsonSchema for keys, references, money and dates. Start with validationAction warn, review the log, "
        "then switch to error."),
    "validator-not-enforced": (
        "The validator does not reject every bad write.",
        "Once logged violations are repaired, set validationAction to error and validationLevel to strict."),
}
# Advice that differs from the relational text above.
MONGODB_RULES = {
    "duplicate-index": (RULES["duplicate-index"][0],
                        "Hide the redundant copy with hideIndex, watch the workload, then drop it."),
    "redundant-index": (RULES["redundant-index"][0],
                        "Hide it with hideIndex, compare plans and latency, then drop it. Keep it if the longer index is "
                        "multikey and this one is not, or if a query names it in hint()."),
    "unused-index": ("No recorded use since the counters began. They cover only the members this snapshot read, so "
                     "reads on other replica set members do not show.",
                     "Repeat $indexStats on every member that serves reads, check seasonal jobs, then hide the index "
                     "before dropping it."),
    "invisible-index": ("Hidden: maintained on writes but ignored by the planner.",
                        "Finish the drop test: drop it, or bring it back with unhideIndex."),
    "float-money": (RULES["float-money"][0],
                    "Store decimal (Decimal128) or integer minor units with a currency. Convert in batches and fix every "
                    "writer: many drivers send double by default."),
    "temporal-as-text": (RULES["temporal-as-text"][0],
                         "Count values that $toDate cannot convert, then write a date field beside the text, backfill, "
                         "switch readers and unset the old field."),
    "inconsistent-key-type": ("The same key name has different BSON types across collections, so $lookup between them "
                              "returns nothing.",
                              "Pick the referenced _id's type and migrate the others in stages."),
}
RULE_ORDER = {rule: n for n, rule in enumerate(RULES)}

INT_BITS = {"tinyint": 8, "smallint": 16, "int2": 16, "smallserial": 16, "mediumint": 24, "integer": 32,
            "int": 32, "int4": 32, "serial": 32, "bigint": 64, "int8": 64, "bigserial": 64}
FAMILIES = [
    ("float", {"real", "float4", "double precision", "float8", "float", "double"}),
    ("decimal", {"numeric", "decimal", "money"}),
    ("string", {"text", "character varying", "varchar", "character", "char", "bpchar", "citext",
                "tinytext", "mediumtext", "longtext", "name"}),
    ("uuid", {"uuid"}),
    ("binary", {"bytea", "binary", "varbinary", "blob", "tinyblob", "mediumblob", "longblob"}),
    ("json", {"json", "jsonb"}),
    ("boolean", {"boolean", "bool", "bit"}),
    ("temporal", {"date", "time", "time without time zone", "time with time zone", "timestamp",
                  "timestamp with time zone", "timestamp without time zone", "timestamptz",
                  "datetime", "year", "interval"}),
]
MONEY = {"price", "amount", "total", "subtotal", "cost", "balance", "fee", "fees", "tax", "discount", "mrp",
         "payment", "refund", "salary", "revenue", "charge", "charges", "credit", "debit", "payout",
         "commission", "gst", "wallet", "cashback", "margin"}
BOILERPLATE = {"id", "created_at", "updated_at", "deleted_at", "created_on", "updated_on", "created_by",
               "updated_by", "deleted_by", "version", "lock_version"}
GENERIC = {"name", "title", "status", "state", "type", "kind", "description", "notes", "note", "code",
           "is_active", "active", "enabled", "position", "sort_order", "metadata", "data", "comment",
           "label", "slug", "quantity", "currency"}


def truthy(value):
    return value not in (None, False, 0, "0", "NO", "no", "false")


def qual(schema, name):
    return f"{schema}.{name}" if schema else name


def tokens(name):
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name)
    return [t for t in re.split(r"[^a-zA-Z0-9]+", spaced.lower()) if t]


def ref_prefix(name):
    parts = tokens(name)
    return "_".join(parts[:-1]) if len(parts) >= 2 and parts[-1] == "id" else None


def type_info(column):
    raw = str(column.get("base_type") or column.get("type") or "").lower().strip()
    length = re.search(r"\((\d+)", raw)
    name = re.sub(r"\(.*?\)", "", raw).replace("[]", "")
    name = re.sub(r"\s+", " ", name.replace(" unsigned", "").replace(" zerofill", "")).strip()
    family = "other"
    if raw.endswith("[]"):
        family = "array"
    elif column.get("type_kind") == "enum" or name in ("enum", "set"):
        family = "enum"
    elif name in INT_BITS:
        family = "integer"
    else:
        family = next((fam for fam, names in FAMILIES if name in names), "other")
    return {"name": name, "family": family, "length": int(length.group(1)) if length else None,
            "unsigned": "unsigned" in raw, "bits": INT_BITS.get(name)}


def signature(info):
    if info["family"] == "integer":
        return ("integer", info["bits"], info["unsigned"])
    return (info["family"],)


def parse_time(value):
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ") if value else None


def human_bytes(size):
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if size < 1024 or unit == "TiB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024


class Schema:
    def __init__(self, data):
        if not isinstance(data, dict) or data.get("format") != FORMAT:
            raise ValueError(f"expected a {FORMAT} document")
        if data.get("engine") not in ("postgresql", "mysql", "mongodb"):
            raise ValueError("engine must be postgresql, mysql or mongodb")
        for key in ("tables", "columns", "constraints", "indexes", "sequences"):
            data[key] = data.get(key) or []
            if not isinstance(data[key], list) or not all(isinstance(x, dict) for x in data[key]):
                raise ValueError(f"{key} must be a list of objects")
        self.engine = data["engine"]
        self.version = data.get("version")
        self.captured_at = parse_time(data.get("captured_at"))
        self.stats_since = parse_time(data.get("stats_since"))
        self.in_recovery = truthy(data.get("in_recovery"))
        self.sequences = data["sequences"]
        self.skipped = data.get("skipped") or []
        self.tables = {}
        for table in data["tables"]:
            name = qual(table.get("schema"), table["name"])
            if name in self.tables:
                raise ValueError(f"duplicate table {name}")
            self.tables[name] = dict(table, qname=name, columns=[], constraints=[], indexes=[])
        for kind in ("columns", "constraints", "indexes"):
            for item in data[kind]:
                table = self.tables.get(qual(item.get("schema"), item["table"]))
                if table is None:
                    raise ValueError(f"{kind} entry for unknown table {item.get('table')!r}")
                table[kind].append(item)
        for table in self.tables.values():
            table["columns"].sort(key=lambda c: c.get("position") or 0)
            table["col"] = {c["name"]: c for c in table["columns"]}
            for column in table["columns"]:
                column["info"] = type_info(column)
            for con in table["constraints"]:
                con["columns"] = con.get("columns") or []
                con["ref_columns"] = con.get("ref_columns") or []
            pk = next((c for c in table["constraints"] if c["kind"] == "p"), None)
            table["pk_cols"] = list(pk["columns"]) if pk else []
            for index in table["indexes"]:
                index["columns"] = index.get("columns") or []
                index["include"] = index.get("include") or []
                index["keys"] = [c["name"] for c in index["columns"]]
        self.declared = [
            {"child": t["qname"], "columns": c["columns"], "parent": qual(c.get("ref_schema"), c["ref_table"]),
             "ref_columns": c["ref_columns"], "declared": True, "constraint": c}
            for t in self.tables.values() for c in t["constraints"] if c["kind"] == "f"]
        self.inferred = self._infer()
        self.edges = self.declared + self.inferred
        window = None
        if self.captured_at and self.stats_since:
            window = (self.captured_at - self.stats_since).days
        self.window_days = window

    def leaf(self, name):
        return name.rsplit(".", 1)[-1] if self.engine == "mongodb" else name

    def table_key(self, name):
        return "_".join(tokens(name)) if self.engine == "mongodb" else name.lower()

    def _infer(self):
        by_name = defaultdict(list)
        for table in self.tables.values():
            by_name[self.table_key(table["name"])].append(table)
        covered = {(e["child"], col) for e in self.declared for col in e["columns"]}
        edges = []
        for table in self.tables.values():
            for column in table["columns"]:
                prefix = ref_prefix(self.leaf(column["name"]))
                if not prefix or (table["qname"], column["name"]) in covered:
                    continue
                names = [prefix, prefix + "s", prefix + "es"]
                if prefix.endswith("y"):
                    names.append(prefix[:-1] + "ies")
                matches = [p for n in names for p in by_name.get(n, [])]
                same = [p for p in matches if p.get("schema") == table.get("schema")]
                pick = same or matches
                if len(pick) != 1 or pick[0] is table or len(pick[0]["pk_cols"]) != 1:
                    continue
                edges.append({"child": table["qname"], "columns": [column["name"]], "parent": pick[0]["qname"],
                              "ref_columns": pick[0]["pk_cols"], "declared": False, "constraint": None})
        return edges

    def column(self, table, name):
        return self.tables[table]["col"].get(name)

    def resolve(self, names):
        chosen = set()
        for name in names:
            if name in self.tables:
                chosen.add(name)
                continue
            matches = [q for q, t in self.tables.items() if t["name"] == name]
            if len(matches) != 1:
                raise ValueError(f"unknown or ambiguous table {name!r}")
            chosen.add(matches[0])
        return chosen


def finding(severity, rule, obj, detail, tables, **evidence):
    return {"severity": severity, "rule": rule, "object": obj, "detail": detail,
            "tables": sorted(tables), "evidence": evidence}


def key_checks(s):
    if len(s.tables) > 1 and not s.declared:
        yield finding("medium", "no-foreign-keys", "database",
                      f"{len(s.inferred)} relationships inferred from column names", [])
    for t in s.tables.values():
        for con in t["constraints"]:
            if con["kind"] == "c" and con.get("enforced") is not None and not truthy(con.get("enforced")):
                yield finding("medium", "constraint-not-enforced", f"{t['qname']}.{con['name']}",
                              "CHECK is NOT ENFORCED", [t["qname"]])
        if not t["pk_cols"]:
            unique = [c for c in t["constraints"] if c["kind"] == "u"
                      and c["columns"] and all(not truthy(t["col"][n].get("nullable")) for n in c["columns"]
                                               if n in t["col"])]
            if unique:
                yield finding("medium", "no-primary-key", t["qname"],
                              f"no primary key, but {unique[0]['name']} ({', '.join(unique[0]['columns'])}) "
                              "is unique and NOT NULL", [t["qname"]])
            else:
                yield finding("high", "no-primary-key", t["qname"], "no primary key", [t["qname"]])
        engine = t.get("storage_engine")
        if s.engine == "mysql" and engine and engine.lower() != "innodb":
            yield finding("high", "non-transactional-engine", t["qname"], f"storage engine {engine}",
                          [t["qname"]])
    for e in s.declared:
        child, con = s.tables[e["child"]], e["constraint"]
        cols = e["columns"]
        target = f"{e['parent']}({', '.join(e['ref_columns'])})"
        obj = f"{e['child']}({', '.join(cols)})"
        supported = any(truthy(ix.get("valid", True)) and not truthy(ix.get("partial"))
                        and len(ix["keys"]) >= len(cols) and set(ix["keys"][:len(cols)]) == set(cols)
                        for ix in child["indexes"])
        if not supported:
            action = (con.get("on_delete") or "no action").lower()
            rows = child.get("rows") or 0
            severity = "high" if rows >= 1_000_000 or action in ("cascade", "set null", "set default") else "medium"
            note = f"; ON DELETE {action.upper()}" if action not in ("no action", "restrict") else ""
            yield finding(severity, "fk-missing-index", obj,
                          f"references {target}; no index starts with these columns (~{rows:,} rows){note}",
                          [e["child"]])
        if e["parent"] in s.tables:
            for ccol, pcol in zip(cols, e["ref_columns"]):
                c, p = s.column(e["child"], ccol), s.column(e["parent"], pcol)
                if c and p and signature(c["info"]) != signature(p["info"]):
                    narrower = (c["info"]["bits"] and p["info"]["bits"] and c["info"]["bits"] < p["info"]["bits"])
                    yield finding("high" if narrower else "medium", "fk-type-mismatch", obj,
                                  f"{ccol} {c['type']} references {e['parent']}.{pcol} {p['type']}",
                                  [e["child"], e["parent"]])
        if con.get("enforced") is not None and not truthy(con.get("enforced")):
            yield finding("medium", "constraint-not-enforced", f"{e['child']}.{con['name']}",
                          f"FOREIGN KEY ({', '.join(cols)}) -> {target} is NOT ENFORCED", [e["child"]])
        elif con.get("validated") is not None and not truthy(con.get("validated")):
            yield finding("medium", "fk-not-validated", f"{e['child']}.{con['name']}",
                          f"({', '.join(cols)}) -> {target} is NOT VALID", [e["child"]])
    for e in s.inferred:
        c = s.column(e["child"], e["columns"][0])
        p = s.column(e["parent"], e["ref_columns"][0])
        note = ""
        if c and p and signature(c["info"]) != signature(p["info"]):
            note = f"; types differ: {c['type']} vs {p['type']}"
        yield finding("medium", "missing-foreign-key", f"{e['child']}({e['columns'][0]})",
                      f"likely references {e['parent']}({e['ref_columns'][0]}){note}", [e["child"], e["parent"]])
    for seq in s.sequences:
        pct = seq.get("used_pct")
        if pct is None or float(pct) < 50:
            continue
        pct = float(pct)
        table = qual(seq.get("schema"), seq["table"])
        severity = "critical" if pct >= 85 else "high" if pct >= 70 else "medium"
        refs = sorted(f"{e['child']}({e['columns'][0]})" for e in s.edges
                      if e["parent"] == table and e["ref_columns"] == [seq["column"]])
        detail = f"{seq.get('column_type', 'key')} key {pct:g}% used"
        if refs:
            detail += "; referenced by " + ", ".join(refs)
        yield finding(severity, "sequence-exhaustion", f"{table}.{seq['column']}", detail,
                      [table] + [r.split("(")[0] for r in refs])


def shard_support(table, index):
    shard = [k["name"] for k in table.get("shard_key") or []]
    return bool(shard) and index["keys"][:len(shard)] == shard


def index_checks(s):
    for t in s.tables.values():
        backed = {c["name"] for c in t["constraints"] if c["kind"] in ("p", "u", "x")}
        indexes = t["indexes"]
        for ix in indexes:
            obj = f"{t['qname']}.{ix['name']}"
            if not truthy(ix.get("valid", True)):
                yield finding("high", "invalid-index", obj, ix.get("definition") or "invalid", [t["qname"]])
            if ix.get("visible") is not None and not truthy(ix.get("visible")):
                yield finding("low", "invisible-index", obj, f"({', '.join(ix['keys'])})", [t["qname"]])

        def shape(ix):
            return (ix.get("method"), tuple((c["name"], truthy(c.get("desc"))) for c in ix["columns"]),
                    tuple(ix["include"]), ix.get("predicate"), ix.get("collation"), ix.get("ttl_seconds"))

        groups = defaultdict(list)
        for ix in indexes:
            if truthy(ix.get("valid", True)):
                groups[shape(ix)].append(ix)
        reported = set()
        for same in groups.values():
            if len(same) < 2:
                continue
            same.sort(key=lambda ix: (ix["name"] not in backed, ix.get("visible") in (False, 0), not truthy(ix.get("primary")),
                                      not truthy(ix.get("unique")), -(ix.get("scans") or 0),
                                      len(ix["name"]), ix["name"]))
            for extra in same[1:]:
                reported.add(extra["name"])
                yield finding("medium", "duplicate-index", f"{t['qname']}.{extra['name']}",
                              f"same definition as {same[0]['name']} ({', '.join(extra['keys'])})", [t["qname"]])
        for a in indexes:
            if (a["name"] in reported or (a.get("method") or "").lower() != "btree" or truthy(a.get("unique"))
                    or truthy(a.get("primary")) or truthy(a.get("partial")) or not truthy(a.get("valid", True))
                    or a.get("ttl_seconds") is not None):
                continue
            for b in sorted(indexes, key=lambda ix: ix["name"]):
                if (b is a or (b.get("method") or "").lower() != "btree" or truthy(b.get("partial"))
                        or not truthy(b.get("valid", True)) or len(b["keys"]) <= len(a["keys"])
                        or b["keys"][:len(a["keys"])] != a["keys"] or b.get("visible") in (False, 0)
                        or b.get("collation") != a.get("collation")):
                    continue
                directions = [truthy(c.get("desc")) for c in a["columns"]]
                prefix = [truthy(c.get("desc")) for c in b["columns"][:len(a["keys"])]]
                if len(directions) > 1 and directions != prefix and directions != [not d for d in prefix]:
                    continue
                if not set(a["include"]) <= set(b["keys"]) | set(b["include"]):
                    continue
                yield finding("low", "redundant-index", f"{t['qname']}.{a['name']}",
                              f"({', '.join(a['keys'])}) is a prefix of {b['name']} ({', '.join(b['keys'])})",
                              [t["qname"]])
                break
        for ix in indexes:
            if (ix.get("scans") != 0 or truthy(ix.get("unique")) or truthy(ix.get("primary"))
                    or not truthy(ix.get("valid", True)) or ix["name"] in reported
                    or ix.get("ttl_seconds") is not None or ix.get("visible") in (False, 0) or shard_support(t, ix)):
                continue
            fks = [e["constraint"]["name"] for e in s.declared if e["child"] == t["qname"]
                   and ix["keys"][:len(e["columns"])] and set(ix["keys"][:len(e["columns"])]) == set(e["columns"])]
            size = f", {human_bytes(ix['bytes'])}" if ix.get("bytes") is not None else ""
            fk_note = f"; supports foreign key {fks[0]}, needed for parent deletes" if fks else ""
            since = parse_time(ix.get("stats_since"))
            window = (s.captured_at - since).days if s.captured_at and since else s.window_days
            conclusive = window is not None and window >= 30 and not s.in_recovery
            where = " on a replica" if s.in_recovery else ""
            days = "an unknown window" if window is None else f"{window} days"
            yield finding("low" if conclusive else "info", "unused-index", f"{t['qname']}.{ix['name']}",
                          f"0 scans in {days}{where}{size}{fk_note}"
                          + ("" if conclusive else "; inconclusive below 30 days of primary counters"),
                          [t["qname"]])


def relationship_checks(s):
    seen = set()
    for e in s.edges:
        if e["parent"] not in s.tables:
            continue
        child, parent = s.tables[e["child"]], s.tables[e["parent"]]
        prefix = ref_prefix(e["columns"][0]) if len(e["columns"]) == 1 else None
        skip_child = set(e["columns"]) | set(child["pk_cols"])
        for c in child["columns"]:
            name = c["name"]
            if name in skip_child or name.lower() in BOILERPLATE or ref_prefix(name) or (e["child"], name) in seen:
                continue
            for p in parent["columns"]:
                pname = p["name"]
                if pname in parent["pk_cols"] or pname.lower() in BOILERPLATE or ref_prefix(pname):
                    continue
                prefixed = prefix and name.lower() == f"{prefix}_{pname.lower()}"
                same = name.lower() == pname.lower() and pname.lower() not in GENERIC
                if prefixed or same:
                    seen.add((e["child"], name))
                    via = ", ".join(e["columns"]) + ("" if e["declared"] else " (inferred)")
                    yield finding("medium", "copied-parent-column", f"{e['child']}.{name}",
                                  f"copies {e['parent']}.{pname} via {via}", [e["child"], e["parent"]])
                    break
    by_name = defaultdict(dict)
    for t in s.tables.values():
        for c in t["columns"]:
            if ref_prefix(c["name"]):
                by_name[c["name"].lower()][t["qname"]] = c
    for name, columns in sorted(by_name.items()):
        if len({signature(c["info"]) for c in columns.values()}) > 1:
            detail = "; ".join(f"{t} {c['type']}" for t, c in sorted(columns.items()))
            yield finding("medium", "inconsistent-key-type", name, detail, list(columns))


def column_checks(s):
    for t in s.tables.values():
        per_rule = defaultdict(list)
        severity = {}
        keys = set(t["pk_cols"])
        for con in t["constraints"]:
            if con["kind"] in ("p", "u", "f"):
                keys.update(con["columns"])
        checks = [c.get("definition") or "" for c in t["constraints"] if c["kind"] == "c"]
        rows = t.get("rows") or 0
        stems = defaultdict(dict)
        for c in t["columns"]:
            info, name, parts = c["info"], c["name"], tokens(c["name"])
            match = re.match(r"^(.*?[a-z])_?(\d+)$", name.lower())
            if match:
                stems[match.group(1)][match.group(2)] = name
            if info["family"] == "float" and MONEY & set(parts):
                per_rule["float-money"].append(f"{name} {c['type']}")
            temporal = parts and (parts[-1] in ("at", "date", "time", "timestamp", "datetime", "dob", "birthday")
                                  or "date" in parts
                                  or (parts[-1] == "on" and len(parts) >= 2 and parts[-2].endswith("ed")))
            if info["family"] == "string" and temporal:
                per_rule["temporal-as-text"].append(f"{name} {c['type']}")
            instant = parts and (parts[-1] == "at" or {"created", "updated", "modified", "deleted"} & set(parts))
            if s.engine == "postgresql" and info["name"] == "timestamp without time zone" and instant:
                per_rule["timestamp-without-zone"].append(name)
            if s.engine == "mysql" and info["name"] == "timestamp":
                per_rule["mysql-timestamp-2038"].append(name)
            uuid = info["family"] == "string" and (
                {"uuid", "guid"} & set(parts)
                or (info["length"] in (32, 36) and parts[-1:] == ["id"]
                    and info["name"] in ("char", "character", "bpchar", "varchar", "character varying")))
            if uuid:
                per_rule["uuid-as-text"].append(f"{name} {c['type']}")
                if name in keys:
                    severity["uuid-as-text"] = "medium"
            if s.engine == "mysql" and str(c.get("charset") or "").lower() in ("utf8", "utf8mb3"):
                per_rule["legacy-utf8"].append(name)
            null_frac, distinct = c.get("null_frac"), c.get("n_distinct")
            if null_frac is None or rows < 1000:
                continue
            if float(null_frac) >= 0.9999:
                per_rule["always-null-column"].append(name)
            elif float(null_frac) == 0 and truthy(c.get("nullable")) and name not in t["pk_cols"]:
                per_rule["never-null-column"].append(name)
            if (info["family"] == "string" and distinct is not None and 0 < float(distinct) <= 20
                    and rows >= 10_000 and name not in keys
                    and not any(re.search(rf"\b{re.escape(name)}\b", d) for d in checks)):
                per_rule["low-cardinality-text"].append(f"{name} (~{float(distinct):g} values)")
        groups = [f"{', '.join(cols[n] for n in sorted(cols, key=int))}" for stem, cols in sorted(stems.items())
                  if len(cols) >= 3]
        if groups:
            per_rule["repeating-group"] = groups
        collation = str(t.get("collation") or "").lower()
        if s.engine == "mysql" and collation.startswith(("utf8_", "utf8mb3_")) and not per_rule["legacy-utf8"]:
            per_rule["legacy-utf8"].append(f"table default {collation}")
        defaults = {"float-money": "high", "temporal-as-text": "medium", "mysql-timestamp-2038": "medium",
                    "legacy-utf8": "medium", "repeating-group": "medium"}
        for rule, items in per_rule.items():
            if items:
                yield finding(severity.get(rule, defaults.get(rule, "low")), rule, t["qname"],
                              ", ".join(items), [t["qname"]])
        if len(t["columns"]) > 50:
            yield finding("low", "wide-table", t["qname"], f"{len(t['columns'])} columns", [t["qname"]])
        if t.get("analyzed") is False and (t.get("bytes") or 0) >= 8 * 1024 * 1024:
            yield finding("low", "no-statistics", t["qname"], f"{human_bytes(t['bytes'])} never analyzed",
                          [t["qname"]])


BSON_FAMILY = {"int": "number", "long": "number", "double": "number", "decimal": "number"}


def shares(counts):
    total = sum(counts.values()) or 1
    return ", ".join(f"{name} {n / total:.0%}" if n / total >= 0.01 else f"{name} <1%"
                     for name, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])))


def bson_families(counts):
    return {BSON_FAMILY.get(t, t) for t in counts or {} if t not in ("null", "undefined")}


def value_types(column):
    """Types a predicate on this field compares with: array elements count, the array itself does not."""
    counts = Counter({t: n for t, n in (column.get("types") or {}).items() if t != "array"})
    counts.update(column.get("elements") or {})
    return counts


def array_path(table, key):
    """Longest prefix of an index key that holds an array in the sample."""
    parts = key.split(".")
    for end in range(len(parts), 0, -1):
        column = table["col"].get(".".join(parts[:end]))
        if column and (column.get("types") or {}).get("array"):
            return ".".join(parts[:end])
    return None


def mongodb_checks(s):
    referenced = {(e["child"], e["columns"][0]): e for e in s.inferred}
    for e in s.inferred:
        child, parent = s.column(e["child"], e["columns"][0]), s.column(e["parent"], e["ref_columns"][0])
        if not child or not parent:
            continue
        have, want = value_types(child), value_types(parent)
        if bson_families(have) and bson_families(want) and not bson_families(have) <= bson_families(want):
            yield finding("high", "reference-type-mismatch", f"{e['child']}({e['columns'][0]})",
                          f"{shares(have)}; {e['parent']}._id is {shares(want)}", [e["child"], e["parent"]])
    keys_by_name = defaultdict(dict)
    for t in s.tables.values():
        q = t["qname"]
        indexed = defaultdict(list)
        for ix in t["indexes"]:
            for key in ix["keys"]:
                indexed[key].append(ix["name"])
        drift = False
        money, dates = [], []
        for c in t["columns"]:
            name, types, values = c["name"], c.get("types") or {}, value_types(c)
            leaf = tokens(s.leaf(name))
            through = sorted({n for key, names in indexed.items() for n in names
                              if key == name or key.startswith(name + ".")})
            mixed = [counts for counts in (types, c.get("elements") or {}) if len(bson_families(counts)) > 1]
            if mixed:
                drift = True
                where = f"; indexed by {', '.join(indexed[name])}" if indexed.get(name) else ""
                hot = indexed.get(name) or (q, name) in referenced
                yield finding("high" if hot else "medium", "mixed-bson-types", f"{q}.{name}",
                              "; elements: ".join(shares(m) for m in mixed) + where, [q])
            if types.get("null") and c.get("missing"):
                parents = c["present"] + c["missing"]
                yield finding("medium" if indexed.get(name) else "low", "missing-and-null", f"{q}.{name}",
                              f"missing in {c['missing'] / parents:.0%}, null in {types['null'] / parents:.0%}", [q])
            longest = c.get("max_elements") or 0
            if longest >= 500:
                note = f"; every element is an entry in {', '.join(through)}" if through else ""
                yield finding("high" if through or longest >= 10_000 else "medium", "unbounded-array", f"{q}.{name}",
                              f"up to {longest:,} elements in the sample{note}", [q])
            if MONEY & set(leaf) and values.get("double"):
                money.append(f"{name} ({shares(values)})")
            if leaf and (leaf[-1] in ("at", "date", "time", "timestamp", "datetime", "dob") or "date" in leaf) \
                    and values.get("string"):
                dates.append(f"{name} ({shares(values)})")
            if ref_prefix(s.leaf(name)) and bson_families(values) and (q, name) not in referenced:
                keys_by_name["_".join(leaf)][f"{q}.{name}"] = (q, values)
        for path in t.get("dynamic_keys") or []:
            if path["distinct"] >= 10:
                yield finding("medium", "dynamic-field-names", f"{q}.{path['path']}",
                              f"{path['distinct']:,} distinct field names in the sample", [q])
        if money:
            yield finding("high", "float-money", q, ", ".join(money), [q])
        if dates:
            yield finding("medium", "temporal-as-text", q, ", ".join(dates), [q])
        largest = t.get("max_doc_bytes") or 0
        if largest >= 1024 * 1024:
            severity = "critical" if largest >= 12 * 1024 ** 2 else "high" if largest >= 4 * 1024 ** 2 else "medium"
            yield finding(severity, "large-document", q,
                          f"{human_bytes(largest)} in the sample, average {human_bytes(t.get('avg_doc_bytes') or 0)}", [q])
        for ix in t["indexes"]:
            arrays = {a for a in (array_path(t, k) for k in ix["keys"]) if a}
            clash = sorted(a for a in arrays if not any(b != a and (b + ".").startswith(a + ".") for b in arrays))
            if len(clash) > 1 and ix.get("method") != "text":
                yield finding("high", "parallel-array-index", f"{q}.{ix['name']}",
                              f"{' and '.join(clash)} both hold arrays in the sample", [q])
            field = t["col"].get(ix["keys"][0]) if ix["keys"] else None
            if ix.get("ttl_seconds") is not None and field:
                values = value_types(field)
                others = bson_families(values) - {"date"}
                if others:
                    yield finding("medium" if values.get("date") else "high", "ttl-on-non-date", f"{q}.{ix['name']}",
                                  f"{ix['keys'][0]} is {shares(values)}", [q])
        shard = t.get("shard_key") or []
        if shard and not truthy(shard[0].get("hashed")):
            first = shard[0]["name"]
            types = bson_families(value_types(t["col"].get(first) or {}))
            if types and types <= {"objectId", "date", "timestamp"} and (first == "_id" or "objectId" not in types):
                yield finding("high", "monotonic-shard-key", q,
                              f"ranged on ({', '.join(k['name'] for k in shard)}); {first} grows with time", [q])
        validator = t.get("validator")
        if t.get("kind") == "timeseries":
            continue
        if not validator or not truthy(validator.get("json_schema")):
            yield finding("medium" if drift else "low", "no-validator", q,
                          "no $jsonSchema validator" + ("; field types already differ" if drift else ""), [q])
        elif validator.get("action") == "warn" or validator.get("level") != "strict":
            yield finding("low", "validator-not-enforced", q,
                          f"validationAction {validator.get('action')}, validationLevel {validator.get('level')}", [q])
    for name, uses in sorted(keys_by_name.items()):
        if len({frozenset(bson_families(v)) for _, v in uses.values()}) > 1:
            yield finding("medium", "inconsistent-key-type", name,
                          "; ".join(f"{path} {shares(v)}" for path, (_, v) in sorted(uses.items())),
                          {q for q, _ in uses.values()})


def audit(s):
    checks = (mongodb_checks, index_checks) if s.engine == "mongodb" else (
        key_checks, index_checks, relationship_checks, column_checks)
    found = [f for check in checks for f in check(s)]
    found.sort(key=lambda f: (RANK[f["severity"]], RULE_ORDER[f["rule"]], f["object"]))
    return found


def rule_text(s, rule):
    return (MONGODB_RULES.get(rule) if s.engine == "mongodb" else None) or RULES[rule]


def mongodb_coverage(s):
    sampled = {q: t.get("sampled") for q, t in s.tables.items()}
    read = sum(n or 0 for n in sampled.values())
    empty = sorted(q for q, n in sampled.items() if not n)
    lines = [f"Field checks: {read:,} sampled documents. Rare types, long arrays and large documents outside the "
             "sample are not visible. Confirm with the profile probes.",
             f"References: {len(s.inferred)} inferred from field names."]
    if empty:
        lines.append(f"No documents sampled: {', '.join(empty)}. Field checks were skipped there.")
    if not any(ix.get("scans") is not None for t in s.tables.values() for ix in t["indexes"]):
        lines.append("Index usage: no counters in the snapshot, so the unused-index check was skipped.")
    skipped = Counter((x.get("probe"), x.get("reason")) for x in s.skipped)
    lines += [f"Not collected: {probe} on {n} collections ({reason})." for (probe, reason), n in sorted(
        skipped.items(), key=str)]
    return lines


def coverage(s):
    if s.engine == "mongodb":
        return mongodb_coverage(s)
    columns = [c for t in s.tables.values() for c in t["columns"]]
    with_stats = sum(c.get("null_frac") is not None for c in columns)
    lines = [f"Relationships: {len(s.declared)} declared foreign keys, {len(s.inferred)} inferred from column names."]
    if with_stats:
        lines.append(f"Column statistics: {with_stats} of {len(columns)} columns.")
    else:
        lines.append("Column statistics: none in the snapshot, so always-null, never-null and low-cardinality "
                     "checks were skipped. Use the profile probes.")
    scans = [ix.get("scans") for t in s.tables.values() for ix in t["indexes"]]
    if not any(v is not None for v in scans):
        lines.append("Index usage: no counters in the snapshot, so the unused-index check was skipped.")
    else:
        where = " from a replica" if s.in_recovery else ""
        days = "unknown" if s.window_days is None else f"{s.window_days} days"
        lines.append(f"Index usage window: {days}{where}.")
    return lines


def render(s, findings, limit):
    counts = Counter(f["severity"] for f in findings)
    columns = sum(len(t["columns"]) for t in s.tables.values())
    captured = s.captured_at.isoformat() + "Z" if s.captured_at else "unknown"
    out = [f"dba schema audit: {s.engine} {s.version or ''}".rstrip()
           + (f", {len(s.tables)} collections, {columns} field paths" if s.engine == "mongodb"
              else f", {len(s.tables)} tables, {columns} columns") + f", captured {captured}",
           "Findings: " + (", ".join(f"{counts[v]} {v}" for v in SEVERITIES if counts[v]) or "none"),
           "Each finding is a candidate. Confirm intent and evidence before changing anything."]
    out.extend(coverage(s))
    for severity in SEVERITIES:
        items = [f for f in findings if f["severity"] == severity]
        if not items:
            continue
        out += ["", severity.upper()]
        for rule in sorted({f["rule"] for f in items}, key=RULE_ORDER.get):
            group = [f for f in items if f["rule"] == rule]
            why, fix = rule_text(s, rule)
            out.append(f"  {rule} ({len(group)}): {why}")
            out.append(f"    fix: {fix}")
            out += [f"    - {f['object']}: {f['detail']}" for f in group[:limit]]
            if len(group) > limit:
                out.append(f"    - ... {len(group) - limit} more (use --format json)")
    return "\n".join(out)


def digest(s, chosen):
    out = []
    for name in sorted(chosen):
        t = s.tables[name]
        meta = []
        if t.get("kind") == "partitioned":
            meta.append(f"partitioned into {t.get('partitions')}")
        if t.get("rows") is not None:
            meta.append(f"~{t['rows']:,} rows")
        if t.get("bytes") is not None:
            meta.append(human_bytes(t["bytes"]))
        if s.engine == "mysql" and t.get("storage_engine"):
            meta.append(t["storage_engine"])
        if s.engine == "mongodb":
            if t.get("max_doc_bytes"):
                meta.append(f"documents avg {human_bytes(t.get('avg_doc_bytes') or 0)}, "
                            f"sample max {human_bytes(t['max_doc_bytes'])}")
            meta.append(f"{t.get('sampled') or 0:,} sampled")
            if t.get("shard_key"):
                keys = ", ".join(k["name"] + (" hashed" if truthy(k.get("hashed")) else "") for k in t["shard_key"])
                meta.append(f"sharded on ({keys})")
            v = t.get("validator")
            meta.append(f"validator {v['action']}/{v['level']}" if v else "no validator")
        line = name + (f" ({', '.join(meta)})" if meta else "")
        out.append(line + (f"  -- {t['comment']}" if t.get("comment") else ""))
        refs = {e["columns"][0]: e for e in s.edges if e["child"] == name and len(e["columns"]) == 1}
        for c in t["columns"]:
            parts = [f"  {c['name']} {c['type']}"]
            if c["name"] in t["pk_cols"]:
                parts.append("PK")
            elif not truthy(c.get("nullable")):
                parts.append("always set" if s.engine == "mongodb" else "NOT NULL")
            if truthy(c.get("identity")):
                parts.append("identity")
            edge = refs.get(c["name"])
            if edge:
                parts.append(f"-> {edge['parent']}({edge['ref_columns'][0]})"
                             + ("" if edge["declared"] else " inferred" if s.engine == "mongodb"
                                else " inferred, no FK"))
            stats = []
            if len(c.get("types") or {}) > 1:
                stats.append(shares(c["types"]))
            if c.get("missing"):
                stats.append(f"missing {c['missing'] / (c['missing'] + c['present']):.0%}")
            if c.get("max_elements") is not None:
                stats.append(f"up to {c['max_elements']:,} elements: {shares(c.get('elements') or {}) or 'empty'}")
            if c.get("null_frac"):
                stats.append(f"null {float(c['null_frac']):.0%}")
            distinct = c.get("n_distinct")
            if distinct is not None and 0 < float(distinct) <= 1000:
                stats.append(f"~{float(distinct):g} values")
            elif distinct is not None and float(distinct) == -1 and c["name"] not in t["pk_cols"]:
                stats.append("all distinct")
            if stats:
                parts.append(f"[{', '.join(stats)}]")
            if c.get("comment"):
                parts.append(f"-- {c['comment']}")
            out.append(" ".join(parts))
        for e in s.edges:
            if e["child"] == name and len(e["columns"]) > 1:
                out.append(f"  fk ({', '.join(e['columns'])}) -> {e['parent']}({', '.join(e['ref_columns'])})")
        for con in t["constraints"]:
            if con["kind"] == "u":
                out.append(f"  unique {con['name']} ({', '.join(con['columns'])})")
            elif con["kind"] in ("c", "x"):
                out.append(f"  {'check' if con['kind'] == 'c' else 'exclude'} {con['name']}: {con.get('definition')}")
        for ix in t["indexes"]:
            flags = [w for w, on in (("unique", ix.get("unique")), ("INVALID", not truthy(ix.get("valid", True))))
                     if truthy(on)]
            if ix.get("predicate"):
                flags.append(f"WHERE {ix['predicate']}")
            if ix.get("method") not in (None, "btree") and s.engine == "mongodb":
                flags.append(ix["method"])
            if ix.get("collation"):
                flags.append(f"collation {ix['collation']}")
            if ix.get("ttl_seconds") is not None:
                flags.append(f"TTL {ix['ttl_seconds']:g}s")
            if ix.get("visible") in (False, 0):
                flags.append("hidden")
            if ix.get("include"):
                flags.append(f"INCLUDE ({', '.join(ix['include'])})")
            if ix.get("scans") is not None:
                flags.append(f"{ix['scans']:,} scans")
            if ix.get("bytes") is not None:
                flags.append(human_bytes(ix["bytes"]))
            keys = ", ".join(c["name"] + (" DESC" if truthy(c.get("desc")) else "") for c in ix["columns"])
            out.append(f"  index {ix['name']} ({keys})" + (f" {'; '.join(flags)}" if flags else ""))
    return "\n".join(out)


def partition(s, max_tables):
    adjacent = defaultdict(set)
    for e in s.edges:
        if e["parent"] in s.tables and e["child"] != e["parent"]:
            adjacent[e["child"]].add(e["parent"])
            adjacent[e["parent"]].add(e["child"])
    degree = {name: len(adjacent[name]) for name in s.tables}
    seen, components, singles = set(), [], []
    for name in sorted(s.tables, key=lambda n: (-degree[n], n)):
        if name in seen:
            continue
        order, queue = [], [name]
        seen.add(name)
        while queue:
            current = queue.pop(0)
            order.append(current)
            for nxt in sorted(adjacent[current] - seen, key=lambda n: (-degree[n], n)):
                seen.add(nxt)
                queue.append(nxt)
        (components if len(order) > 1 else singles).append(order)
    chunks = [comp[i:i + max_tables] for comp in components for i in range(0, len(comp), max_tables)]
    flat = [name for single in singles for name in single]
    chunks += [flat[i:i + max_tables] for i in range(0, len(flat), max_tables)]
    result = []
    for number, tables in enumerate(chunks, 1):
        members = set(tables)
        boundary = sorted({n for t in tables for n in adjacent[t]} - members)
        result.append({"group": number, "tables": tables, "boundary": boundary})
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    f = sub.add_parser("findings", help="list design findings")
    f.add_argument("snapshot", type=Path)
    f.add_argument("--format", choices=("text", "json"), default="text")
    f.add_argument("--tables", help="comma-separated tables to report on")
    f.add_argument("--min-severity", choices=SEVERITIES, default="info")
    f.add_argument("--fail-on", choices=SEVERITIES, help="exit 1 if any finding is at least this severe")
    f.add_argument("--limit", type=int, default=25, help="objects shown per rule in text output")
    d = sub.add_parser("digest", help="print a compact schema description")
    d.add_argument("snapshot", type=Path)
    d.add_argument("--tables", help="comma-separated tables to describe")
    g = sub.add_parser("groups", help="split related tables into review groups")
    g.add_argument("snapshot", type=Path)
    g.add_argument("--max-tables", type=int, default=25)
    g.add_argument("--format", choices=("text", "json"), default="text")
    args = parser.parse_args()
    try:
        schema = Schema(json.loads(args.snapshot.read_text(encoding="utf-8")))
        chosen = schema.resolve(args.tables.split(",")) if getattr(args, "tables", None) else None
        if args.command == "findings":
            found = [x for x in audit(schema) if RANK[x["severity"]] <= RANK[args.min_severity]
                     and (chosen is None or set(x["tables"]) & chosen)]
            if args.format == "json":
                for x in found:
                    x["why"], x["fix"] = rule_text(schema, x["rule"])
                print(json.dumps({"engine": schema.engine, "version": schema.version,
                                  "summary": Counter(x["severity"] for x in found),
                                  "coverage": coverage(schema), "findings": found}, indent=1))
            else:
                print(render(schema, found, max(args.limit, 1)))
            if args.fail_on and any(RANK[x["severity"]] <= RANK[args.fail_on] for x in found):
                return 1
        elif args.command == "digest":
            print(digest(schema, chosen or set(schema.tables)))
        else:
            groups = partition(schema, max(args.max_tables, 1))
            if args.format == "json":
                print(json.dumps(groups, indent=1))
            else:
                print(f"{len(groups)} review groups of at most {args.max_tables} tables "
                      f"({len(schema.tables)} tables, {len(schema.edges)} relationships)")
                for group in groups:
                    print(f"group {group['group']} ({len(group['tables'])}): {', '.join(group['tables'])}")
                    if group["boundary"]:
                        print(f"  boundary: {', '.join(group['boundary'])}")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        print(f"INVALID: malformed snapshot or arguments: {error!r}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
