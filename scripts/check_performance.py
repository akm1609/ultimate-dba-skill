#!/usr/bin/env python3
"""Check benchmark results against reviewed workload budgets. No database access."""

import argparse
import json
import sys
from decimal import Decimal
from pathlib import Path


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
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_pairs,
                      parse_float=Decimal)


def mapping(value, label):
    require(isinstance(value, dict) and value and all(k.strip() for k in value),
            f"{label} must be a nonempty object with named fields")
    return value


def fields(value, expected, label):
    actual = mapping(value, label).keys()
    require(actual == expected, f"{label} expected {sorted(expected)}, got {sorted(actual)}")


def number(value, label):
    require(type(value) in (int, Decimal) and Decimal(value).is_finite() and value >= 0,
            f"{label} must be a finite nonnegative number")
    return Decimal(value)


def check(policy, report):
    for label, data in (("policy", policy), ("report", report)):
        fields(data, {"context", "workloads"}, label)
        require(isinstance(data["context"], str) and data["context"].strip(),
                f"{label} needs a benchmark context")
        mapping(data["workloads"], label + ".workloads")
    require(policy["context"] == report["context"], "benchmark contexts differ")
    fields(report["workloads"], set(policy["workloads"]), "workloads")
    failures = []
    for name, spec in policy["workloads"].items():
        run = report["workloads"][name]
        fields(spec, {"min_samples", "metrics"}, name)
        fields(run, {"samples", "errors", "metrics"}, name)
        minimum = spec["min_samples"]
        require(type(minimum) is int and minimum > 0, f"{name}: invalid min_samples")
        for key in ("samples", "errors"):
            require(type(run[key]) is int and run[key] >= 0, f"{name}: invalid {key}")
        if run["samples"] < minimum or run["errors"]:
            failures.append(f"{name}: {run['samples']}/{minimum} samples, {run['errors']} errors")
        metrics = mapping(spec["metrics"], name + ".metrics")
        fields(run["metrics"], set(metrics), name + ".metrics")
        for metric, rule in metrics.items():
            label = f"{name}.{metric}"
            value = number(run["metrics"][metric], label)
            mapping(rule, label)
            direction = "min" if "min" in rule else "max"
            fields(rule, {direction, "baseline", "max_regression_pct"}, label)
            budget = number(rule[direction], label)
            base = number(rule["baseline"], label)
            pct = number(rule["max_regression_pct"], label)
            require(pct < 100, f"{label}: tolerance must be below 100%")
            if direction == "max":
                limit = min(budget, base * (1 + pct / 100))
                passed = value <= limit
            else:
                limit = max(budget, base * (1 - pct / 100))
                passed = value >= limit
            if not passed:
                failures.append(f"{label}: {value} violates {direction} {limit} (baseline {base})")
    return failures


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("policy", type=Path)
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    try:
        failures = check(read(args.policy), read(args.report))
    except (ValueError, OSError, ArithmeticError) as error:
        print(f"INVALID: {error}", file=sys.stderr)
        return 2
    if failures:
        for failure in failures:
            print(f"FAIL: {failure}", file=sys.stderr)
        return 1
    print("PASS: all supplied workloads meet their budgets")
    return 0


if __name__ == "__main__":
    sys.exit(main())
