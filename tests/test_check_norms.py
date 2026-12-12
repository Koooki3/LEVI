from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

TOOL = Path(__file__).resolve().parent.parent / "scripts" / "check_norms.py"
BRANCHY = (
    "def f(x):\n"
    + "".join(f"    if x == {i}:\n        x += {i}\n" for i in range(13))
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

CASES = [
    ("a.py", BRANCHY, "C901"),
    ("a.py", RETURNS, "PLR0911"),
    ("a.py", BRANCHY, "PLR0912"),
    ("a.py", STATEMENTS, "PLR0915"),
    ("a.py", NESTED, "PLR1702"),
    (
        "a.py",
        "def f(x):\n    if x:\n        return 1\n    else:\n        return 2\n",
        "RET505",
    ),
    (
        "a.py",
        "def f(x, y):\n    if x:\n        if y:\n            return 1\n    return 0\n",
        "SIM102",
    ),
    ("a.py", "def f():\n    # result = compute(1, 2)\n    return 0\n", "ERA001"),
    ("tests/test_a.py", "from unittest import mock\n", "mock"),
    ("tests/test_a.py", "import unittest.mock\n", "mock"),
    ("tests/test_a.py", "from unittest.mock import patch\n", "mock"),
    ("tests/test_a.py", "def test_a(mocker):\n    pass\n", "mock"),
    (
        "tests/test_a.py",
        "def test_a(monkeypatch):\n    monkeypatch.setattr('os.sep', '/')\n",
        "monkeypatch",
    ),
    (
        "tests/test_a.py",
        "def test_a(monkeypatch):\n    monkeypatch.setitem({}, 'k', 1)\n",
        "monkeypatch",
    ),
    ("a.py", 'def f():\n    """Return one."""\n    return 1\n', "docstring"),
    ("a.py", 'class A:\n    """A thing."""\n', "docstring"),
    ("a.py", "def _f(x=1):\n    return x\n", "private_default"),
    ("a.py", "def _f(*, x=1):\n    return x\n", "private_default"),
    ("doc.zh-CN.md", "测试通过不代表功能正确。\n", "zh_hedge"),
    ("doc.zh-CN.md", "这个结果不能保证可以复现。\n", "zh_hedge"),
    ("doc.zh-CN.md", "这是缓存问题，不是网络问题。\n", "zh_contrast"),
    ("doc.zh-CN.md", "原因不是网络而是缓存。\n", "zh_contrast"),
    ("doc.zh-CN.md", "规则写成检查，而不是散文。\n", "zh_contrast"),
]
ALLOWED = [
    ("a.py", '"""Module help for the CLI."""\n'),
    ("a.py", "def f(x=1):\n    return x\n"),
    ("a.py", "class A:\n    def __init__(self, x=1):\n        self.x = x\n"),
    (
        "a.py",
        "def f(x):\n    # The cache is per process: a fork must not share it.\n    return x\n",
    ),
    (
        "tests/test_a.py",
        "def test_a(monkeypatch, tmp_path):\n    monkeypatch.setenv('A', '1')\n    monkeypatch.chdir(tmp_path)\n",
    ),
    (
        "doc.md",
        "A pass does not mean the feature works; this is not a contrast check.\n",
    ),
    ("doc.zh-CN.md", "结果：变量 x 取值为 2。\n"),
    (
        ".claude/skills/engineering-workflow/scripts/x.py",
        'def f():\n    """Vendored."""\n',
    ),
    ("integrations/a/vendor/x.py", 'def f():\n    """Vendored."""\n'),
    ("levi/knowledge/x.md", "这不代表失败。\n"),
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


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    write(root, ".ewk.json", '{"bases": ["main"]}\n')
    write(root, "kept.py", 'def f():\n    """Kept."""\n    return 1\n')
    git(root, "add", "-A")
    git(root, "commit", "-qm", "base")
    return root


def run(
    repo: Path, *args: str, python: str = sys.executable
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [python, str(TOOL), *args],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )


@pytest.mark.parametrize(("rel", "text", "counter"), CASES)
def test_each_counter_refuses_a_new_file_that_breaks_it(repo, rel, text, counter):
    write(repo, rel, text)
    done = run(repo)
    assert done.returncode == 1, done.stdout + done.stderr
    [line] = [
        x for x in done.stdout.splitlines() if x.startswith(f"{rel}: {counter} 0 -> ")
    ]
    assert "; " in line and line.split("; ", 1)[1]


@pytest.mark.parametrize(("rel", "text"), ALLOWED)
def test_what_the_norms_allow_passes(repo, rel, text):
    write(repo, rel, text)
    done = run(repo)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "check_norms: OK" in done.stdout


def test_an_existing_file_keeps_what_it_had_and_may_not_add_more(repo):
    write(repo, "kept.py", 'def f():\n    """Kept."""\n    return 2\n')
    assert run(repo).returncode == 0
    write(
        repo,
        "kept.py",
        'def f():\n    """Kept."""\n    return 2\n\n\ndef g():\n    """More."""\n',
    )
    done = run(repo)
    assert done.returncode == 1
    assert "kept.py: docstring 1 -> 2 (lines 2, 7)" in done.stdout
    write(repo, "kept.py", "def f():\n    return 2\n")
    assert run(repo).returncode == 0


def test_a_renamed_file_keeps_its_base(repo):
    git(repo, "mv", "kept.py", "moved.py")
    assert run(repo).returncode == 0


def test_committed_changes_since_the_merge_base_count(repo):
    git(repo, "checkout", "-qb", "topic")
    write(repo, "b.py", "def _f(x=1):\n    return x\n")
    git(repo, "add", "b.py")
    git(repo, "commit", "-qm", "topic")
    done = run(repo)
    assert done.returncode == 1
    assert "b.py: private_default 0 -> 1" in done.stdout
    git(repo, "rm", "-q", "b.py")
    assert run(repo).returncode == 0


def test_the_base_comes_from_ewk_json(repo):
    git(repo, "branch", "trunk")
    write(repo, ".ewk.json", '{"bases": ["trunk"]}\n')
    done = run(repo)
    assert done.returncode == 0
    assert "(trunk " in done.stdout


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
    done = run(repo, python=str(tmp_path / "bare" / "bin" / "python"))
    assert done.returncode == 2
    assert "ruff" in done.stdout and "not a pass" in done.stdout
