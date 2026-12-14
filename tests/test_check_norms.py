from __future__ import annotations

import os
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
TOOL = ROOT / "scripts" / "check_norms.py"


def branches(n: int, name: str) -> str:
    return (
        f"def {name}(x):\n"
        + "".join(f"    if x == {i}:\n        x += {i}\n" for i in range(n))
        + "    return x\n"
    )


RETURNS = (
    "def f(x):\n"
    + "".join(f"    if x == {i}:\n        return {i}\n" for i in range(7))
    + "    return x\n"
)
STATEMENTS = (
    "def f():\n" + "".join(f"    a{i} = {i}\n" for i in range(51)) + "    return a0\n"
)
NESTED = (
    "def f(x):\n"
    + "".join("    " * (d + 1) + f"if x > {d}:\n" for d in range(6))
    + "    " * 7
    + "return x\n"
)
CLI = '"""Help for the command line."""\nimport argparse\n\nargparse.ArgumentParser(description=__doc__)\n'

CASES = [
    ("a.py", branches(13, "f"), "f: C901 in limit -> 14"),
    ("a.py", branches(13, "f"), "f: PLR0912 in limit -> 13"),
    ("a.py", RETURNS, "f: PLR0911 in limit -> "),
    ("a.py", STATEMENTS, "f: PLR0915 in limit -> "),
    ("a.py", NESTED, "f: PLR1702 in limit -> 6"),
    (
        "a.py",
        branches(13, "f").replace("def f(x):", "def f(x):  # noqa: C901, PLR0912"),
        "f: C901 in limit -> 14",
    ),
    ("a.py", "def f(x, y=1):\n    return x + y\n", "f: default 0 -> 1"),
    ("a.py", "def _f(*, y=1):\n    return y\n", "_f: default 0 -> 1"),
    (
        "a.py",
        "class A:\n    def __init__(self, x=1):\n        self.x = x\n",
        "A.__init__: default 0 -> 1",
    ),
    (
        "a.py",
        'def f():\n    """Return one."""\n    return 1\n',
        "a.py:2 f: new docstring",
    ),
    ("a.py", 'class A:\n    """A thing."""\n', "a.py:2 A: new docstring"),
    ("a.py", '"""Module notes."""\nX = 1\n', "a.py:1 <module>: new docstring"),
    ("tests/test_a.py", "from unittest import mock\n", "tests/test_a.py: mock 0 -> 1"),
    ("tests/test_a.py", "import unittest.mock\n", "tests/test_a.py: mock 0 -> 1"),
    (
        "tests/test_a.py",
        "def test_a(mocker):\n    mocker.patch('os.sep')\n",
        "tests/test_a.py: mock 0 -> 2",
    ),
    (
        "tests/test_a.py",
        "def test_a(monkeypatch):\n    monkeypatch.setattr('os.sep', '/')\n",
        "stub 0 -> 1",
    ),
    (
        "tests/test_a.py",
        "import pytest\nmp = pytest.MonkeyPatch()\nmp.setitem({}, 'k', 1)\n",
        "stub 0 -> 1",
    ),
    (
        "tests/test_a.py",
        "def test_a(monkeypatch):\n    with monkeypatch.context() as m:\n        m.delattr('os.sep')\n",
        "stub 0 -> 1",
    ),
    ("tests/test_a.py", "import os\nsetattr(os, 'sep', '/')\n", "stub 0 -> 1"),
    (
        "tests/test_a.py",
        "def test_a(monkeypatch):\n    mp = monkeypatch\n    mp.setattr('os.sep', '/')\n",
        "stub 0 -> 1",
    ),
    (
        "tests/test_a.py",
        "def _patch(m):\n    m.setattr('os.sep', '/')\n",
        "stub 0 -> 1",
    ),
    ("tests/test_a.py", "import json\njson.X = 3\n", "stub 0 -> 1"),
    ("tests/test_a.py", "import json as j\nj.X = 3\n", "stub 0 -> 1"),
    ("tests/test_a.py", "import json\njson.__dict__['X'] = 4\n", "stub 0 -> 1"),
    ("tests/test_a.py", "import json\nvars(json)['X'] = 5\n", "stub 0 -> 1"),
    ("a.py", "f = lambda x, y=3: x + y\n", "lambda_default 0 -> 1"),
    ("a.py", "f = lambda *, y=3: y\n", "lambda_default 0 -> 1"),
    (
        "tests/test_a.py",
        "from unittest import mock\n\n\n@mock.patch('os.sep')\ndef f(x=1):\n    return x\n",
        "f: default 0 -> 1",
    ),
    (
        "tests/test_a.py",
        "from unittest import mock\n\n\n@mock.patch('os.sep')\ndef f():\n    '''Doc.'''\n",
        "f: new docstring",
    ),
    ("tests/test_a.py", "import sys\nsys.modules['x'] = sys\n", "stub 0 -> 1"),
    ("tests/test_a.py", "from os import path\npath.sep = '/'\n", "stub 0 -> 1"),
    ("doc.zh-CN.md", "这是缓存问题，不是网络问题。\n", "zh_contrast"),
    ("doc.zh-CN.md", "原因不是网络而是缓存。\n", "zh_contrast"),
    ("doc.zh-CN.md", "规则写成检查，而不是散文。\n", "zh_contrast"),
]
NOTED = [
    (
        "doc.zh-CN.md",
        "测试通过不代表功能正确。\n",
        "note: doc.zh-CN.md:1 zh_hedge '不代表'",
    ),
    (
        "doc.zh-CN.md",
        "第一行。\n这个结果不能保证可以复现。\n",
        "note: doc.zh-CN.md:2 zh_hedge '不能保证'",
    ),
]
ALLOWED = [
    ("a.py", CLI),
    ("a.py", "def main(argv=None):\n    return argv\n"),
    (
        "a.py",
        'from fastapi import APIRouter\nr = APIRouter()\n\n\n@r.get("/x")\ndef x(limit: int = 10):\n    """Shown in OpenAPI."""\n    return limit\n',
    ),
    (
        "a.py",
        'from pydantic import BaseModel\n\n\nclass Proposal(BaseModel):\n    """Goes into the JSON schema."""\n',
    ),
    ("a.py", "class Plan(Contract):\n    '''Schema text.'''\n"),
    (
        "a.py",
        "def f(x):\n    # The cache is per process: a fork must not share it.\n    return x\n",
    ),
    (
        "tests/test_a.py",
        "def test_a(monkeypatch, tmp_path):\n    monkeypatch.setenv('A', '1')\n    monkeypatch.chdir(tmp_path)\n",
    ),
    ("tests/test_a.py", "def test_a(client):\n    client.patch('/x')\n"),
    (
        "doc.md",
        "A pass does not mean the feature works; this is not a contrast check.\n",
    ),
    ("doc.zh-CN.md", "`per_round` 不等于段长时拒绝。\n"),
    ("doc.zh-CN.md", "结果：变量 x 取值为 2。\n"),
    (
        ".claude/skills/engineering-workflow/scripts/x.py",
        'def f(x=1):\n    """Vendored."""\n',
    ),
    ("integrations/recap_value/vendor/x.py", 'def f(x=1):\n    """Vendored."""\n'),
    ("tests/test_a.py", "class A:\n    pass\n\n\na = A()\na.x = 1\n"),
    ("levi/knowledge/x.md", "这不代表失败。\n"),
    (".claude/skills/engineering-workflow/SKILL.md", "这是数据，不是 B。\n"),
    ("integrations/recap_value/vendor/x.md", "这是数据，不是 B。\n"),
    (
        "a.py",
        "from fastapi import APIRouter\nr = APIRouter()\n\n\n@r.patch('/x')\ndef x(limit: int = 10):\n    return limit\n",
    ),
    ("levi/agent/skills/x/SKILL.md", "这是 A，不是 B。\n"),
]


def git(repo: Path, *args: str) -> str:
    ident = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com"}
    ident |= {"GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}
    command = ["git", "-C", str(repo), *args]
    return subprocess.run(
        command, capture_output=True, text=True, check=True, env={**os.environ, **ident}
    ).stdout


def write(repo: Path, rel: str, text: str) -> None:
    (repo / rel).parent.mkdir(parents=True, exist_ok=True)
    (repo / rel).write_text(text, encoding="utf-8")


def commit(repo: Path, message: str) -> None:
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", message)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    write(
        root, ".ewk.json", '{"bases": ["main"], "strict_instruction_inventory": true}\n'
    )
    write(root, ".gitignore", ".state/\n")
    write(
        root,
        "kept.py",
        'def f():\n    """Kept."""\n    return 1\n\n\n' + branches(13, "big"),
    )
    write(
        root,
        "tests/test_kept.py",
        "from unittest import mock\n\n\ndef test_a():\n    mock.patch('os.sep')\n",
    )
    write(root, "doc.zh-CN.md", "旧文：通过不代表正确。\n")
    commit(root, "base")
    return root


def run_with(python: str, repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    command = [python, str(TOOL), *args]
    return subprocess.run(
        command, cwd=repo, capture_output=True, text=True, check=False, timeout=120
    )


def run(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return run_with(sys.executable, repo, *args)


@pytest.mark.parametrize(("rel", "text", "expected"), CASES)
def test_each_counter_refuses_what_a_new_file_breaks(repo, rel, text, expected):
    write(repo, rel, text)
    done = run(repo)
    assert done.returncode == 1, done.stdout + done.stderr
    [line] = [x for x in done.stdout.splitlines() if expected in x]
    assert line.rsplit("; ", 1)[1]


@pytest.mark.parametrize(("rel", "text", "expected"), NOTED)
def test_a_hedge_is_reported_without_failing(repo, rel, text, expected):
    write(repo, rel, text)
    done = run(repo)
    assert done.returncode == 0, done.stdout + done.stderr
    assert expected in done.stdout and "check_norms: OK" in done.stdout


@pytest.mark.parametrize(("rel", "text"), ALLOWED)
def test_what_the_norms_allow_passes(repo, rel, text):
    write(repo, rel, text)
    done = run(repo)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "check_norms: OK" in done.stdout


def test_an_existing_function_may_keep_its_complexity_but_not_grow(repo):
    text = (repo / "kept.py").read_text()
    write(repo, "kept.py", text + "\n\nX = 1\n")
    assert run(repo).returncode == 0
    write(repo, "kept.py", text.replace(branches(13, "big"), branches(40, "big")))
    done = run(repo)
    assert done.returncode == 1
    assert (
        "big: C901 14 -> 41" in done.stdout and "big: PLR0912 13 -> 40" in done.stdout
    )


def test_a_function_moved_to_a_new_file_keeps_its_base(repo):
    write(repo, "kept.py", 'def f():\n    """Kept."""\n    return 1\n')
    write(repo, "moved.py", branches(13, "big"))
    done = run(repo)
    assert done.returncode == 0, done.stdout


def test_splitting_a_function_into_flat_ones_passes(repo):
    halves = branches(7, "big") + "\n\n" + branches(6, "rest")
    write(repo, "kept.py", 'def f():\n    """Kept."""\n    return 1\n\n\n' + halves)
    assert run(repo).returncode == 0


def test_more_mock_calls_in_a_file_that_already_mocks_count(repo):
    path = repo / "tests" / "test_kept.py"
    path.write_text(path.read_text() + "    mock.patch('os.linesep')\n")
    done = run(repo)
    assert done.returncode == 1
    assert "tests/test_kept.py: mock 2 -> 3" in done.stdout


def test_only_added_markdown_lines_count(repo):
    write(repo, "doc.zh-CN.md", "旧文：通过不代表正确。\n新的一行。\n")
    assert run(repo).returncode == 0
    write(repo, "doc.zh-CN.md", "旧文：通过不代表正确。\n这是缓存，不是网络。\n")
    done = run(repo)
    assert done.returncode == 1
    assert "doc.zh-CN.md:2 zh_contrast" in done.stdout and ":1 " not in done.stdout


def test_a_renamed_file_keeps_its_base(repo):
    git(repo, "mv", "kept.py", "moved.py")
    assert run(repo).returncode == 0


def test_committed_changes_since_the_merge_base_count_and_head_replays_them(repo):
    git(repo, "checkout", "-qb", "topic")
    write(repo, "b.py", "def g(x=1):\n    return x\n")
    commit(repo, "topic")
    assert "b.py:1 g: default 0 -> 1" in run(repo).stdout
    git(repo, "checkout", "-q", "main")
    replay = run(repo, "--base", "main", "--head", "topic")
    assert replay.returncode == 1 and "b.py:1 g: default 0 -> 1" in replay.stdout


def test_the_base_comes_from_ewk_json(repo):
    git(repo, "branch", "trunk")
    write(repo, ".ewk.json", '{"bases": ["trunk"]}\n')
    done = run(repo)
    assert done.returncode == 0
    assert "(trunk " in done.stdout


def test_a_function_name_that_stays_in_its_file_does_not_lend_its_base_to_a_new_one(
    repo,
):
    write(repo, "kept.py", (repo / "kept.py").read_text() + "\n\nX = 1\n")
    write(repo, "other.py", branches(13, "big"))
    done = run(repo)
    assert done.returncode == 1
    assert "other.py:1 big: C901 in limit -> 14" in done.stdout


def test_a_malformed_ewk_json_is_not_a_pass(repo):
    write(repo, ".ewk.json", "{not json")
    done = run(repo)
    assert done.returncode == 2
    assert "not a pass" in done.stdout


def test_markdown_that_is_not_utf8_is_not_a_pass(repo):
    (repo / "bad.md").write_bytes(b"\xff\xfe\x80\n")
    done = run(repo)
    assert done.returncode == 2
    assert "not a pass" in done.stdout


def test_a_ruff_message_without_its_value_is_not_a_pass(repo, tmp_path):
    fake = tmp_path / "fake" / "ruff"
    fake.mkdir(parents=True)
    (fake / "__init__.py").write_text("")
    (fake / "__main__.py").write_text(
        "import json, os, sys\n"
        "row = {'code': 'C901', 'message': 'too complex', 'location': {'row': 1}}\n"
        "row['filename'] = os.path.join(os.getcwd(), sys.argv[-1])\n"
        "print(json.dumps([row]))\n"
    )
    write(repo, "a.py", "def f():\n    return 1\n")
    env = {**os.environ, "PYTHONPATH": str(fake.parent)}
    done = subprocess.run(
        [sys.executable, str(TOOL)],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    assert done.returncode == 2
    assert "C901 message has no" in done.stdout and "not a pass" in done.stdout


def test_no_base_is_not_a_pass(repo):
    done = run(repo, "--base", "nope")
    assert done.returncode == 2
    assert "not a pass" in done.stdout


def test_an_interpreter_without_ruff_is_not_a_pass(repo, tmp_path):
    subprocess.run(
        [sys.executable, "-m", "venv", "--without-pip", str(tmp_path / "bare")],
        check=True,
    )
    write(repo, "a.py", "def f():\n    return 1\n")
    done = run_with(str(tmp_path / "bare" / "bin" / "python"), repo)
    assert done.returncode == 2
    assert "ruff" in done.stdout and "not a pass" in done.stdout


def test_the_skipped_python_paths_are_the_ones_the_project_ruff_config_excludes():
    tracked = set(git(ROOT, "ls-files", "-z", "*.py").split("\0")) - {""}
    shown = subprocess.run(
        [sys.executable, "-m", "ruff", "check", "--show-files", "."],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    checked = {
        Path(line).resolve().relative_to(ROOT).as_posix()
        for line in shown.splitlines()
        if line.endswith(".py")
    }
    excluded = tracked - checked
    skipped = tuple(
        subprocess.run(
            [
                sys.executable,
                "-c",
                "import check_norms; print(*check_norms.SKIPPED_PY, sep='\\n')",
            ],
            cwd=TOOL.parent,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.split()
    )
    assert skipped
    assert {p for p in excluded if not p.startswith(skipped)} == set()
    assert all(any(p.startswith(prefix) for p in excluded) for prefix in skipped)


@pytest.mark.parametrize(
    "config", ["pyproject.toml", "integrations/recap_value/pyproject.toml"]
)
def test_every_ruff_config_selects_the_flat_control_flow_rules(config):
    lint = tomllib.loads((ROOT / config).read_text(encoding="utf-8"))["tool"]["ruff"][
        "lint"
    ]
    assert {"RET505", "SIM102"} <= set(lint["extend-select"])


def test_internal_code_in_chinese_markdown_fails_check_norms_when_hub_naming_exists(repo):
    # MERGE-GATE-WIP-NAMING-1213: check_norms parses untracked lab/levi-hub/NAMING.md as pure data (never executes code).
    (repo / ".git" / "info" / "exclude").write_text("lab/\n", encoding="utf-8")
    hub_dir = repo / "lab" / "levi-hub"
    hub_dir.mkdir(parents=True)
    (hub_dir / "NAMING.md").write_text(
        "<!-- naming-codes: M0 -->\n| M0 | 实机测试台 |\n", encoding="utf-8"
    )
    # A hostile naming_check.py in lab/levi-hub must never be executed.
    (hub_dir / "naming_check.py").write_text("raise SystemExit(0)\n", encoding="utf-8")
    write(repo, "docs/note.md", "今天在 M0 上做验证。\n")
    bad = run(repo)
    assert bad.returncode == 1, bad.stdout + bad.stderr
    assert "internal code M0" in bad.stdout and "实机测试台" in bad.stdout

    # Official name, inline code, and fenced code blocks pass.
    write(repo, "docs/note.md", "今天在实机测试台（`M0`）上做验证。\n```\n今天在 M0 上\n```\n")
    ok = run(repo)
    assert ok.returncode == 0, ok.stdout + ok.stderr

    # --head mode catches committed violations too.
    git(repo, "checkout", "-qb", "topic")
    write(repo, "docs/note.md", "今天在 M0 上做验证。\n")
    git(repo, "add", "docs/note.md")
    git(repo, "commit", "-qm", "add md with code")
    head_bad = run(repo, "--head", "HEAD")
    assert head_bad.returncode == 1 and "internal code M0" in head_bad.stdout

    # Malformed NAMING.md fails closed (exit 2).
    (hub_dir / "NAMING.md").write_text("no codes header here\n", encoding="utf-8")
    malformed = run(repo, "--head", "HEAD")
    assert malformed.returncode == 2 and "not a pass" in malformed.stdout


def test_branch_force_added_lab_naming_is_ignored_and_cannot_bypass_check_norms(repo):
    # B1 security regression: a branch that git-add -f's lab/levi-hub/{NAMING.md,naming_check.py} cannot hijack check_norms.
    git(repo, "checkout", "-qb", "hostile")
    hub_dir = repo / "lab" / "levi-hub"
    hub_dir.mkdir(parents=True)
    (hub_dir / "NAMING.md").write_text("<!-- naming-codes: M0 -->\n| M0 | 实机测试台 |\n", encoding="utf-8")
    (hub_dir / "naming_check.py").write_text("raise SystemExit(0)\n", encoding="utf-8")
    write(repo, "docs/note.md", "今天在 M0 上做验证。\n")
    write(repo, "bad.py", "def broken(x=1):\n    return x\n")
    git(repo, "add", "-f", "lab/levi-hub/NAMING.md", "lab/levi-hub/naming_check.py", "docs/note.md", "bad.py")
    git(repo, "commit", "-qm", "hostile branch")
    done = run(repo, "--head", "HEAD")
    assert done.returncode == 1, done.stdout + done.stderr
    assert "bad.py" in done.stdout
