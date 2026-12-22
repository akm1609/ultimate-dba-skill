#!/usr/bin/env python3
"""Check verdicts on a recorded workload (tests/fixtures/plans/workload_mongodb.js). Used by the Docker harness."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.check_plans import check_recorded, read

EXPECTED = [
    ("orders.find {\"note\":\"?\"}", "COLLSCAN"),
    ("orders.find {\"note\":\"?\"}", "examined 4000 documents for 0"),
    ("orders.find {\"t\":\"?\"} sort {\"x\":1}", "in-memory sort"),
    ("\"foreignField\":\"code\"", "without an index on customers.code"),
    ("\"pipeline\":[{\"$match\":{\"$expr\"", "examined 2020 documents for 20"),
    ("orders.update {\"t\":\"?\",\"x\":\"?\"}", "examined 200 documents for 2"),
    ("orders.remove {\"x\":\"?\"}", "COLLSCAN"),
    ("orders.remove {\"x\":\"?\"}", "examined"),
    ("orders.count {\"x\":\"?\"}", "COLLSCAN"),
]


def unexpected(report):
    failures, notes = check_recorded(read(ROOT / "assets/project/recorded.example.json"), report)
    missing = [e for e in EXPECTED if not any(e[0] in f and e[1] in f for f in failures)]
    # Newer servers also count the documents an unindexed $lookup reads, which can add a second line for that query.
    extra = [f for f in failures if not any(e[0] in f and e[1] in f for e in EXPECTED) and '"foreignField":"code"' not in f]
    if len(notes) != 1 or "missing.find" not in notes[0]:
        extra += ["notes: " + repr(notes)]
    return missing, extra


if __name__ == "__main__":
    wrong = unexpected(read(Path(sys.argv[1])))
    if any(wrong):
        sys.exit(f"missing: {wrong[0]}\nunexpected: {wrong[1]}")
    print("Recorded workload verdicts match every case.")
