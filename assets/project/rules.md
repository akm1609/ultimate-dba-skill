## Database performance and change safety

For any change to data access, ORM code, migrations, jobs, APIs, caches, database configuration or traffic patterns, follow the DBA skill in `.agents/skills/dba/SKILL.md`. Apply these checks even if no SQL file changed.

1. Identify affected reads, writes and existing callers. State the invariant, query count per operation, expected result size, peak QPS and tenant skew. Look for N+1 requests, unbounded reads, duplicate writes, lock contention and excessive payloads.
2. Add a representative benchmark and correctness tests for each new access path. Exercise common and hot keys, concurrent writes, retries and a large dataset. Compare existing workloads on base and candidate with equivalent fixtures, plans, parameters, concurrency and cache state. Include a competing write workload for index changes.
3. Run the project's benchmark on a disposable database. Check the candidate report with `python3 .agents/skills/dba/scripts/check_performance.py .dba/budgets.json REPORT.json` using the actual report path. Follow `.agents/skills/dba/references/project-guard.md`. Never pass sample results off as measurements, drop a failing workload, or relax a budget to make a feature pass.
4. Require paired rollout and rollback scripts, lock/data loss assessment, and a successful rehearsal for schema or data changes. Explain the most important trade-off and how to verify it.
5. Report the measured before/after values, plans and checks in the review. Treat failed checks, missing benchmarks, changed fixtures, untested rollback and unexplained regressions as release blockers. If tools or baselines are absent, supply a concrete test plan and mark the change unverified. Do not claim a pass.
