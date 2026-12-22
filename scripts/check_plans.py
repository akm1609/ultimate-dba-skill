#!/usr/bin/env python3
"""Check query plans against reviewed rules. No database access. Prints no query values.

Accepts MongoDB explain output for listed queries (explain_mongodb.js), or a recording of a test run from
record_mongodb.js or, for PostgreSQL and MySQL, record_sql.py."""

import argparse
import hashlib
import json
import sys
from decimal import Decimal
from pathlib import Path

RULES = {"index", "max_docs_per_result", "max_shards", "min_results", "allow"}
ALLOW = {"collection_scan", "sort", "lookup_scan", "unmeasured_stage"}
ID_STAGES = {"IDHACK", "CLUSTERED_IXSCAN", "EXPRESS_CLUSTERED_IXSCAN"}
UNMEASURED = {"$lookup", "$graphLookup", "$unionWith", "$facet"}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, f"duplicate field {key!r}")
        result[key] = value
    return result


def read(path):
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_pairs, parse_float=Decimal)


def count(value, label):
    if isinstance(value, dict) and len(value) == 1:  # canonical Extended JSON, such as {"$numberLong": "5"}
        key, text = next(iter(value.items()))
        if key in ("$numberInt", "$numberLong", "$numberDouble") and isinstance(text, str):
            value = Decimal(text) if text.replace(".", "", 1).isdigit() else None
    require(type(value) in (int, Decimal) and value >= 0, f"{label} must be a nonnegative number")
    return int(value)


class Evidence:
    def __init__(self):
        self.docs = self.results = 0
        self.indexes, self.shards, self.problems = set(), set(), {}
        self.sharded = self.access = False

    def add(self, kind, detail):
        self.problems.setdefault(kind, set()).add(detail)

    def plan(self, stage, foreign=False):
        """Walk a winning plan. Classic and slot-based engines share these stage names."""
        require(isinstance(stage, dict), "malformed winning plan")
        stage = stage.get("queryPlan", stage)
        name = stage.get("stage")
        require(isinstance(name, str), "winning plan has no stage name")
        if name == "COLLSCAN":
            self.access = True
            self.add("lookup_scan" if foreign else "collection_scan",
                     "$lookup scans the foreign collection" if foreign else "full collection scan (COLLSCAN)")
        elif name == "SORT":
            self.add("sort", "in-memory sort (SORT)")
        elif name == "EOF":
            self.access = True
        elif name in ID_STAGES or name.startswith("EXPRESS_") and "indexName" not in stage:
            self.access = True
            self.indexes.add("_id_")
        elif isinstance(stage.get("indexName"), str) and name != "EQ_LOOKUP" and not foreign:
            self.access = True
            self.indexes.add(stage["indexName"])
        if name == "EQ_LOOKUP" and stage.get("strategy") in ("HashJoin", "NestedLoopJoin"):
            self.add("lookup_scan", "$lookup scans the foreign collection")
        for shard in stage.get("shards") or []:
            self.sharded = True
            self.shards.add(shard["shardName"])
            self.plan(shard["winningPlan"])
        if "inputStage" in stage:
            self.plan(stage["inputStage"], foreign)
        for position, child in enumerate(stage.get("inputStages") or []):
            self.plan(child, foreign or (name == "EQ_LOOKUP" and position > 0))

    def cursor(self, node):
        planner, stats = node.get("queryPlanner"), node.get("executionStats")
        require(isinstance(planner, dict) and "winningPlan" in planner, "explain has no winning plan")
        require(isinstance(stats, dict) and isinstance(stats.get("executionStages"), dict),
                'explain has no executionStats; use explain("executionStats")')
        parts = stats["executionStages"].get("shards") or [stats]
        require(all(p.get("executionSuccess") is True for p in parts), "the explained query did not succeed")
        self.plan(planner["winningPlan"])
        self.docs += count(stats.get("totalDocsExamined"), "totalDocsExamined")
        return sum(self.returned(p) for p in parts)

    @staticmethod
    def returned(stats):
        stage = stats["executionStages"]
        while isinstance(stage, dict):
            for keys in (("nMatched",), ("nCounted",), ("nWouldModify", "nWouldDelete")):
                if keys[0] in stage or keys[-1] in stage:
                    return max(count(stage.get(key, 0), key) for key in keys)
            stage = stage.get("inputStage")
        return count(stats.get("nReturned"), "nReturned")

    def pipeline(self, stages):
        returned = None
        for stage in stages:
            name = next((k for k in stage if k.startswith("$")), None)
            if name == "$cursor":
                returned = self.cursor(stage["$cursor"])
                continue
            if name == "$sort":
                self.add("sort", "in-memory sort ($sort)")
            elif name in UNMEASURED:
                if name == "$lookup" and "totalDocsExamined" in stage:
                    self.docs += count(stage["totalDocsExamined"], "$lookup totalDocsExamined")
                    if count(stage.get("collectionScans", 0), "collectionScans"):
                        self.add("lookup_scan", "$lookup scans the foreign collection")
                else:
                    self.add("unmeasured_stage", f"explain reports no cost for {name}")
            if "nReturned" in stage:
                returned = count(stage["nReturned"], "nReturned")
        require(returned is not None, "aggregation explain has no execution statistics")
        return returned

    def explain(self, node):
        require(isinstance(node, dict), "explain output must be an object")
        if isinstance(node.get("shards"), dict) and node["shards"]:
            self.sharded = True
            for name, part in node["shards"].items():
                self.shards.add(name)
                self.results += self.pipeline(part["stages"]) if "stages" in part else self.cursor(part)
            # Work after the shards report back appears without any counters.
            for stage in (node.get("splitPipeline") or {}).get("mergerPart") or []:
                name = next(iter(stage), None)
                if name in UNMEASURED:
                    self.add("unmeasured_stage", f"explain reports no cost for {name} on the merging node")
                elif name == "$sort":
                    self.add("sort", "in-memory sort ($sort) on the merging node")
        elif "stages" in node:
            self.results += self.pipeline(node["stages"])
        else:
            self.results += self.cursor(node)
        require(self.access, "no known collection or index access in the winning plan")
        return self


def check(policy, report):
    for label, data, part in (("policy", policy, "queries"), ("report", report, "plans")):
        require(isinstance(data, dict) and set(data) == {"context", part}, f"{label} needs exactly context and {part}")
        require(isinstance(data["context"], str) and data["context"].strip(), f"{label} needs a context")
        require(isinstance(data[part], dict) and data[part], f"{label} has no {part}")
    require(policy["context"] == report["context"], "contexts differ")
    require(set(policy["queries"]) == set(report["plans"]),
            f"queries differ: {sorted(set(policy['queries']) ^ set(report['plans']))}")
    failures = []
    for name, rule in policy["queries"].items():
        require(isinstance(rule, dict) and set(rule) <= RULES, f"{name}: allowed settings are {sorted(RULES)}")
        require("max_docs_per_result" in rule, f"{name}: set max_docs_per_result")
        ratio = rule["max_docs_per_result"]
        require(type(ratio) in (int, Decimal) and ratio >= 0, f"{name}: invalid max_docs_per_result")
        for key in ("max_shards", "min_results"):
            require(type(rule.get(key, 1)) is int and rule.get(key, 1) >= 0, f"{name}: invalid {key}")
        allow = rule.get("allow", [])
        require(isinstance(allow, list) and set(allow) <= ALLOW, f"{name}: allow accepts {sorted(ALLOW)}")
        expected = rule.get("index", [])
        expected = [expected] if isinstance(expected, str) else expected
        require(isinstance(expected, list) and all(isinstance(x, str) and x for x in expected), f"{name}: invalid index")
        try:
            seen = Evidence().explain(report["plans"][name])
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            raise ValueError(f"{name}: unusable explain output: {error}") from error
        require("max_shards" not in rule or seen.sharded, f"{name}: max_shards needs a plan taken through mongos")
        for kind in sorted(set(seen.problems) - set(allow)):
            failures += [f"{name}: {detail}" for detail in sorted(seen.problems[kind])]
        if expected and (not seen.indexes or not seen.indexes <= set(expected)):
            failures.append(f"{name}: used index {', '.join(sorted(seen.indexes)) or 'none'}, "
                            f"expected {' or '.join(expected)}")
        if seen.results < rule.get("min_results", 1):
            failures.append(f"{name}: {seen.results} results, needs {rule.get('min_results', 1)}: "
                            "the fixture does not exercise this query")
        elif seen.docs > ratio * max(seen.results, 1):
            failures.append(f"{name}: examined {seen.docs} documents for {seen.results} results, "
                            f"limit {ratio} per result")
        if len(seen.shards) > rule.get("max_shards", 1):
            failures.append(f"{name}: sent to {len(seen.shards)} shards, limit {rule.get('max_shards', 1)}")
    return failures


LIMITS = {"mongodb": ("max_docs_per_result", "ignore_below_docs"), "sql": ("max_rows_per_result", "ignore_below_rows")}
KINDS = {"mongodb": {"collection_scan", "sort", "lookup_scan", "examined"}, "sql": {"full_scan", "sort", "examined", "unread_plan"}}
TOO_LONG = "(command too long for the profiler)"


def shape_id(shape):
    return hashlib.sha256(shape.encode()).hexdigest()[:10]


def family(report):
    engine = report["recorded"].get("engine", "mongodb")
    require(engine in ("mongodb", "postgresql", "mysql"), f"unknown engine {engine!r}")
    return "mongodb" if engine == "mongodb" else "sql"


def recorded_problems(entry, ratio, floor, kind="mongodb"):
    """Return {kind: text} for one recorded query shape."""
    problems = {}
    if kind == "sql":
        if entry["scan"]:
            problems["full_scan"] = f"no index fits, so it reads all of {', '.join(entry['scan'])}"
        if entry["sort"]:
            rows, kept = max(((count(a, "sorted"), count(b, "kept")) for a, b in entry["sort"]), key=lambda x: x[0] - x[1])
            problems["sort"] = f"sorts {rows} rows to return {kept}"
        if entry["unread"]:
            problems["unread_plan"] = f"plan could not be read: {', '.join(entry['unread'])}"
    elif entry["scan"]:
        problems["collection_scan"] = "full collection scan (COLLSCAN)"
    if kind == "mongodb" and entry["sort"]:
        problems["sort"] = "in-memory sort"
    if kind == "mongodb" and entry["lookup_scan"]:
        problems["lookup_scan"] = f"join without an index on {', '.join(entry['lookup_scan'])}"
    pairs = [(count(d, "examined"), count(r, "results")) for d, r in entry["examined"]]
    wasteful = [(d, r) for d, r in pairs if d >= floor and d > ratio * max(r, 1)]
    if wasteful:
        docs, results = max(wasteful, key=lambda x: x[0] / max(x[1], 1))
        problems["examined"] = f"examined {docs} {'rows' if kind == 'sql' else 'documents'} for {results} results, limit {ratio} per result"
    return problems


def accept_existing(policy, report):
    """Fill an empty allow list with today's failures, so that only new ones block."""
    require(isinstance(report, dict) and "recorded" in report, "--accept-existing needs a recording")
    check_recorded(policy, report)
    require(not policy["allow"], "allow already has entries: fix the query, or add a reviewed entry by hand")
    kind = family(report)
    for entry in report["recorded"]["shapes"]:
        kinds = sorted(recorded_problems(entry, *(policy[k] for k in LIMITS[kind]), kind))
        # Every overlong command on a collection shares one shape, so allowing it would hide new ones.
        if kinds and not entry["shape"].endswith(TOO_LONG):
            policy["allow"][shape_id(entry["shape"])] = {
                "kinds": kinds, "reason": f"existed before this check, not reviewed: {entry['shape']}"}
    return policy


def check_recorded(policy, report):
    """Check every query shape a test run used. Returns failures and notes."""
    kind = family(report)
    fields = {*LIMITS[kind], "allow"}
    require(isinstance(policy, dict) and set(policy) == fields, f"the recorded policy needs exactly {sorted(fields)}")
    ratio, floor, allow = (policy[k] for k in (*LIMITS[kind], "allow"))
    for key in LIMITS[kind]:
        require(type(policy[key]) in (int, Decimal) and policy[key] >= 0, f"invalid {key}")
    require(isinstance(allow, dict), "allow must map shape IDs to kinds and a reason")
    for key, entry in allow.items():
        require(isinstance(entry, dict) and set(entry) == {"kinds", "reason"}, f"allow {key}: needs exactly kinds and reason")
        require(isinstance(entry["kinds"], list) and entry["kinds"] and set(entry["kinds"]) <= KINDS[kind],
                f"allow {key}: kinds accepts {sorted(KINDS[kind])}")
        require(isinstance(entry["reason"], str) and entry["reason"].strip(), f"allow {key}: give a reason")
    recorded = report["recorded"]
    shapes = recorded["shapes"]
    require(set(report) == {"recorded"} and isinstance(shapes, list) and shapes, "the recording holds no queries")
    failures, notes, ids = [], [], set()
    for entry in shapes:
        key = shape_id(entry["shape"])
        ids.add(key)
        problems = recorded_problems(entry, ratio, floor, kind)
        allowed = allow.get(key, {}).get("kinds", [])
        failures += [f"[{key}] {entry['shape']}: {text}" for problem, text in problems.items() if problem not in allowed]
        notes += [f"[{key}] {entry['shape']}: {'join ' if kind == 'mongodb' else ''}not checked, {text}" for text in entry.get("unjudged", [])]
        if kind == "mongodb" and set(entry["plans"]) == {"EOF"}:
            notes.append(f"[{key}] {entry['shape']}: collection was missing or the filter matches nothing, so no plan was tested")
    notes += [f"allow {key} matches no recorded query" for key in sorted(set(allow) - ids)]
    return failures, notes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("policy", type=Path)
    parser.add_argument("report", type=Path)
    parser.add_argument("--accept-existing", action="store_true",
                        help="once, by hand, never in CI: write a recording's current failures into the policy's empty allow list")
    args = parser.parse_args()
    try:
        policy, report = read(args.policy), read(args.report)
        if args.accept_existing:
            accepted = accept_existing(policy, report)
            args.policy.write_text(json.dumps(accepted, indent=2, default=float) + "\n", encoding="utf-8")
            print(f"Accepted {len(accepted['allow'])} existing query shapes in {args.policy}. Review each one.")
            return 0
        if isinstance(report, dict) and "recorded" in report:
            failures, notes = check_recorded(policy, report)
            passed = f"PASS: {len(report['recorded']['shapes'])} recorded query shapes follow the rules"
        else:
            failures, notes = check(policy, report), []
            passed = "PASS: all supplied plans follow their rules"
    except (ValueError, OSError, ArithmeticError, RecursionError, KeyError, TypeError, AttributeError) as error:
        print(f"INVALID: {error}", file=sys.stderr)
        return 2
    for note in notes:
        print(f"NOTE: {note}", file=sys.stderr)
    for failure in failures:
        print(f"FAIL: {failure}", file=sys.stderr)
    if failures:
        return 1
    print(passed)
    return 0


if __name__ == "__main__":
    sys.exit(main())
