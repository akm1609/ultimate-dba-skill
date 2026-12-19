#!/usr/bin/env python3
"""Check audit findings JSON against the planted defects for one engine. Used by the Docker harnesses."""

import json
import sys
from pathlib import Path

EXPECTED = Path(__file__).resolve().parent / "fixtures/audit/expected.json"


def problems(findings, engine):
    spec = json.loads(EXPECTED.read_text(encoding="utf-8"))[engine]
    got = {(f["rule"], f["object"]) for f in findings}
    missing = sorted(set(map(tuple, spec["findings"])) - got)
    clean = sorted(o for _, o in got if o.startswith(tuple(spec["clean"])))
    return missing, clean, len(spec["findings"])


def main():
    engine, path = sys.argv[1], Path(sys.argv[2])
    findings = json.loads(path.read_text(encoding="utf-8"))["findings"]
    missing, clean, expected = problems(findings, engine)
    if missing or clean:
        print(f"Missing: {missing}. Unexpected on clean tables: {clean}.", file=sys.stderr)
        return 1
    print(f"{expected} planted defects found, clean tables untouched, {len(findings)} findings total.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
