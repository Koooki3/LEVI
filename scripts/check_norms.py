#!/usr/bin/env python3
"""Hold every changed file to LEVI's code and writing norms: nothing may get worse than at the base.

    uv run --no-sync python scripts/check_norms.py [--base REF] [--head REV]

The changed set is the one `ewk.py guard` checks: committed changes since the merge base with the first
resolvable ref of `.ewk.json` "bases" (or --base), uncommitted changes and untracked files; with --head,
the commits from the merge base to REV only. What is compared:
  per function   ruff C901 PLR0911 PLR0912 PLR0915 PLR1702 (the measured value may not grow; a function
                 moved to another changed file keeps its base), parameter defaults (none on a new
                 function; route handlers and main are user-facing), a new docstring (route handlers,
                 Model/Contract schema classes and a module whose __doc__ is its CLI help are exempt)
  per file       mock (unittest.mock, mock, pytest_mock imports, patch/Mock calls, mocker), lambda_default
                 (a default on a lambda), stub in tests (any .setattr/.setitem/.delattr/.delitem call, bare
                 setattr/delattr, assignment to an attribute of an imported module, to sys.modules[...],
                 to X.__dict__[...] or to vars(X)[...])
  added lines    of Markdown with Chinese text: zh_contrast, zh_hedge (not right after `code`)
CI runs the merge base's copy of this file when the base has one, so a branch cannot loosen the rules it
is checked by. Exit 0: nothing got worse; 1: each line names the place, the counter, base -> now and the
fix; 2: the check could not run, for any reason (not a pass).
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
from dataclasses import dataclass, field
from pathlib import Path

RUFF_RULES = ("C901", "PLR0911", "PLR0912", "PLR0915", "PLR1702")
EI_DEFAULT_BASES = [
    "upstream/dev",
    "origin/dev",
    "upstream/main",
    "origin/main",
    "main",
    "master",
]
SKIPPED_PY = (
    ".claude/skills/engineering-workflow/",
    "integrations/recap_value/levi_recap_worker/rlinf/",
    "integrations/recap_value/vendor/",
)
SKIPPED_MD = ("levi/agent/skills/", "levi/knowledge/", *SKIPPED_PY)
DEFS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
ROUTES = frozenset(
    {"get", "post", "put", "patch", "delete", "websocket", "api_route", "route"}
)
MOCK_MODULES = frozenset({"unittest.mock", "mock", "pytest_mock"})
MOCK_CALLS = frozenset(
    {"patch", "Mock", "MagicMock", "AsyncMock", "PropertyMock", "create_autospec"}
)
STUBS = frozenset({"setattr", "setitem", "delattr", "delitem"})
VALUE = re.compile(r"\((\d+) > \d+\)")
CJK = re.compile(r"[一-鿿]")
HEDGE = re.compile(r"不能证明|不能认定|不代表|不等于|不足以判断|不能保证")
CONTRAST = re.compile(
    r"不是[^。；！？\n]{1,40}?而是|是[^。；！？，,\n]{1,40}?[，,]\s*不是|[，,]\s*而不是"
)
LINEAR = "return early or split the function so the control flow stays flat"
FIX = {
    "C901": LINEAR,
    "PLR0911": LINEAR,
    "PLR0912": LINEAR,
    "PLR0915": LINEAR,
    "PLR1702": LINEAR,
    "default": "pass the value explicitly; defaults belong on user-facing interfaces (CLI, HTTP, main)",
    "lambda_default": "pass the value explicitly; defaults belong on user-facing interfaces",
    "docstring": "let names explain the code; a reason the code cannot show goes in a short # comment",
    "mock": "drive the real code: a scratch repository, a temporary directory, a local helper service",
    "stub": "make the state a parameter of the code under test instead of replacing it",
    "zh_contrast": "state what it is; drop the contrast with what it is not",
    "zh_hedge": "state the fact, or the unknown once, without the negative qualifier",
}


class Unavailable(Exception):
    pass


@dataclass
class Def:
    line: int
    end: int
    defaults: int
    doc: int
    values: dict[str, int] = field(default_factory=dict)


@dataclass
class Facts:
    defs: dict[str, Def]
    counts: Counter[str]


def _run(command: list[str], cwd: Path) -> bytes:
    done = subprocess.run(command, cwd=cwd, capture_output=True, check=False)
    if done.returncode != 0:
        detail = (
            done.stderr.decode(errors="replace").strip() or f"exit {done.returncode}"
        )
        raise Unavailable(f"{' '.join(command[:4])}: {detail}")
    return done.stdout


def _git(repo: Path, args: list[str]) -> str:
    return _run(["git", "-C", str(repo), *args], repo).decode(errors="surrogateescape")


def _base(repo: Path, given: str | None, head: str) -> tuple[str, str]:
    conf = repo / ".ewk.json"
    bases = (
        json.loads(conf.read_text(encoding="utf-8")).get("bases", [])
        if conf.exists()
        else []
    )
    for ref in [given] if given else [*bases, *EI_DEFAULT_BASES]:
        try:
            return ref, _git(repo, ["merge-base", ref, head]).strip()
        except Unavailable:
            continue
    raise Unavailable(
        f"no base: {given or ', '.join([*bases, *EI_DEFAULT_BASES])} does not resolve"
    )


def _changed(repo: Path, merge_base: str, head: str | None) -> dict[str, str | None]:
    changed: dict[str, str | None] = {}
    fields = _git(
        repo,
        ["diff", "--name-status", "-M", "-z", merge_base, *([head] if head else [])],
    ).split("\0")
    i = 0
    while i < len(fields) - 1:
        status, step = fields[i][:1], 3 if fields[i][:1] in ("R", "C") else 2
        if status != "D":
            changed[fields[i + step - 1]] = (
                fields[i + 1] if status in ("R", "M", "T") else None
            )
        i += step
    untracked = (
        []
        if head
        else _git(repo, ["ls-files", "--others", "--exclude-standard", "-z"]).split(
            "\0"
        )
    )
    changed |= {p: None for p in untracked if p}
    return changed


def _dotted(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return f"{_dotted(node.value)}.{node.attr}"
    if isinstance(node, ast.Call):
        return _dotted(node.func)
    return ""


def _route(node: ast.AST) -> bool:
    decorators = [_dotted(d) for d in getattr(node, "decorator_list", [])]
    return any(
        d.rpartition(".")[1] == "."
        and d.rpartition(".")[2] in ROUTES
        and not any(w in d.rpartition(".")[0] for w in ("mock", "patch"))
        for d in decorators
    )


def _schema(node: ast.AST) -> bool:
    return any(
        _dotted(b).endswith(("Model", "Contract")) for b in getattr(node, "bases", [])
    )


def _docline(
    node: ast.Module | ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef,
) -> int:
    return (
        node.body[0].lineno if ast.get_docstring(node, clean=False) is not None else 0
    )


def _named(
    node: ast.AST, prefix: str
) -> list[tuple[str, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef]]:
    found = []
    for child in ast.iter_child_nodes(node):
        if isinstance(child, DEFS):
            found += [
                (prefix + child.name, child),
                *_named(child, f"{prefix}{child.name}."),
            ]
    return found


def _def(node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) -> Def:
    end = node.end_lineno or node.lineno
    if isinstance(node, ast.ClassDef):
        return Def(node.lineno, end, 0, 0 if _schema(node) else _docline(node))
    exempt = _route(node) or node.name == "main"
    defaults = (
        0
        if exempt
        else len(node.args.defaults) + sum(d is not None for d in node.args.kw_defaults)
    )
    return Def(node.lineno, end, defaults, 0 if _route(node) else _docline(node))


def _mocks(tree: ast.Module) -> int:
    imports = sum(
        any(a.name in MOCK_MODULES for a in n.names)
        if isinstance(n, (ast.Import, ast.ImportFrom))
        else n.module in MOCK_MODULES
        or any(f"{n.module}.{a.name}" in MOCK_MODULES for a in n.names)
        for n in ast.walk(tree)
        if isinstance(n, (ast.Import, ast.ImportFrom))
    )
    calls = [_dotted(n.func) for n in ast.walk(tree) if isinstance(n, ast.Call)]
    mocked = sum(
        c.startswith("mocker.") or (imports > 0 and c.rpartition(".")[2] in MOCK_CALLS)
        for c in calls
    )
    patched = sum(c.endswith(("patch.object", "patch.dict")) for c in calls)
    params = sum(
        a.arg == "mocker"
        for n in ast.walk(tree)
        if isinstance(n, ast.arguments)
        for a in n.args
    )
    return imports + mocked + patched + params


def _lambda_defaults(tree: ast.Module) -> int:
    return sum(
        len(n.args.defaults) + sum(d is not None for d in n.args.kw_defaults)
        for n in ast.walk(tree)
        if isinstance(n, ast.Lambda)
    )


def _replaces(target: ast.expr, modules: set[str]) -> bool:
    if isinstance(target, ast.Attribute):
        return _dotted(target).partition(".")[0] in modules
    if not isinstance(target, ast.Subscript):
        return False
    held = target.value
    return (
        _dotted(held) == "sys.modules"
        or (isinstance(held, ast.Attribute) and held.attr == "__dict__")
        or (isinstance(held, ast.Call) and _dotted(held.func) == "vars")
    )


def _stubs(tree: ast.Module) -> int:
    funcs = [n.func for n in ast.walk(tree) if isinstance(n, ast.Call)]
    methods = sum(isinstance(f, ast.Attribute) and f.attr in STUBS for f in funcs)
    bare = sum(
        isinstance(f, ast.Name) and f.id in ("setattr", "delattr") for f in funcs
    )
    modules = {
        (a.asname or a.name.partition(".")[0])
        for n in ast.walk(tree)
        if isinstance(n, (ast.Import, ast.ImportFrom))
        for a in n.names
    }
    targets = [
        t for n in ast.walk(tree) if isinstance(n, ast.Assign) for t in n.targets
    ]
    return methods + bare + sum(_replaces(t, modules) for t in targets)


def _test_file(path: str) -> bool:
    name = Path(path).name
    return (
        "tests" in Path(path).parts or name.startswith("test_") or name == "conftest.py"
    )


def _facts(path: str, text: str) -> Facts:
    try:
        tree = ast.parse(text)
    except SyntaxError as e:
        raise Unavailable(f"{path} does not parse: {e}") from e
    module = Def(
        1, len(text.splitlines()), 0, 0 if "__doc__" in text else _docline(tree)
    )
    defs = {"<module>": module, **{qual: _def(node) for qual, node in _named(tree, "")}}
    counts = Counter(
        mock=_mocks(tree),
        lambda_default=_lambda_defaults(tree),
        stub=_stubs(tree) if _test_file(path) else 0,
    )
    return Facts(defs, counts)


def _innermost(defs: dict[str, Def], row: int) -> str:
    inside = [
        (d.line, qual)
        for qual, d in defs.items()
        if qual != "<module>" and d.line <= row <= d.end
    ]
    return max(inside)[1] if inside else "<module>"


def _side(root: Path, files: dict[str, bytes]) -> dict[str, Facts]:
    facts = {}
    for rel, data in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(data)
        facts[rel] = _facts(rel, data.decode("utf-8", errors="replace"))
    if not facts:
        return facts
    command = [
        sys.executable,
        "-m",
        "ruff",
        "check",
        "--isolated",
        "--preview",
        "--ignore-noqa",
        "--no-cache",
    ]
    command += [
        "--exit-zero",
        "--select",
        ",".join(RUFF_RULES),
        "--output-format",
        "json",
        *facts,
    ]
    for item in json.loads(_run(command, root)):
        rel = Path(item["filename"]).resolve().relative_to(root.resolve()).as_posix()
        if item["code"] not in RUFF_RULES:
            continue
        found = VALUE.search(item["message"])
        if not found:
            raise Unavailable(
                f"ruff {item['code']} message has no '(N > M)' value: {item['message']!r}"
            )
        d = facts[rel].defs[_innermost(facts[rel].defs, item["location"]["row"])]
        d.values[item["code"]] = max(d.values.get(item["code"], 0), int(found.group(1)))
    return facts


def _compare(
    path: str, now: Facts, base: Facts | None, moved: dict[str, Def]
) -> list[str]:
    problems = []
    for qual, d in now.defs.items():
        b = (base.defs.get(qual) if base else None) or moved.get(qual)
        for rule, value in sorted(d.values.items()):
            limit = b.values.get(rule) if b else None
            if limit is None or value > limit:
                problems.append(
                    f"{path}:{d.line} {qual}: {rule} {limit or 'in limit'} -> {value}; {FIX[rule]}"
                )
        before = b.defaults if b else 0
        if d.defaults > before:
            problems.append(
                f"{path}:{d.line} {qual}: default {before} -> {d.defaults}; {FIX['default']}"
            )
        if d.doc and not (b and b.doc):
            problems.append(f"{path}:{d.doc} {qual}: new docstring; {FIX['docstring']}")
    for counter, n in sorted(now.counts.items()):
        before = base.counts[counter] if base else 0
        if n > before:
            problems.append(f"{path}: {counter} {before} -> {n}; {FIX[counter]}")
    return problems


def _added(
    repo: Path, merge_base: str, head: str | None, path: str, base: str | None
) -> list[tuple[int, str]]:
    if base is None:
        text = (
            _git(repo, ["show", f"{head}:{path}"])
            if head
            else (repo / path).read_text(encoding="utf-8")
        )
        return list(enumerate(text.splitlines(), 1))
    paths = [path] if base == path else [base, path]
    diff = _git(
        repo,
        [
            "diff",
            "-U0",
            "-M",
            "--no-ext-diff",
            merge_base,
            *([head] if head else []),
            "--",
            *paths,
        ],
    )
    added, line = [], 0
    for row in diff.splitlines():
        hunk = re.match(r"@@ -\S+ \+(\d+)", row)
        line = int(hunk.group(1)) if hunk else line
        if row.startswith("+") and not row.startswith("+++"):
            added.append((line, row[1:]))
            line += 1
    return added


# A hedge is reported only: in the 12-12 replay two of three hits stated a real guarantee limit.
def _writing(path: str, added: list[tuple[int, str]]) -> tuple[list[str], list[str]]:
    problems, notes = [], []
    for line, text in added:
        if not CJK.search(text):
            continue
        contrasts = CONTRAST.finditer(text)
        problems += [
            f"{path}:{line} zh_contrast {m.group(0)!r}; {FIX['zh_contrast']}"
            for m in contrasts
        ]
        hedges = [
            m
            for m in HEDGE.finditer(text)
            if not text[: m.start()].rstrip().endswith("`")
        ]
        notes += [
            f"{path}:{line} zh_hedge {m.group(0)!r}; {FIX['zh_hedge']}" for m in hedges
        ]
    return problems, notes


def _read(repo: Path, rev: str | None, path: str) -> bytes:
    if rev is None:
        return (repo / path).read_bytes()
    return _run(["git", "-C", str(repo), "show", f"{rev}:{path}"], repo)


def _moved(
    py: dict[str, str | None], now: dict[str, Facts], then: dict[str, Facts]
) -> dict[str, Def]:
    left = [
        (q, d)
        for p, b in py.items()
        if b
        for q, d in then[b].defs.items()
        if q != "<module>" and q not in now[p].defs
    ]
    seen = Counter(q for q, _ in left)
    return {q: d for q, d in left if seen[q] == 1}


_NAMING_CODES_LINE = re.compile(r"<!--\s*naming-codes:\s*(.*?)\s*-->")
_NAMING_CJK = re.compile(r"[\u4e00-\u9fff]")
_NAMING_INLINE = re.compile(r"`[^`\n]*`")
_NAMING_FENCE = re.compile(r"^\s*(```|~~~)")


def _naming_file(repo: Path, head: str | None) -> Path | None:
    common = _git(repo, ["rev-parse", "--path-format=absolute", "--git-common-dir"]).strip()
    if not common:
        return None
    main_top = Path(common).parent
    naming = main_top / "lab" / "levi-hub" / "NAMING.md"
    if not naming.is_file():
        return None
    # Reject branch-injected lab/levi-hub/NAMING.md tracked in git index or target revision (R19 isolation).
    if _git(repo, ["ls-files", "--", "lab/levi-hub/NAMING.md"]).strip():
        return None
    if head and _git(repo, ["ls-tree", "--name-only", head, "--", "lab/levi-hub/NAMING.md"]).strip():
        return None
    return naming


def _load_naming_codes(naming: Path) -> tuple[list[str], dict[str, str]]:
    text = naming.read_text(encoding="utf-8")
    m = _NAMING_CODES_LINE.search(text)
    if not m:
        raise ValueError(f"{naming} has no `<!-- naming-codes: ... -->` line")
    codes = m.group(1).split()
    names: dict[str, str] = {}
    for line in text.splitlines():
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 2:
            continue
        for code in codes:
            if re.search(r"(?<![A-Za-z0-9_-])" + re.escape(code) + r"(?![A-Za-z0-9_-])", cells[0]):
                names.setdefault(code, cells[1])
    return codes, names


def _naming_in_fence(lines: list[str]) -> list[bool]:
    state, flags = False, []
    for line in lines:
        if _NAMING_FENCE.match(line):
            state = not state
            flags.append(True)
        else:
            flags.append(state)
    return flags


def _naming_problems(
    repo: Path, head: str | None, added_md: dict[str, list[tuple[int, str]]]
) -> list[str]:
    if not added_md:
        return []
    naming = _naming_file(repo, head)
    if naming is None:
        return []
    codes, names = _load_naming_codes(naming)
    problems = []
    for path, rows in sorted(added_md.items()):
        if Path(path).name == "NAMING.md":
            continue
        lines = _read(repo, head, path).decode("utf-8", errors="replace").splitlines()
        fenced = _naming_in_fence(lines)
        for num, _text in rows:
            if num > len(lines) or fenced[num - 1] or not _NAMING_CJK.search(lines[num - 1]):
                continue
            plain = _NAMING_INLINE.sub("", lines[num - 1])
            for code in codes:
                if re.search(r"(?<![A-Za-z0-9_-])" + re.escape(code) + r"(?![A-Za-z0-9_-])", plain):
                    official = names.get(code, "see NAMING.md")
                    problems.append(
                        f"{path}:{num}: internal code {code}; write the official name: {official} (NAMING.md)"
                    )
    return problems

def check(
    repo: Path, merge_base: str, head: str | None
) -> tuple[int, list[str], list[str]]:
    changed = _changed(repo, merge_base, head)
    present = {p: b for p, b in changed.items() if head or (repo / p).is_file()}
    py = {
        p: b
        for p, b in present.items()
        if p.endswith(".py") and not p.startswith(SKIPPED_PY)
    }
    md = {
        p: b
        for p, b in present.items()
        if p.endswith(".md") and not p.startswith(SKIPPED_MD)
    }
    scratch = repo / ".state" / "tmp"
    scratch.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=scratch, prefix="check-norms-") as tmp:
        now = _side(Path(tmp) / "now", {p: _read(repo, head, p) for p in py})
        then = _side(
            Path(tmp) / "base",
            {b: _read(repo, merge_base, b) for b in py.values() if b},
        )
    moved = _moved(py, now, then)
    problems = [
        x
        for p, b in sorted(py.items())
        for x in _compare(p, now[p], then.get(b or ""), moved)
    ]
    notes = []
    added_md = {}
    for p, b in sorted(md.items()):
        rows = _added(repo, merge_base, head, p, b)
        added_md[p] = rows
        found, noted = _writing(p, rows)
        problems += found
        notes += noted
    problems += _naming_problems(repo, head, added_md)
    return len(py) + len(md), problems, notes


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument(
        "--base",
        help="ref to compare with (default: the first of .ewk.json bases that resolves)",
    )
    ap.add_argument(
        "--head",
        help="check the commits up to this revision instead of the working tree",
    )
    ap.add_argument(
        "--repo",
        type=Path,
        default=Path.cwd(),
        help="repository to check (default: the current one)",
    )
    a = ap.parse_args(argv)
    try:
        repo = Path(_git(a.repo, ["rev-parse", "--show-toplevel"]).strip())
        ref, merge_base = _base(repo, a.base, a.head or "HEAD")
        checked, problems, notes = check(repo, merge_base, a.head)
    except Unavailable as e:
        print(f"check_norms: cannot run ({e}); not a pass")
        return 2
    except Exception as e:  # noqa: BLE001 - an unexpected error is not a pass either
        print(f"check_norms: cannot run ({type(e).__name__}: {e}); not a pass")
        return 2
    for p in problems:
        print(p)
    for n in notes:
        print(f"note: {n}")
    print(
        f"check_norms: {'FAIL' if problems else 'OK'} ({ref} {merge_base[:8]}, {checked} changed files)"
    )
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
