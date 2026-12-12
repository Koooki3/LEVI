"""INV-13: one LEVI process owns the state directory.

The service's startup (``levi.service`` lifespan) marks every running or
queued job ``interrupted`` (``jobs.recover_interrupted``, the pool's too): right
only when no other process is running them, or a second process would
overwrite a live job's record. The core takes ``owner.lock`` without waiting
and holds it for its whole life; the app is served only inside that block, so
a second core returns before the lifespan runs. ``ensure`` (the CLI's way to
start a core) also reuses a running core under ``start.lock``.
"""

import ast
import fcntl
import functools
from pathlib import Path

import uvicorn

from levi.agent import core

ROOT = Path(__file__).resolve().parents[1]
APP = "levi.service:app"


@functools.cache
def sources():
    paths = sorted([*ROOT.glob("levi/**/*.py"), *ROOT.glob("scripts/**/*.py")])
    return tuple(
        (p.relative_to(ROOT).as_posix(), ast.parse(p.read_text())) for p in paths
    )


def test_the_app_is_served_only_inside_the_owner_lock():
    named = [
        (name, node.lineno)
        for name, tree in sources()
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and node.value == APP
    ]
    assert [name for name, _ in named] == ["levi/agent/core.py"], named
    tree = dict(sources())["levi/agent/core.py"]
    serve = next(
        n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "serve"
    )
    owner = [
        n
        for n in ast.walk(serve)
        if isinstance(n, ast.With) and "owner.lock" in ast.unparse(n.items[0])
    ]
    assert len(owner) == 1, "serve() takes owner.lock once"
    block = owner[0]
    assert block.lineno < named[0][1] <= block.end_lineno, "the app runs inside it"
    first = ast.unparse(block.body[0])
    assert "LOCK_NB" in first and "BlockingIOError" in first and "return" in first


def test_only_the_service_startup_marks_jobs_interrupted():
    calls = [
        (name, node.lineno)
        for name, tree in sources()
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "recover_interrupted"
    ]
    assert {name for name, _ in calls} == {"levi/service.py"}, calls


def test_a_second_core_returns_before_it_serves(monkeypatch, tmp_path):
    monkeypatch.setattr(core, "directory", lambda: tmp_path)
    monkeypatch.setenv("LEVI_CORE_PORT", "0")  # never the product's port

    def no_server(*args, **kwargs):
        raise AssertionError("a second core started the app")

    monkeypatch.setattr(uvicorn, "Server", no_server)
    with (tmp_path / "owner.lock").open("a") as held:
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)  # the first core
        assert core.serve() is None
    assert sorted(p.name for p in tmp_path.iterdir()) == ["owner.lock"]
