from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

TOOL = Path(__file__).resolve().parent.parent / "scripts" / "negative_control.py"
CHECK = "import lib, sys; sys.exit(0 if lib.VALUE == 2 else 1)"


def git(repo: Path, *args: str) -> str:
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com"}
    env |= {"GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}
    done = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
        env=env,
    )
    return done.stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q")
    (root / "lib.py").write_text("VALUE = 1\n")
    git(root, "add", "lib.py")
    git(root, "commit", "-qm", "old")
    (root / "lib.py").write_text("VALUE = 2\n")
    (root / "new.py").write_text("X = 1\n")
    git(root, "add", "lib.py", "new.py")
    git(root, "commit", "-qm", "new")
    (root / "lib.py").write_text("VALUE = 2  # uncommitted\n")
    return root


def run(
    repo: Path, *args: str, timeout: float = 60
) -> subprocess.CompletedProcess[str]:
    command = [sys.executable, str(TOOL), *args]
    return subprocess.run(
        command, cwd=repo, capture_output=True, text=True, timeout=timeout, check=False
    )


def backups(repo: Path) -> list[Path]:
    return sorted((repo / ".state" / "tmp").glob("negative-control-*"))


def test_a_check_that_fails_on_the_old_file_passes_and_the_file_comes_back(repo):
    done = run(repo, "--rev", "HEAD~1", "lib.py", "--", sys.executable, "-c", CHECK)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "detects the old code" in done.stdout
    assert (repo / "lib.py").read_text() == "VALUE = 2  # uncommitted\n"
    assert backups(repo) == []


def test_a_check_that_passes_on_the_old_file_is_reported(repo):
    done = run(repo, "--rev", "HEAD~1", "lib.py", "--", sys.executable, "-c", "pass")
    assert done.returncode == 1
    assert "does not detect the old code" in done.stdout
    assert (repo / "lib.py").read_text() == "VALUE = 2  # uncommitted\n"


def test_a_file_missing_at_the_old_commit_is_absent_during_the_run_and_restored(repo):
    probe = "import os, sys; sys.exit(1 if not os.path.exists('new.py') else 0)"
    done = run(repo, "--rev", "HEAD~1", "new.py", "--", sys.executable, "-c", probe)
    assert done.returncode == 0, done.stdout + done.stderr
    assert (repo / "new.py").read_text() == "X = 1\n"


def test_the_file_mode_is_kept_when_a_missing_file_is_recreated(repo):
    (repo / "new.py").chmod(0o755)
    probe = "import os, sys; sys.exit(1 if not os.path.exists('new.py') else 0)"
    done = run(repo, "--rev", "HEAD~1", "new.py", "--", sys.executable, "-c", probe)
    assert done.returncode == 0
    assert (repo / "new.py").stat().st_mode & 0o777 == 0o755


def test_a_timeout_gives_no_conclusion_and_restores(repo):
    sleep = [sys.executable, "-c", "import time; time.sleep(60)"]
    done = run(repo, "--rev", "HEAD~1", "--timeout", "1", "lib.py", "--", *sleep)
    assert done.returncode == 2
    assert "no conclusion" in done.stderr
    assert (repo / "lib.py").read_text() == "VALUE = 2  # uncommitted\n"


def test_sigterm_stops_the_command_and_restores(repo, tmp_path):
    pidfile = tmp_path / "child.pid"
    sleeper = f"import os, time; open({str(pidfile)!r}, 'w').write(str(os.getpid())); time.sleep(60)"
    tool = subprocess.Popen(
        [
            sys.executable,
            str(TOOL),
            "--rev",
            "HEAD~1",
            "lib.py",
            "--",
            sys.executable,
            "-c",
            sleeper,
        ],
        cwd=repo,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )
    deadline = time.monotonic() + 30
    while not pidfile.exists() or not pidfile.read_text():
        assert time.monotonic() < deadline
        time.sleep(0.05)
    assert (repo / "lib.py").read_text() == "VALUE = 1\n"
    tool.send_signal(signal.SIGTERM)
    _, err = tool.communicate(timeout=30)
    assert tool.returncode == 2
    assert "stopped by signal" in err
    assert (repo / "lib.py").read_text() == "VALUE = 2  # uncommitted\n"
    child = Path(f"/proc/{pidfile.read_text()}/stat")
    assert not child.exists() or child.read_text().split(") ")[1].startswith("Z")


def test_an_edit_during_the_run_is_kept_beside_the_backup(repo):
    edit = "open('lib.py', 'w').write('VALUE = 3\\n'); raise SystemExit(1)"
    done = run(repo, "--rev", "HEAD~1", "lib.py", "--", sys.executable, "-c", edit)
    assert done.returncode == 2
    assert "changed during the run" in done.stderr
    assert (repo / "lib.py").read_text() == "VALUE = 2  # uncommitted\n"
    [backup] = backups(repo)
    assert (backup / "lib.py.during-run").read_text() == "VALUE = 3\n"


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["--rev", "HEAD", "new.py"], "nothing to control"),
        (["--rev", "nope", "lib.py"], "is not a commit"),
        (["--rev", "HEAD~1", "/etc/hostname"], "not a regular file path inside"),
        (["--rev", "HEAD~1", "."], "not a regular file path inside"),
    ],
)
def test_bad_requests_change_nothing(repo, args, message):
    done = run(repo, *args, "--", sys.executable, "-c", "pass")
    assert done.returncode != 0
    assert message in done.stderr
    assert (repo / "lib.py").read_text() == "VALUE = 2  # uncommitted\n"
    assert backups(repo) == []
