# Prevent regressions in a project

Use this when onboarding a repository, reviewing feature work or enforcing performance budgets. Project instructions guide agents. A required CI check enforces the measured limits for covered workloads. Neither can infer every workload from a diff.

## Install and scope

From the skill directory, preview `python3 scripts/install_project.py /path/to/project`. Add `--apply` for an authorized installation. Include `--github-actions` to add the optional pull request workflow and `--claude-agents` for the Claude Code schema auditor subagent. Review the resulting diff and any nested project instructions. The installer copies the skill to `.agents/skills/dba/`, appends a marked [rules block](../assets/project/rules.md) to the AGENTS.md, CLAUDE.md or GEMINI.md files the project already has, and refuses conflicting installations. Choose files explicitly with `--instruction-files`. The default preview writes nothing. For other agents use the rules as project instructions and attach the skill if file access is unavailable.

The rules scale evidence to risk: every data access change needs plans and correctness tests, hot paths and index changes need the benchmark gate, and schema or data changes need rehearsed rollback and a clean [schema audit](adv-audit.md) of new objects. Trace a feature from API, job or event to every read, write, trigger, cache and replica. Include ORM-generated queries and work done in loops. Map changed paths to benchmark IDs and record gaps. For a new workload agree a budget and establish a reviewed reference run before gating it. Retain the old workloads so a new endpoint cannot quietly slow another down.

## Run the check

1. Build a repeatable harness on an isolated fixture. Pin engine/configuration, hardware class, data size/skew, concurrency, arrival mix, warmup, sample count and cache state. Give this setup a context identifier. Use representative parameters and test correctness separately. Run the known-good revision repeatedly to measure noise and establish baselines. Avoid production data and credentials.
2. Store the reviewed policy in `.dba/budgets.json`. Adapt the [example policy](../assets/project/budgets.example.json) with **real** measurements and service objectives. Use unique workload and metric names including units. Give each metric exactly one absolute `max` (latency, reads, calls, lock waits) or `min` (throughput) and a baseline. Set `max_regression_pct` to 0 for strict parity or a justified tolerance below 100. The stricter absolute or relative limit wins. A baseline of 20 ms with 5% tolerance and a 25 ms maximum permits 21 ms.
3. Run the same harness on the candidate. Emit a [report](../assets/project/report.example.json) with precisely the same workload IDs, metric names and context. Supply completed sample counts and errors. Use nonnegative, finite JSON numbers. Do not compare a measured percentile to an average. Check p99, rows examined, query count per request and write cost where relevant. Use trustworthy sample sizes and independent runs.
4. From the project root run `python3 .agents/skills/dba/scripts/check_performance.py .dba/budgets.json /path/to/report.json`. Exit 0 means supplied measurements passed, 1 means a regression, errors or insufficient samples, and 2 means invalid, missing or mismatched evidence. Report all failures. Investigate changes to cardinality, plans, waits and workload shape. Reproduce with the same fixture and rerun all affected workloads after a fix.

## Check MongoDB query plans

A latency benchmark on a small fixture passes even when a query scans the whole collection. Plan rules catch that without load. Use both checks: **recording** finds queries nobody listed, and **listed queries** pin the exact index and ratio for the hottest ones.

### Record what the tests run

This works for any language or ODM, because the server's profiler does the recording. Run it only on a disposable test database: it drops `system.profile` and profiles every operation.

```sh
export DBA_DISPOSABLE=app_test      # must repeat the database name in $TEST_URI
DBA_RECORD=start mongosh --quiet "$TEST_URI" .agents/skills/dba/assets/project/record_mongodb.js
npm test                            # your suite, against the same database
DBA_RECORD=report mongosh --quiet "$TEST_URI" .agents/skills/dba/assets/project/record_mongodb.js > recorded-report.json
python3 .agents/skills/dba/scripts/check_plans.py .dba/recorded.json recorded-report.json
```

Start `.dba/recorded.json` from the [example](../assets/project/recorded.example.json). The check fails collection scans, in-memory sorts, joins without an index (`$lookup`, `$graphLookup` and `$unionWith`), and operations that examine more than `max_docs_per_result` once they read `ignore_below_docs` documents. Each failure starts with a shape ID. To accept one, add `"ID": {"kinds": ["collection_scan"], "reason": "countries has 250 rows"}` to `allow`. On an existing project run `check_plans.py .dba/recorded.json recorded-report.json --accept-existing` once, by hand. It writes today's failures into an empty `allow` list, so only new ones block. Review those entries and fix the worst. Never run it in CI. A command too long for the profiler has no shape of its own, so it is left out and keeps failing. Shorten it: allowing it would cover every long command on that collection.

- It sees only queries the tests run, with the test data. A weak index shows up only if the fixture is skewed and has hundreds of matching documents.
- Clean up with `deleteMany({})` rather than dropping the database, which also deletes the recording. The report step fails if entries were lost or the profiler was off at the end. Raise `DBA_PROFILE_MB` (default 256) for long suites.
- `mongos` has no profiler. Record on a standalone or a one-member replica set, since each member profiles only its own operations and reads sent to a secondary would be missed. Check shard targeting with listed queries.
- Parallel workers with a database each need a recording each.
- Tell the user how joins are judged, because the profiler alone gives false confidence: on 7.0 it reports zero documents examined for a `$lookup` that scans the joined collection. The recorder therefore checks every joined collection itself, at any depth. For `$lookup` with a `foreignField` and `$graphLookup` it needs an index that starts with the join field. For a `$lookup` with only a `pipeline` and `$unionWith` it asks the server to plan the inner pipeline, without running it, and fails a collection scan. A `$unionWith` without a filter always reads everything, so allow it with a reason if that is intended.
- Joins are judged by the indexes present at the report step. A joined collection that no longer exists gives a `NOTE`, not a failure, so don't drop collections before the report.

### Pin the hottest queries

1. List hot queries in `.dba/queries.js`, starting from the [example](../assets/project/queries.example.js). Write them as the application sends them, with parameters that match fixture documents.
2. Set the rules in `.dba/plans.json` from the [example](../assets/project/plans.example.json). `max_docs_per_result` is required. `index` pins one name or a list. `min_results` (default 1) rejects a fixture that never exercises the query. `max_shards` (default 1) applies to plans taken through mongos: give the fixture at least two shards with data, or it proves nothing.
3. Load the fixture into a disposable server, then run both steps. Exit codes match the performance check.

```sh
mongosh --quiet "$FIXTURE_URI" .agents/skills/dba/assets/project/explain_mongodb.js > plans-report.json
python3 .agents/skills/dba/scripts/check_plans.py .dba/plans.json plans-report.json
```

Collection scans, blocking sorts, `$lookup` scans and stages without counters fail unless listed in `allow` as `collection_scan`, `sort`, `lookup_scan` or `unmeasured_stage`. Allow one only with a stated bound, such as a lookup collection that stays under 100 documents. For `$group` queries, results are groups, so set the ratio to the expected documents per group. Plan checks complement the benchmark. They do not cover cache pressure, contention or hot shards.

## Make it enforceable

The [GitHub Actions workflow](../assets/project/db-performance.yml) expects a project-owned Bash harness at `.dba/benchmark.sh`. It must create a disposable fixture, run the application benchmark, write **only** the candidate JSON to stdout, send logs to stderr, clean up and exit nonzero on failure. Never use the sample report as the harness. Adapt runner provisioning to the project and calibrate noise on that runner. Keep pull request jobs isolated from live services and secrets. In other CI systems run the same harness and checker and propagate their exit statuses.

The workflow also runs `bash .dba/explain.sh` when `.dba/plans.json` exists, and `bash .dba/record.sh` when `.dba/recorded.json` exists, then checks each report. These project-owned scripts start the fixture and write only the report to stdout. Protect both JSON files with owner review, since deleting one skips its check.

Require the `db-performance` status check in [branch protection](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-protected-branches/about-protected-branches). Require owner review for changes to the harness, checker, workflow, test coverage and baselines. Review every new path for benchmark coverage. The checker cannot detect a feature the harness never exercises, validate a fabricated report or configure repository settings. A passing check does not prove that all real traffic will meet its latency target. For a deliberate trade-off record the decision and rebaseline in a separately reviewed change. Never bypass a failed check by retrying until a lucky pass.
