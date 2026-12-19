#!/usr/bin/env python3
"""Preview or install the DBA skill and project rules without replacing local edits."""

import argparse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILL = Path(".agents/skills/dba")
BEGIN = "<!-- dba:begin -->"
END = "<!-- dba:end -->"


def skill_files():
    # Only release the runtime files. Never include dumps or local benchmark output.
    names = [
        "SKILL.md", "LICENSE", "agents/openai.yaml",
        "scripts/install_project.py", "scripts/check_performance.py", "scripts/compare_exports.py",
        "assets/postgresql/up.sql", "assets/postgresql/down.sql",
        "assets/project/budgets.example.json", "assets/project/report.example.json",
        "assets/project/rules.md", "assets/project/db-performance.yml",
    ]
    return [Path(name) for name in names] + [
        Path("references") / (name + ".md") for name in (
            "adv-changes", "adv-diagnostics", "adv-logic", "adv-migrations", "adv-modeling",
            "adv-performance", "adv-scaling", "adv-stores", "project-guard", "teaching", "versions")
    ]


def plan(project, github):
    if not project.is_dir():
        raise ValueError(f"project directory does not exist: {project}")
    files = {SKILL / name: (ROOT / name).read_bytes() for name in skill_files()}
    if github:
        files[Path(".github/workflows/db-performance.yml")] = files[SKILL / "assets/project/db-performance.yml"]
    block = (BEGIN + "\n" + files[SKILL / "assets/project/rules.md"].decode() + END).encode()
    rules = [Path(name) for name in ("AGENTS.md", "CLAUDE.md", "GEMINI.md")]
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
    args = parser.parse_args()
    project = args.project.resolve()
    try:
        changes = plan(project, args.github_actions)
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
