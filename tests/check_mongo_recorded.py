#!/usr/bin/env python3
"""Check verdicts on a recorded workload (tests/fixtures/plans/workload_mongodb.js). Used by the Docker harness."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.check_plans import check_recorded, read

JOINS = [
    ('"foreignField":"code"}}]', "customers.code"),
    ('"$expr":{"$eq":["$code"', "customers (joined pipeline)"),
    ('"connectToField":"code"', "customers.code"),
    ('"$unionWith":{"coll":"customers","pipeline":[{"$match":{"code"', "customers (joined pipeline)"),
    ('"$unionWith":{"coll":"scratch"', "scratch (joined pipeline)"),
    ('"$facet":{"a":[{"$lookup"', "customers (joined pipeline)"),
    ('"from":"active","localField":"c","foreignField":"code"', "active.code"),
    ('"$expr":{"$gt":["$code"', "customers (joined pipeline)"),
]
EXPECTED = [
    ("orders.find {\"note\":\"?\"}", "COLLSCAN"),
    ("orders.find {\"note\":\"?\"}", "examined 4000 documents for 0"),
    ("orders.find {\"t\":\"?\"} sort {\"x\":1}", "in-memory sort"),
    ('"$expr":{"$eq":["$code"', "examined 2020 documents for 20"),
    *((shape, "join without an index on " + target) for shape, target in JOINS),
    ("orders.update {\"t\":\"?\",\"x\":\"?\"}", "examined 200 documents for 2"),
    ("orders.remove {\"x\":\"?\"}", "COLLSCAN"),
    ("orders.remove {\"x\":\"?\"}", "examined"),
    ("orders.count {\"x\":\"?\"}", "COLLSCAN"),
]


def unexpected(report):
    failures, notes = check_recorded(read(ROOT / "assets/project/recorded.example.json"), report)
    missing = [e for e in EXPECTED if not any(e[0] in f and e[1] in f for f in failures)]
    # Servers differ in whether the profiler counts or names a join's own scan, which can add a line for those queries.
    extra = [f for f in failures if not any(e[0] in f and e[1] in f for e in EXPECTED)
             and not ((": examined " in f or "COLLSCAN" in f) and any(shape in f for shape, _ in JOINS))]
    if len(notes) != 2 or not any("missing.find" in n for n in notes) or not any("join not checked, absent" in n for n in notes):
        extra += ["notes: " + repr(notes)]
    return missing, extra


if __name__ == "__main__":
    wrong = unexpected(read(Path(sys.argv[1])))
    if any(wrong):
        sys.exit(f"missing: {wrong[0]}\nunexpected: {wrong[1]}")
    print("Recorded workload verdicts match every case.")
