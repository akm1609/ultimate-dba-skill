# Ultimate DBA

A portable **`dba` skill for Claude, Gemini and ChatGPT**. It covers the four things that break databases in production: **migrations, rollback, query plans and performance regressions**. It also audits existing databases, designs schemas and teaches the reasoning behind each decision. Project rules and CI checks keep regressions out of pull requests.

## Installation

Choose where you want to use `dba`. For a first install from source, [build the installation files](#build-the-installation-files) before following the agent instructions. The team installer runs directly from source.

| Where you work | Setup |
| --- | --- |
| Claude Code | [Install the `/dba` command](#claude-code) |
| Gemini CLI, Codex, OpenCode, GitHub Copilot, Cursor, Antigravity or Devin | [Install the shared skill folder](#other-coding-agents) |
| Hosted chat | [Claude.ai](#claudeai) · [Gemini Gems](#gemini-gems) · [ChatGPT](#chatgpt) |
| A team repository | [Install project rules](#add-it-to-a-project) and optionally [enforce performance budgets](#enforce-performance-budgets) |
| An existing database | [Audit it from a read-only snapshot](#audit-an-existing-database) |
| Another agent | [Use its skill or instructions interface](#other-agents) |

### Build the installation files

If you already have the ZIP or both text files, skip the build. Otherwise, open a terminal in the repository root, the directory containing `SKILL.md` and `tools/`. For a fresh checkout, first run `git clone https://github.com/akm1609/ultimate-dba-skill.git` and `cd ultimate-dba-skill`.

Use Python 3.10 or newer. No extra Python packages are required.

```sh
python3 tools/build.py
```

On Windows, replace `python3` with `py -3` in this guide. The build generates three files in `dist/`. You can build once and reuse them across agents.

| File | What to do with it |
| --- | --- |
| `dist/dba.zip` | Upload the intact ZIP to a skill uploader, or extract it into a local skills directory. |
| `dist/instructions.txt` | Paste the contents into the agent's instructions field. |
| `dist/knowledge.txt` | Attach the file as knowledge or a project source alongside the instructions. |

### Claude Code

For a personal [Claude Code skill](https://code.claude.com/docs/en/skills) available across projects, run these commands from the skill repository on macOS or Linux.

```sh
mkdir -p "$HOME/.claude/skills"
unzip -n dist/dba.zip -d "$HOME/.claude/skills"
```

For **one repository only**, extract the ZIP into that repository's `.claude/skills/` instead. The final path should be `.claude/skills/dba/SKILL.md`. Commit the whole `dba/` folder to share the command with the team.

On Windows, extract the ZIP with File Explorer and copy the resulting `dba` folder into `%USERPROFILE%\.claude\skills\` for personal use, or into `.claude\skills\` in your project.

Start a Claude Code session in your project. Run `/skills` to check for `dba`, then try `/dba Explain why COUNT(email) and COUNT(*) can differ in PostgreSQL.` If you already see a synced copy from Claude.ai, you can use it without another installation.

For large database audits, optionally install the schema auditor subagent so Claude Code can review table groups in parallel. Other clients ignore this file.

```sh
mkdir -p "$HOME/.claude/agents"
cp "$HOME/.claude/skills/dba/agents/claude/dba-schema-auditor.md" "$HOME/.claude/agents/"
```

### Other coding agents

One personal installation works across the local clients below that read `~/.agents/skills/`. On macOS or Linux, run the following once from the skill repository.

```sh
mkdir -p "$HOME/.agents/skills"
unzip -n dist/dba.zip -d "$HOME/.agents/skills"
```

On Windows, copy the extracted `dba` folder into `%USERPROFILE%\.agents\skills\`. For a repository-only installation, use `.agents/skills/` at the project root instead. The [project installer](#add-it-to-a-project) already places a copy there.

| Agent | How to use or verify the skill |
| --- | --- |
| [Gemini CLI](https://geminicli.com/docs/cli/skills/) | Run `/skills reload`, then `/skills list`. Ask Gemini to use the `dba` skill and review the activation prompt. Gemini also supports `~/.gemini/skills/`. |
| [OpenAI Codex CLI and IDE](https://developers.openai.com/codex/skills/) | Use `/skills` or type `$` and select `dba`. Try `$dba Review this migration and its rollback.` |
| [OpenCode](https://opencode.ai/docs/skills/) | Ask OpenCode to load the `dba` skill. Existing installs in `~/.config/opencode/skills/dba/` can stay there. |
| [GitHub Copilot](https://docs.github.com/en/copilot/concepts/customizations/agent-skills) | Ask Copilot to use `dba` in an agent session. For repository use, `.github/skills/dba/` is another supported location. |
| [Cursor](https://cursor.com/docs/context/skills), [Google Antigravity](https://antigravity.google/docs/skills/) and [Devin Local](https://docs.devin.ai/desktop/devin-local/customizations) | Open the workspace and ask the agent to use `dba` with the [example prompt](#check-your-installation). |

Choose one location per client. For remote sessions, make the skill available in the remote workspace or use that service's upload option. A folder on your laptop may be invisible to a cloud agent.

## Use in an agent or chat

### Claude.ai

1. Open **Plugins → Add → Upload plugin**. If your sidebar shows **Customize**, go to **Customize → Skills → + → Create skill → Upload a skill**.
2. Select `dist/dba.zip` without extracting it. Check that the uploaded skill is enabled.
3. Open a new chat and ask Claude to use `dba`. If uploads are missing, check the [Claude skills prerequisites and organization settings](https://support.claude.com/en/articles/12512180-use-skills-in-claude).

### Gemini Gems

1. Open [Gemini](https://gemini.google.com/) on the web and choose **Settings → Gems → New Gem**.
2. Name the Gem **Ultimate DBA** and paste the contents of `dist/instructions.txt` into **Instructions**.
3. Under **Knowledge → Add files**, upload `dist/knowledge.txt`. Save the Gem and start a chat with it. [Google's Gem setup guide](https://support.google.com/gemini/answer/15146780?hl=en) covers file access and sharing.

### ChatGPT

Choose the option available in your workspace.

- **[ChatGPT Skills](https://help.openai.com/en/articles/20001066-skills-in-chatgpt)** — open **Plugins → Skills → Add → Upload from your computer**. Select `dist/dba.zip` and wait for the scan to finish. In a new chat, type `@` and select the DBA skill.
- **[ChatGPT Project](https://help.openai.com/en/articles/10169521-projects-in-chatgpt)** — create or open a project. Under **… → Project settings → Instructions**, paste the contents of `dist/instructions.txt`. Add `dist/knowledge.txt` to the project sources. Start a chat **inside that project**. This works as an alternative when the Skills tab is unavailable.

### Other agents

For an agent that supports [Agent Skills](https://agentskills.io/specification), place the complete extracted `dba/` folder in its documented skills directory. If the agent only supports custom instructions and attachments, paste `instructions.txt` and attach `knowledge.txt`. Chat-only setups can generate SQL and explain verification steps. Executing scripts requires a suitable environment and authorization.

## Add it to a project

Use this option to apply database review rules to feature work. From the skill repository, replace `/path/to/project` with the path to an existing project. The first command previews the changes. Run the second after reviewing the list. The installer reads directly from the source tree, so you can skip the ZIP build.

```sh
python3 scripts/install_project.py "/path/to/project"
python3 scripts/install_project.py "/path/to/project" --apply
```

The installer copies the runtime to `.agents/skills/dba/` and appends [database rules](assets/project/rules.md) to whichever of [AGENTS.md](https://developers.openai.com/codex/guides/agents-md/), [CLAUDE.md](https://code.claude.com/docs/en/memory) and [GEMINI.md](https://geminicli.com/docs/cli/gemini-md/) the project already has. To create or choose files, pass for example `--instruction-files CLAUDE.md,AGENTS.md`. Add `--claude-agents` to install the schema auditor subagent in `.claude/agents/`. Existing instructions stay in place. Identical installs are safe to repeat. Review the project diff and commit the new files to share the rules.

**Claude Code** follows the reference in `CLAUDE.md`. The installer does not register a slash command. For `/dba`, follow the [Claude Code setup](#claude-code).

### Enforce performance budgets

The rules cover new features, including API and ORM changes with no SQL diff, and scale the evidence to the risk: query plans and correctness tests for every data access change, the benchmark gate for hot paths and index changes, and rehearsed rollback plus a clean schema audit for schema and data changes. To block regressions automatically, integrate the [performance check](references/project-guard.md).

1. Define a reproducible benchmark for affected reads, writes and competing workloads on a disposable fixture. Put the project-specific runner at `.dba/benchmark.sh`. It should emit a [candidate report](assets/project/report.example.json) on stdout.
2. Measure a known-good revision. Save the reviewed baseline, absolute limits and permitted regression percentages in `.dba/budgets.json` using the [policy format](assets/project/budgets.example.json). Set a metric's tolerance to zero for strict parity.
3. For GitHub Actions run `python3 scripts/install_project.py "/path/to/project" --apply --github-actions` from this skill repository. Require the `db-performance` status check in [branch protection](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-protected-branches/about-protected-branches). Protect the budgets, harness and workflow with owner review. For other CI systems run these commands from the project root.

```sh
bash -euo pipefail .dba/benchmark.sh > db-report.json &&
python3 .agents/skills/dba/scripts/check_performance.py .dba/budgets.json db-report.json
```

The checker fails on exceeded limits, missing or extra workloads, mismatched contexts, errors, insufficient samples and malformed input. It only covers measured workloads. The installer leaves application-specific benchmarks, real budgets and repository settings to the project. The optional workflow fails if these input files are absent.

### Check every SQL query your tests run

A missing index is invisible on ten rows of test data and slow in production. [record_sql.py](scripts/record_sql.py) records every query your test suite sends to a disposable PostgreSQL or MySQL server, whatever the language or ORM. [check_plans.py](scripts/check_plans.py) then fails queries that no index fits, pages that sort more rows than they return, and queries that read far more rows than they need. The missing index check works on small fixtures too. Follow the [setup](references/project-guard.md#record-the-sql-queries-that-tests-run) and read its limits, mainly for MySQL stored procedures and triggers.

### Check MongoDB query plans

A query that scans a whole collection is fast on test data and fails in production. [check_plans.py](scripts/check_plans.py) reads `explain` output and fails collection scans, in-memory sorts, unexpected indexes, too many documents examined per result, and queries sent to every shard. It can also record every query your tests run, in any language, so new queries are checked without anyone listing them. It needs no load test. Cache pressure, contention and hot shards still do. Follow the [setup](references/project-guard.md).

## Audit an existing database

The skill reviews a whole schema for table design, primary and foreign keys, duplicated data, column types and indexes. It works from a **snapshot**: a read-only script that writes a JSON file without row values, so the skill needs no live connection. PostgreSQL and MySQL snapshots read metadata only. MongoDB declares no schema, so its snapshot reads a random sample of documents and writes out field names, types and sizes.

1. Run the snapshot with a read-only account, preferably on a replica.

   ```sh
   # PostgreSQL 12+
   psql -X -q -A -t -v ON_ERROR_STOP=1 -f assets/audit/snapshot_postgresql.sql -o snapshot.json "$DATABASE_URL"
   # MySQL 8.0.16+, for the database named on the command line
   mysql --batch --raw --skip-column-names --database=app < assets/audit/snapshot_mysql.sql > snapshot.json
   # MongoDB 7.0+, for the database named in the URI
   mongosh --quiet "$MONGODB_URI" assets/audit/snapshot_mongodb.js > snapshot.json
   ```

2. Review the file before sharing it. It holds names, types, constraints, comments, row estimates, sizes and sequence usage as percentages. PostgreSQL snapshots add planner summaries such as the NULL fraction and distinct estimate, but no value lists. MongoDB field names that look like data, such as emails and IDs, are masked, but check the rest.
3. Ask: “Use the dba skill to audit this database snapshot. Focus on keys, duplicated data and column types.” and attach `snapshot.json`.

The skill runs [audit_schema.py](scripts/audit_schema.py) for machine checks, reads a compact digest, then applies a judgment checklist for intent. For example, it decides whether `order_items.price` is a deliberate price-paid snapshot or an accidental copy. It returns ranked findings and a roadmap, and writes change plans only for the items you choose. Large schemas are split along relationships into review groups, which the optional Claude Code subagent reviews in parallel. Opt-in profile probes for [PostgreSQL](assets/audit/profile_postgresql.sql), [MySQL](assets/audit/profile_mysql.sql) and [MongoDB](assets/audit/profile_mongodb.js) confirm duplicates, drift and orphans with counts only. They read table data, so run them only with separate authorization.

You can also run the checks yourself, for example as a CI gate on a rehearsal database.

```sh
python3 scripts/audit_schema.py findings snapshot.json
python3 scripts/audit_schema.py findings snapshot.json --fail-on high
python3 scripts/audit_schema.py digest snapshot.json --tables orders,customers
python3 scripts/audit_schema.py groups snapshot.json --max-tables 25
```

For SQL Server, Oracle and SQLite there is no snapshot script yet. Share the DDL and the skill applies the same checklist by hand.

## Check your installation

Try this in a new session after selecting the skill, Gem or project.

> Use the dba skill. Design a PostgreSQL 16 schema for customers and orders. Show the relationship diagram, explain one index choice and include rollback SQL. Only draft the change.

Expect a Mermaid ER diagram before the DDL, a reason for the index, rollback steps and a clear indication that the scripts have not been tested. For native skills, also check the client's skill list or activation indicator.

### Troubleshooting and updates

- **Missing files** — run `python3 tools/build.py` from the skill repository. The generated `dist/` directory is excluded from Git.
- **Skill missing** — check for `skills/dba/SKILL.md` with `references/`, `assets/` and `scripts/` alongside the file. An extra `dba/` directory or a lone `SKILL.md` breaks the layout. Reload the client or start a new session.
- **Stale or duplicate skill** — the `-n` extraction flag skips existing files. To update, rebuild, extract into a temporary directory, compare with your current copy and replace the complete folder after saving local changes. For a project installer conflict, merge the reported files or rule blocks manually. For a hosted agent, refresh the ZIP or both text files together.
- **Remove the skill** — disable it in the client or remove only the installed `dba/` folder. For a project installation, also remove only the sections between `<!-- dba:begin -->` and `<!-- dba:end -->` including the markers, and `.claude/agents/dba-schema-auditor.md` if you installed it. Review any optional CI workflow and required status check before retiring them.

## What to ask

| Example request | What the skill produces |
| --- | --- |
| “Design a multitenant order service for a flash sale at 8,000 writes/s.” | [Model](references/adv-modeling.md) with Mermaid ER diagram before DDL, cardinality, constraints, capacity, partitioning, [concurrency and caching](references/adv-scaling.md) |
| “Audit our MySQL schema for key, duplication and column type problems.” | [Snapshot audit](references/adv-audit.md) with ranked findings, inferred relationships, a roadmap and opt-in data probes |
| “Explain why our orders endpoint regressed. Here are the SQL and plan.” | [Plan analysis](references/adv-performance.md), equivalent rewrite, ranked indexes, write costs and [measurement commands](references/adv-diagnostics.md) |
| “Review my payment procedure and monthly reporting view.” | [Findings](references/adv-logic.md) with failure examples, corrections, regression tests and a [short lesson](references/teaching.md) |
| “Move MySQL to PostgreSQL with a two-minute write pause.” | [Conversion ledger](references/adv-migrations.md), snapshot and replay strategy, cutover criteria, reconciliation and failback after new writes |
| “Backfill a column without losing concurrent updates.” | [Deployment and rollback](references/adv-changes.md) with preflight, bounded batches, verification, conflict checks and explicit loss risks |
| “Our MongoDB queries got slow as orders grew.” | [Type drift, growth and index findings](references/adv-mongodb.md), explain analysis, a plan check for CI and reversible index and backfill steps |
| “Our new endpoint adds two ORM queries per item. Can we ship?” | [Project checks](references/project-guard.md), workload impact, evidence required and release blockers |

The [version guide](references/versions.md) covers PostgreSQL (with a [PostgreSQL 19 guide](references/adv-postgresql19.md)), MySQL/InnoDB, SQL Server, Oracle, SQLite, [MongoDB](references/adv-mongodb.md), and [DynamoDB, Redis and ClickHouse](references/adv-stores.md). The skill checks vendor documentation for the requested release and compatibility settings when available. PostgreSQL 16+ is the drafting default when the engine is unknown. An untested change stays unverified. Availability, timing and rollback guarantees require workload-specific tests.

## Verify the skill

```sh
python3 -m unittest discover -s tests -v
python3 tools/build.py
sh tests/postgres.sh 16
sh tests/postgres.sh 19
sh tests/audit_postgres.sh 16
sh tests/audit_mysql.sh 8.4
sh tests/audit_mongodb.sh 8.0
sh tests/record_sql.sh postgresql 18
sh tests/record_sql.sh mysql 8.4
```

The offline suite checks the installer, package, CI checker, SQLite diagnostics and [streaming export comparison](scripts/compare_exports.py). An integration test demonstrates the gate rejecting four SQL calls in place of one for identical results. The optional Docker test runs the [forward](assets/postgresql/up.sql) and [rollback](assets/postgresql/down.sql) scripts against a disposable PostgreSQL lab with no network or host database. Expected negative cases deliberately trigger SQL errors. The fixture covers 1,100 rows, including 900 eligible changes, a repeat deployment, a missing key, a partial backfill and an intervening write.

The audit tests load schemas with planted defects into disposable PostgreSQL and MySQL containers with no network. The defects include missing and mistyped keys, an almost exhausted sequence, copied columns, float money and duplicate and invalid indexes. Each test takes a snapshot, runs the profile probes and checks that every planted defect is found and the clean control tables stay clean. PostgreSQL 18 and 19 runs also plant constraints that are not enforced. The audit has been exercised on PostgreSQL 16 through 19 and MySQL 8.4 and 9.7. The MongoDB test runs on a standalone server with access control and on a two-shard cluster. It also proves that no planted field value reaches a snapshot or plan report, and compares plan verdicts for good and bad queries, both listed and recorded. It has been exercised on MongoDB 7.0, 8.0 and 9.0. The SQL recording test runs about 50 queries with known verdicts on tables of a few rows. It has been exercised on PostgreSQL 16 through 19 and MySQL 8.0, 8.4 and 9.7. Behavior evals for the skill itself are in [evals/evals.json](evals/evals.json). Run them with the skill-creator skill.

The PostgreSQL lab has been exercised on 16 through 19, and SQLite diagnostic SQL on 3.54 and 3.55. Other engine and version guidance is documentation-based. Validate the actual target, drivers, privileges and production-scale workload before rollout.

## License

[MIT](LICENSE) · Copyright (c) 2026 Ashish Kumar Mishra
