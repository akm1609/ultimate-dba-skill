#!/usr/bin/env python3
"""Check check_plans.py verdicts on real explain output against the expected cases. Used by the Docker harness."""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.check_plans import check, read

CASES = ROOT / "tests/fixtures/plans/cases.json"


def verdicts(report, topology):
    """Return the queries whose failures differ from the expected ones, with both sides."""
    cases = json.loads(CASES.read_text(encoding="utf-8"))
    policy = read(ROOT / "assets/project/plans.example.json")
    policy["queries"].update(cases["rules"])
    wrong = {}
    for name in policy["queries"]:
        failures = check({"context": policy["context"], "queries": {name: policy["queries"][name]}},
                         {"context": report["context"], "plans": {name: report["plans"][name]}})
        # Newer servers run $lookup on the merging node, where explain has no counters.
        options = cases["version_dependent"].get(name, []) if topology == "sharded" else []
        if options and (any(o in f for f in failures for o in options) or name == "order_with_customer" and not failures):
            continue
        expected = cases[topology].get(name, [])
        if len(failures) != len(expected) or not all(any(e in f for f in failures) for e in expected):
            wrong[name] = {"expected": expected, "got": failures}
    return wrong


def main():
    topology, path = sys.argv[1], Path(sys.argv[2])
    wrong = verdicts(read(path), topology)
    if wrong:
        print(json.dumps(wrong, indent=1), file=sys.stderr)
        return 1
    print(f"Plan verdicts on {topology} output match every case.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
