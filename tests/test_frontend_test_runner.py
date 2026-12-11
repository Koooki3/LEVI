"""scripts/test-isolated.ts, the runner behind ``bun run test``: a test file
whose process never exits is killed after LEVI_TEST_FILE_TIMEOUT_S and named
as failed, instead of holding the run until the CI job's own limit cancels it
without a word (2026-12-11, CI runs 48823524987 and 48828161245). On GitHub
Actions each failing file is also written as an ``::error`` annotation, which
the public API serves without a login."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
RUNNER = ROOT / "scripts" / "test-isolated.ts"


def bun() -> str | None:
    common = subprocess.run(
        [
            "git",
            "-C",
            str(ROOT),
            "rev-parse",
            "--path-format=absolute",
            "--git-common-dir",
        ],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()
    shipped = (
        Path(common).parent / ".runtime" / "bun-linux-x64" / "bun" if common else None
    )
    if shipped is not None and shipped.is_file():
        return str(shipped)
    return shutil.which("bun")


BUN = bun()
pytestmark = pytest.mark.skipif(BUN is None, reason="bun is not installed here")


def run(tmp_path: Path, **env: str) -> subprocess.CompletedProcess:
    tests = tmp_path / "src" / "__tests__"
    tests.mkdir(parents=True)
    (tests / "fine.test.ts").write_text(
        'import { expect, test } from "bun:test";\n'
        'test("fine", () => expect(1).toBe(1));\n'
    )
    # A synchronous loop: bun's per-test timeout cannot interrupt it, so only
    # the runner's per-file limit ends the process.
    (tests / "stuck.test.ts").write_text(
        'import { test } from "bun:test";\ntest("stuck", () => { while (true) {} });\n'
    )
    clean = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("LEVI_TEST_", "GITHUB_"))
    }
    return subprocess.run(
        [BUN, "run", str(RUNNER)],
        cwd=tmp_path,
        env={**clean, "LEVI_TEST_FILE_TIMEOUT_S": "2", "LEVI_TEST_JOBS": "2", **env},
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def test_a_file_that_never_exits_is_killed_and_named(tmp_path):
    done = run(tmp_path)
    out = done.stdout + done.stderr
    assert done.returncode == 1, out
    assert "=== FAILED src/__tests__/stuck.test.ts" in out, out
    assert "did not finish within 2 s" in out, out
    assert "failing files: src/__tests__/stuck.test.ts" in out, out
    assert "FAILED src/__tests__/fine.test.ts" not in out, out
    assert "::error" not in out, out


def test_on_github_actions_a_failing_file_is_an_annotation(tmp_path):
    done = run(tmp_path, GITHUB_ACTIONS="true")
    lines = [
        line
        for line in (done.stdout + done.stderr).splitlines()
        if line.startswith("::error ")
    ]
    assert len(lines) == 1, done.stdout
    assert lines[0].startswith(
        "::error file=src/__tests__/stuck.test.ts,title=frontend test file failed::"
    )
    assert "did not finish within 2 s" in lines[0] and "\n" not in lines[0]
