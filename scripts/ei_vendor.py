#!/usr/bin/env python3
"""Update the vendored Engineering-Infrastructure skill (standard library only).

    python3 scripts/ei_vendor.py update --from <clean Engineering-Infrastructure checkout>

Copies ``engineering-workflow-kit/engineering-workflow`` and the root ``LICENSE`` of the checkout into
``.claude/skills/engineering-workflow/`` unchanged and rewrites its ``ORIGIN.json`` (commit and sha256 of every
file). ``scripts/check_skills.py`` then refuses any local edit that does not come through this command.
The checkout must be clean: the recorded commit has to describe the copied bytes.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEST = ROOT / ".claude" / "skills" / "engineering-workflow"
UPSTREAM_DIR = "engineering-workflow-kit/engineering-workflow"
REPOSITORY = "https://github.com/Koooki3/Engineering-Infrastructure"


def _git(src: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(src), *args], check=True, capture_output=True, text=True).stdout.strip()


def update(src: Path, dest: Path = DEST) -> dict:
    if _git(src, "status", "--porcelain"):
        raise SystemExit(f"{src}: checkout has uncommitted changes; the recorded commit would not match the bytes")
    commit = _git(src, "rev-parse", "HEAD")
    old = json.loads((dest / "ORIGIN.json").read_text(encoding="utf-8")) if (dest / "ORIGIN.json").exists() else {}
    kept_skill = (dest / "SKILL.md").read_bytes() if (dest / "SKILL.md").is_file() else None
    if dest.exists():
        shutil.rmtree(dest)
    (dest / "scripts").mkdir(parents=True, exist_ok=True)
    for script in sorted((src / UPSTREAM_DIR / "scripts").glob("*.py")):
        shutil.copy2(script, dest / "scripts" / script.name)
    if kept_skill is not None:
        (dest / "SKILL.md").write_bytes(kept_skill)
    else:
        shutil.copy2(src / UPSTREAM_DIR / "SKILL.md", dest / "SKILL.md")
    shutil.copy2(src / "LICENSE", dest / "LICENSE")
    files = {
        p.relative_to(dest).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(dest.rglob("*"))
        if p.is_file() and p.name != "ORIGIN.json"
    }
    origin = {k: v for k, v in old.items() if k not in ("upstream", "files")}
    origin.setdefault("name", "engineering-workflow")
    origin["upstream"] = {
        "repository": REPOSITORY,
        "path": UPSTREAM_DIR,
        "commit": commit,
        "license": "Apache-2.0 (LICENSE copied from the repository root)",
    }
    origin["files"] = files
    (dest / "ORIGIN.json").write_text(json.dumps(origin, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return origin


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    up = sub.add_parser("update", help="re-vendor from a clean checkout")
    up.add_argument("--from", dest="src", type=Path, required=True)
    a = ap.parse_args(argv)
    origin = update(a.src.resolve())
    print(f"vendored {len(origin['files'])} files at {origin['upstream']['commit']}; "
          "rerun the upstream suites at that commit and record the result in ORIGIN.json validation")
    return 0


if __name__ == "__main__":
    sys.exit(main())
