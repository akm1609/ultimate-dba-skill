#!/usr/bin/env python3
"""Build native and plain-text editions using only the Python standard library."""

import posixpath
import re
import sys
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.install_project import skill_files


def build(output):
    files = {p.as_posix(): (ROOT / p).read_bytes() for p in skill_files()}
    instructions = files["SKILL.md"].decode().split("\n---\n", 1)[1].strip()

    def for_chat(path, text):
        def link(match):
            label, target = match.groups()
            if target.startswith("https://"):
                return match.group()
            name = posixpath.normpath(posixpath.join(posixpath.dirname(path), target))
            if name not in files:
                raise ValueError(f"Broken reference in {path}: {target}")
            return f"{label} ({name})"
        return re.sub(r"\[([^\]]+)\]\(([^)]+)\)", link, text)

    instructions = for_chat("SKILL.md", instructions)
    sections = []
    for name, raw in files.items():
        if name in ("SKILL.md", "agents/openai.yaml"):
            continue
        content = raw.decode()
        if name.endswith(".md"):
            content = for_chat(name, content)
        sections.append(f"# {name}\n\n{content.rstrip()}\n")

    output.mkdir(parents=True, exist_ok=True)
    (output / "instructions.txt").write_text(instructions + "\n", encoding="utf-8")
    (output / "knowledge.txt").write_text("\n".join(sections), encoding="utf-8")
    with ZipFile(output / "dba.zip", "w") as archive:
        for name, raw in files.items():
            entry = ZipInfo("dba/" + name)
            entry.external_attr = 0o100644 << 16
            archive.writestr(entry, raw, compress_type=ZIP_DEFLATED)


if __name__ == "__main__":
    build(ROOT / "dist")
    print("Built dist/dba.zip, dist/instructions.txt and dist/knowledge.txt")
