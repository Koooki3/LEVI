#!/usr/bin/env python3
"""Hold every changed file to LEVI's code and writing norms: no counter may grow against the base.

    uv run --no-sync python scripts/check_norms.py [--base REF]

The changed set is the one `ewk.py guard` checks: committed changes since the merge base with the first
resolvable ref of `.ewk.json` "bases" (or --base), uncommitted changes and untracked files. A new file
starts from zero; an existing file may keep what it had and may not add more. Counters:
  Python   C901 PLR0911 PLR0912 PLR0915 PLR1702 RET505 SIM102 ERA001 (ruff), mock (unittest.mock,
           mock, pytest_mock, a mocker parameter), monkeypatch (setattr, setitem, delattr, delitem),
           docstring (function and class), private_default (a default on a _private function)
  Markdown zh_hedge and zh_contrast, in lines with Chinese text
Vendored code and model prompt files are not checked. Exit 0: no counter grew; 1: a counter grew (each
line names the file, the counter, base -> now, where, and the fix); 2: the check could not run.
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

RUFF_RULES = (
    "C901",
    "PLR0911",
    "PLR0912",
    "PLR0915",
    "PLR1702",
    "RET505",
    "SIM102",
    "ERA001",
)
EI_DEFAULT_BASES = [
    "upstream/dev",
    "origin/dev",
    "upstream/main",
    "origin/main",
    "main",
    "master",
]
SKIPPED = (
    ".claude/skills/engineering-workflow/",
    "levi/agent/skills/",
    "levi/knowledge/",
)
MOCK_MODULES = ("unittest.mock", "mock", "pytest_mock")
STUBS = ("setattr", "setitem", "delattr", "delitem")
CJK = re.compile(r"[一-鿿]")
ZH = {
    "zh_hedge": re.compile(r"不能证明|不能认定|不代表|不等于|不足以判断|不能保证"),
    "zh_contrast": re.compile(
        r"不是[^。；！？\n]{1,40}?而是|是[^。；！？，,\n]{1,40}?[，,]\s*不是|[，,]\s*而不是"
    ),
}
LINEAR = "return early or split the function so the control flow stays flat"
FIX = {
    "C901": LINEAR,
    "PLR0911": LINEAR,
    "PLR0912": LINEAR,
    "PLR0915": LINEAR,
    "PLR1702": LINEAR,
    "RET505": "drop the else after return",
    "SIM102": "merge the nested if conditions",
    "ERA001": "delete the commented-out code (git keeps it)",
    "mock": "drive the real code: a scratch git repository, a temporary directory, a local helper service",
    "monkeypatch": "pass the state as a parameter or through the interface (CLI option, environment); "
    "monkeypatch.setenv and chdir stay allowed",
    "docstring": "let names explain the code; keep a short comment only for a reason the code cannot show",
    "private_default": "pass the value explicitly; defaults belong on user-facing interfaces",
    "zh_hedge": "state the fact, or the unknown once, without the negative qualifier",
    "zh_contrast": "state what it is; drop the contrast with what it is not",
}


class Unavailable(Exception):
    pass


def _blob(repo: Path, args: list[str]) -> bytes:
    done = subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, check=False
    )
    if done.returncode != 0:
        raise Unavailable(
            f"git {' '.join(args)}: {done.stderr.decode(errors='replace').strip()}"
        )
    return done.stdout


def _git(repo: Path, args: list[str]) -> str:
    return _blob(repo, args).decode(errors="surrogateescape")


def _base(repo: Path, given: str | None) -> tuple[str, str]:
    conf = repo / ".ewk.json"
    bases = (
        json.loads(conf.read_text(encoding="utf-8")).get("bases", [])
        if conf.exists()
        else []
    )
    for ref in [given] if given else [*bases, *EI_DEFAULT_BASES]:
        try:
            return ref, _git(repo, ["merge-base", ref, "HEAD"]).strip()
        except Unavailable:
            continue
    raise Unavailable(
        f"no base: {given or 'none of ' + ', '.join([*bases, *EI_DEFAULT_BASES])} resolves"
    )


def _changed(repo: Path, merge_base: str) -> dict[str, str | None]:
    changed: dict[str, str | None] = {}
    fields = _git(repo, ["diff", "--name-status", "-M", "-z", merge_base]).split("\0")
    i = 0
    while i < len(fields) - 1:
        status = fields[i]
        if status[0] in "RC":
            changed[fields[i + 2]] = fields[i + 1] if status[0] == "R" else None
            i += 3
            continue
        if status[0] != "D":
            changed[fields[i + 1]] = fields[i + 1] if status[0] != "A" else None
        i += 2
    for path in _git(repo, ["ls-files", "--others", "--exclude-standard", "-z"]).split(
        "\0"
    ):
        if path:
            changed[path] = None
    return {
        p: b
        for p, b in changed.items()
        if not p.startswith(SKIPPED) and "/vendor/" not in f"/{p}"
    }


def _ruff(root: Path, paths: list[str]) -> dict[str, list[tuple[str, int]]]:
    found: dict[str, list[tuple[str, int]]] = {p: [] for p in paths}
    if not paths:
        return found
    command = [
        sys.executable,
        "-m",
        "ruff",
        "check",
        "--isolated",
        "--preview",
        "--no-cache",
        "--exit-zero",
    ]
    command += ["--select", ",".join(RUFF_RULES), "--output-format", "json", *paths]
    done = subprocess.run(command, cwd=root, capture_output=True, check=False)
    if done.returncode != 0:
        raise Unavailable(
            f"ruff: {done.stderr.decode(errors='replace').strip() or 'not installed'}"
        )
    for item in json.loads(done.stdout):
        rel = Path(item["filename"]).resolve().relative_to(root.resolve()).as_posix()
        if item["code"] in RUFF_RULES:
            found[rel].append((item["code"], item["location"]["row"]))
    return found


def _private(node: ast.AST) -> bool:
    name = getattr(node, "name", "")
    return name.startswith("_") and not (name.startswith("__") and name.endswith("__"))


def _python(text: str) -> list[tuple[str, int]]:
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return []
    found = []
    for node in ast.walk(tree):
        line = getattr(node, "lineno", 0)
        if isinstance(node, ast.Import):
            found += [("mock", line) for a in node.names if a.name in MOCK_MODULES]
        if isinstance(node, ast.ImportFrom):
            names = [f"{node.module}.{a.name}" for a in node.names] + [
                node.module or ""
            ]
            found += [("mock", line)] if any(n in MOCK_MODULES for n in names) else []
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in STUBS
        ):
            target = node.func.value
            found += (
                [("monkeypatch", line)]
                if isinstance(target, ast.Name) and target.id == "monkeypatch"
                else []
            )
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        found += (
            [("docstring", node.body[0].lineno)]
            if ast.get_docstring(node, clean=False) is not None
            else []
        )
        if isinstance(node, ast.ClassDef):
            continue
        params = [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs]
        found += [("mock", line) for p in params if p.arg == "mocker"]
        defaults = len(node.args.defaults) + sum(
            d is not None for d in node.args.kw_defaults
        )
        found += [("private_default", line)] * defaults if _private(node) else []
    return found


def _markdown(text: str) -> list[tuple[str, int]]:
    found = []
    for line, content in enumerate(text.splitlines(), 1):
        if not CJK.search(content):
            continue
        for counter, rx in ZH.items():
            found += [(counter, line)] * len(rx.findall(content))
    return found


def _counts(root: Path, paths: list[str]) -> dict[str, list[tuple[str, int]]]:
    found = _ruff(root, [p for p in paths if p.endswith(".py")])
    for p in paths:
        text = (root / p).read_text(encoding="utf-8", errors="replace")
        found[p] = found.get(p, []) + (
            _python(text) if p.endswith(".py") else _markdown(text)
        )
    return found


def check(repo: Path, given: str | None) -> tuple[str, list[str]]:
    ref, merge_base = _base(repo, given)
    changed = {
        p: b
        for p, b in _changed(repo, merge_base).items()
        if p.endswith((".py", ".md"))
    }
    now = _counts(repo, [p for p in changed if (repo / p).is_file()])
    with tempfile.TemporaryDirectory(prefix="check-norms-") as scratch:
        root = Path(scratch)
        for base_path in filter(None, changed.values()):
            (root / base_path).parent.mkdir(parents=True, exist_ok=True)
            (root / base_path).write_bytes(
                _blob(repo, ["show", f"{merge_base}:{base_path}"])
            )
        then = _counts(root, sorted(filter(None, changed.values())))
    problems = []
    for path, found in sorted(now.items()):
        before = Counter(c for c, _ in then.get(changed[path] or "", []))
        for counter, n in sorted(Counter(c for c, _ in found).items()):
            if n <= before[counter]:
                continue
            lines = ", ".join(str(line) for c, line in sorted(found) if c == counter)
            problems.append(
                f"{path}: {counter} {before[counter]} -> {n} (lines {lines}); {FIX[counter]}"
            )
    return f"{ref} {merge_base[:8]}, {len(now)} changed files", problems


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument(
        "--base",
        help="ref to compare with (default: the first of .ewk.json bases that resolves)",
    )
    ap.add_argument(
        "--repo",
        type=Path,
        default=Path.cwd(),
        help="repository to check (default: the current one)",
    )
    a = ap.parse_args(argv)
    try:
        root = Path(_git(a.repo, ["rev-parse", "--show-toplevel"]).strip())
        scope, problems = check(root, a.base)
    except Unavailable as e:
        print(f"check_norms: cannot run ({e}); not a pass")
        return 2
    for p in problems:
        print(p)
    print(f"check_norms: {'FAIL' if problems else 'OK'} ({scope})")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
