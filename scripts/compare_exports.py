#!/usr/bin/env python3
"""Compare sorted canonical JSON Lines exports by key without printing row data."""

import argparse
import json
import sys
from pathlib import Path


def rows(stream, side, width):
    previous = None
    for line_number, line in enumerate(stream, 1):
        try:
            row = json.loads(line)
        except ValueError:
            row = None
        if (not isinstance(row, list) or len(row) < 2 or not isinstance(row[0], str)
                or not row[0] or not all(v is None or isinstance(v, str) for v in row)):
            raise ValueError(f"{side} line {line_number}: expected [key, value, ...] strings or null")
        if width is None:
            width = len(row)
        if len(row) != width:
            raise ValueError(f"{side} line {line_number}: wrong column count")
        if previous is not None and row[0] <= previous:
            raise ValueError(f"{side} line {line_number}: duplicate or unsorted key")
        previous = row[0]
        yield row


def compare(source, target):
    left = rows(source, "source", None)
    a = next(left, None)
    right = rows(target, "target", len(a) if a else None)
    b = next(right, None)
    counts = dict(equal=0, changed=0, source_only=0, target_only=0)
    while a is not None or b is not None:
        if b is None or (a is not None and a[0] < b[0]):
            counts["source_only"] += 1
            a = next(left, None)
        elif a is None or b[0] < a[0]:
            counts["target_only"] += 1
            b = next(right, None)
        else:
            counts["equal" if a == b else "changed"] += 1
            a, b = next(left, None), next(right, None)
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("target", type=Path)
    args = parser.parse_args()
    try:
        if args.source.samefile(args.target):
            raise ValueError("source and target must be separate exports")
        with args.source.open(encoding="utf-8") as src, args.target.open(encoding="utf-8") as dst:
            counts = compare(src, dst)
    except UnicodeError:
        parser.error("exports must be UTF-8")
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(counts))
    return int(any(counts[key] for key in ("changed", "source_only", "target_only")))


if __name__ == "__main__":
    sys.exit(main())
