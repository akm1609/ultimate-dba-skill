#!/usr/bin/env python3
"""Preview or install the DBA skill and project rules without replacing local edits."""

import argparse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILL = Path(".agents/skills/dba")
BEGIN = "<!-- dba:begin -->"
END = "<!-- dba:end -->"
INSTRUCTION_FILES = ("AGENTS.md", "CLAUDE.md", "GEMINI.md")
AUDITOR = "agents/claude/dba-schema-auditor.md"


def skill_files():
    # Only release the runtime files. Never include dumps, snapshots or local benchmark output.
    names = [
        "SKILL.md", "LICENSE", "agents/openai.yaml", AUDITOR,
        "scripts/install_project.py", "scripts/check_performance.py", "scripts/compare_exports.py",
        "scripts/audit_schema.py", "scripts/check_plans.py", "scripts/record_sql.py",
        "assets/postgresql/up.sql", "assets/postgresql/down.sql",
        "assets/audit/snapshot_postgresql.sql", "assets/audit/snapshot_mysql.sql",
        "assets/audit/profile_postgresql.sql", "assets/audit/profile_mysql.sql",
        "assets/audit/snapshot_mongodb.js", "assets/audit/profile_mongodb.js",
        "assets/project/explain_mongodb.js", "assets/project/queries.example.js",
        "assets/project/plans.example.json", "assets/project/record_mongodb.js", "assets/project/recorded.example.json",
        "assets/project/recorded-sql.example.json",
        "assets/project/budgets.example.json", "assets/project/report.example.json",
        "assets/project/rules.md", "assets/project/db-performance.yml",
    ]
    return [Path(name) for name in names] + [
        Path("references") / (name + ".md") for name in (
            "adv-audit", "adv-changes", "adv-diagnostics", "adv-logic", "adv-migrations", "adv-modeling",
            "adv-mongodb", "adv-performance", "adv-postgresql19", "adv-scaling", "adv-stores", "project-guard", "teaching", "versions")
    ]


def instruction_targets(project, requested):
    if requested is not None:
        names = list(dict.fromkeys(n.strip() for n in requested.split(",") if n.strip()))
        if not names or set(names) - set(INSTRUCTION_FILES):
            raise ValueError(f"--instruction-files accepts {', '.join(INSTRUCTION_FILES)}")
        return [Path(n) for n in names]
    # By default only extend instruction files the project already uses.
    found = [Path(n) for n in INSTRUCTION_FILES if (project / n).is_symlink() or (project / n).exists()]
    if not found:
        raise ValueError("no AGENTS.md, CLAUDE.md or GEMINI.md found; choose files with --instruction-files")
    return found


def plan(project, github=False, requested=None, claude_agents=False):
    if not project.is_dir():
        raise ValueError(f"project directory does not exist: {project}")
    files = {SKILL / name: (ROOT / name).read_bytes() for name in skill_files()}
    if github:
        files[Path(".github/workflows/db-performance.yml")] = files[SKILL / "assets/project/db-performance.yml"]
    if claude_agents:
        files[Path(".claude/agents/dba-schema-auditor.md")] = files[SKILL / AUDITOR]
    block = (BEGIN + "\n" + files[SKILL / "assets/project/rules.md"].decode() + END).encode()
    rules = instruction_targets(project, requested)
    changes = []
    for name in [*files, *rules]:
        path = project / name
        if any((project / part).is_symlink() for part in (name, *name.parents)):
            raise ValueError(f"review symlink manually: {name}")
        old = path.read_bytes() if path.exists() else None
        if name in rules:
            existing = old or b""
            existing.decode("utf-8")
            if block in existing:
                continue
            if BEGIN.encode() in existing or END.encode() in existing:
                raise ValueError(f"existing DBA block differs in {name}, merge manually")
            data = (b"\n\n" if existing else b"") + block + b"\n"
        else:
            data = files[name]
            if old == data:
                continue
            if old is not None:
                raise ValueError(f"existing file differs: {name}, merge manually")
        changes.append((name, old is not None, data))
    return changes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument("--apply", action="store_true", help="write the proposed files")
    parser.add_argument("--github-actions", action="store_true", help="also install the CI workflow")
    parser.add_argument("--instruction-files", metavar="FILES",
                        help="comma-separated rule files to create or extend: AGENTS.md, CLAUDE.md, GEMINI.md "
                             "(default: those that already exist)")
    parser.add_argument("--claude-agents", action="store_true",
                        help="also install the Claude Code schema auditor subagent in .claude/agents/")
    args = parser.parse_args()
    project = args.project.resolve()
    try:
        changes = plan(project, args.github_actions, args.instruction_files, args.claude_agents)
        for name, append, data in changes:
            print("append" if append else "create", name)
            if args.apply:
                path = project / name
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open("ab" if append else "xb") as out:
                    out.write(data)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    if not changes:
        print("Already installed.")
    elif not args.apply:
        print("Preview only. Add --apply to write.")
    if args.github_actions:
        print("CI requires .dba/benchmark.sh and .dba/budgets.json. See references/project-guard.md.")


if __name__ == "__main__":
    main()
