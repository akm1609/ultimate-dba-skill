# Ultimate DBA

A portable **`dba` skill for Claude, Gemini and ChatGPT**. It reviews database changes, designs schemas, tunes queries, plans migrations and teaches the reasoning behind each decision. It also supplies project rules and a CI check for performance regressions.

## Installation

Choose where you want to use `dba`. For a first install from source, [build the installation files](#build-the-installation-files) before following the agent instructions. The team installer runs directly from source.

| Where you work | Setup |
| --- | --- |
| Claude Code | [Install the `/dba` command](#claude-code) |
| Gemini CLI, Codex, OpenCode, GitHub Copilot, Cursor, Antigravity or Devin | [Install the shared skill folder](#other-coding-agents) |
| Hosted chat | [Claude.ai](#claudeai) · [Gemini Gems](#gemini-gems) · [ChatGPT](#chatgpt) |
| A team repository | [Install project rules](#add-it-to-a-project) and optionally [enforce performance budgets](#enforce-performance-budgets) |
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

The installer copies the runtime to `.agents/skills/dba/` and appends [database rules](assets/project/rules.md) to [AGENTS.md](https://developers.openai.com/codex/guides/agents-md/), [CLAUDE.md](https://code.claude.com/docs/en/memory) and [GEMINI.md](https://geminicli.com/docs/cli/gemini-md/). Existing instructions stay in place. Identical installs are safe to repeat. Review the project diff and commit the new files to share the rules.

**Claude Code** follows the reference in `CLAUDE.md`. The installer does not register a slash command. For `/dba`, follow the [Claude Code setup](#claude-code).

### Enforce performance budgets

The rules cover new features, including API and ORM changes with no SQL diff. They require a correctness test, representative workloads and before/after evidence. To block regressions automatically, integrate the [performance check](references/project-guard.md).

1. Define a reproducible benchmark for affected reads, writes and competing workloads on a disposable fixture. Put the project-specific runner at `.dba/benchmark.sh`. It should emit a [candidate report](assets/project/report.example.json) on stdout.
2. Measure a known-good revision. Save the reviewed baseline, absolute limits and permitted regression percentages in `.dba/budgets.json` using the [policy format](assets/project/budgets.example.json). Set a metric's tolerance to zero for strict parity.
3. For GitHub Actions run `python3 scripts/install_project.py "/path/to/project" --apply --github-actions` from this skill repository. Require the `db-performance` status check in [branch protection](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-protected-branches/about-protected-branches). Protect the budgets, harness and workflow with owner review. For other CI systems run these commands from the project root.

```sh
bash -euo pipefail .dba/benchmark.sh > db-report.json &&
python3 .agents/skills/dba/scripts/check_performance.py .dba/budgets.json db-report.json
```

The checker fails on exceeded limits, missing or extra workloads, mismatched contexts, errors, insufficient samples and malformed input. It only covers measured workloads. The installer leaves application-specific benchmarks, real budgets and repository settings to the project. The optional workflow fails if these input files are absent.

## Check your installation

Try this in a new session after selecting the skill, Gem or project.

> Use the dba skill. Design a PostgreSQL 16 schema for customers and orders. Show the relationship diagram, explain one index choice and include rollback SQL. Only draft the change.

Expect a Mermaid ER diagram before the DDL, a reason for the index, rollback steps and a clear indication that the scripts have not been tested. For native skills, also check the client's skill list or activation indicator.

### Troubleshooting and updates

- **Missing files** — run `python3 tools/build.py` from the skill repository. The generated `dist/` directory is excluded from Git.
- **Skill missing** — check for `skills/dba/SKILL.md` with `references/`, `assets/` and `scripts/` alongside the file. An extra `dba/` directory or a lone `SKILL.md` breaks the layout. Reload the client or start a new session.
- **Stale or duplicate skill** — the `-n` extraction flag skips existing files. To update, rebuild, extract into a temporary directory, compare with your current copy and replace the complete folder after saving local changes. For a project installer conflict, merge the reported files or rule blocks manually. For a hosted agent, refresh the ZIP or both text files together.
- **Remove the skill** — disable it in the client or remove only the installed `dba/` folder. For a project installation, also remove only the sections between `<!-- dba:begin -->` and `<!-- dba:end -->` including the markers. Review any optional CI workflow and required status check before retiring them.

## What to ask

| Example request | What the skill produces |
| --- | --- |
| “Design a multitenant order service for a flash sale at 8,000 writes/s.” | [Model](references/adv-modeling.md) with Mermaid ER diagram before DDL, cardinality, constraints, capacity, partitioning, [concurrency and caching](references/adv-scaling.md) |
| “Explain why our orders endpoint regressed. Here are the SQL and plan.” | [Plan analysis](references/adv-performance.md), equivalent rewrite, ranked indexes, write costs and [measurement commands](references/adv-diagnostics.md) |
| “Review my payment procedure and monthly reporting view.” | [Findings](references/adv-logic.md) with failure examples, corrections, regression tests and a [short lesson](references/teaching.md) |
| “Move MySQL to PostgreSQL with a two-minute write pause.” | [Conversion ledger](references/adv-migrations.md), snapshot and replay strategy, cutover criteria, reconciliation and failback after new writes |
| “Backfill a column without losing concurrent updates.” | [Deployment and rollback](references/adv-changes.md) with preflight, bounded batches, verification, conflict checks and explicit loss risks |
| “Our new endpoint adds two ORM queries per item. Can we ship?” | [Project checks](references/project-guard.md), workload impact, evidence required and release blockers |

The [version guide](references/versions.md) covers PostgreSQL, MySQL/InnoDB, SQL Server, Oracle, SQLite, [DynamoDB, MongoDB, Redis and ClickHouse](references/adv-stores.md). The skill checks vendor documentation for the requested release and compatibility settings when available. PostgreSQL 16+ is the drafting default when the engine is unknown. An untested change stays unverified. Availability, timing and rollback guarantees require workload-specific tests.

## Verify the skill

```sh
python3 -m unittest discover -s tests -v
python3 tools/build.py
sh tests/postgres.sh 16
sh tests/postgres.sh 19
```

The offline suite checks the installer, package, CI checker, SQLite diagnostics and [streaming export comparison](scripts/compare_exports.py). An integration test demonstrates the gate rejecting four SQL calls in place of one for identical results. The optional Docker test runs the [forward](assets/postgresql/up.sql) and [rollback](assets/postgresql/down.sql) scripts against a disposable PostgreSQL lab with no network or host database. Expected negative cases deliberately trigger SQL errors. The fixture covers 1,100 rows, including 900 eligible changes, a repeat deployment, a missing key, a partial backfill and an intervening write.

The PostgreSQL lab has been exercised on 16 through 19, and SQLite diagnostic SQL on 3.54 and 3.55. Other engine and version guidance is documentation-based. Validate the actual target, drivers, privileges and production-scale workload before rollout.

## License

[MIT](LICENSE) · Copyright (c) 2026 u1pns
