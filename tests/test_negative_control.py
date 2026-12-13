from __future__ import annotations

import contextlib
import hashlib
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest
from conftest import scaled

TOOL = Path(__file__).resolve().parent.parent / "scripts" / "negative_control.py"
CHECK = "import lib, sys; sys.exit(0 if lib.VALUE == 2 else 1)"
CURRENT = "VALUE = 2  # uncommitted\n"
ATIME_NS = 1_500_000_000_111_111_111
MTIME_NS = 1_000_000_000_222_222_222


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


def aged(path: Path) -> None:
    os.utime(path, ns=(ATIME_NS, MTIME_NS))


@pytest.fixture
def main_repo(tmp_path: Path) -> Path:
    root = tmp_path / "main"
    root.mkdir()
    git(root, "init", "-q")
    (root / "lib.py").write_text("VALUE = 1\n")
    (root / "gone.py").write_text("G = 1\n")
    git(root, "add", "lib.py", "gone.py")
    git(root, "commit", "-qm", "old")
    (root / "lib.py").write_text("VALUE = 2\n")
    (root / "new.py").write_text("X = 1\n")
    git(root, "rm", "-q", "gone.py")
    git(root, "add", "lib.py", "new.py")
    git(root, "commit", "-qm", "new")
    return root


@pytest.fixture
def repo(main_repo: Path, tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    git(main_repo, "worktree", "add", "-q", "-b", "work", str(root), "HEAD")
    (root / "lib.py").write_text(CURRENT)
    (root / "lib.py").chmod(0o640)
    aged(root / "lib.py")
    return root


def clean_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if k != "PYTHONDONTWRITEBYTECODE"}


def run(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    command = [sys.executable, str(TOOL), *args]
    return subprocess.run(
        command,
        cwd=repo,
        env=clean_env(),
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def control_on(
    repo: Path, paths: tuple[str, ...], body: str, *args: str
) -> subprocess.CompletedProcess[str]:
    return run(repo, "--rev", "HEAD~1", *args, *paths, "--", sys.executable, "-c", body)


def control(repo: Path, body: str, *args: str) -> subprocess.CompletedProcess[str]:
    return control_on(repo, ("lib.py",), body, *args)


def on_old(body: str) -> str:
    guard = "if open('lib.py').read() != 'VALUE = 1\\n':\n    sys.exit(0)\n"
    return "import os, sys, time\n" + guard + body


def backups(repo: Path) -> list[Path]:
    return sorted((repo / ".state" / "negative-control").glob("negative-control-*"))


def untouched(repo: Path) -> None:
    assert (repo / "lib.py").read_text() == CURRENT
    assert backups(repo) == []


@pytest.fixture
def sleeping(repo: Path, tmp_path: Path):
    started = []

    def start(*paths: str) -> tuple[subprocess.Popen[str], int]:
        pidfile = tmp_path / f"child{len(started)}.pid"
        sleeper = on_old(
            f"open({str(pidfile)!r}, 'w').write(str(os.getpid()))\ntime.sleep(60)\n"
        )
        tool = subprocess.Popen(
            [sys.executable, str(TOOL), "--rev", "HEAD~1", *paths]
            + ["--", sys.executable, "-c", sleeper],
            cwd=repo,
            env=clean_env(),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        deadline = time.monotonic() + scaled(30)
        while not pidfile.exists() or not pidfile.read_text():
            assert tool.poll() is None
            assert time.monotonic() < deadline
            time.sleep(0.05)
        started.append((tool, int(pidfile.read_text())))
        return started[-1]

    yield start
    for tool, child in started:
        if tool.poll() is None:
            tool.kill()
            tool.wait()
        tool.stderr.close()
        with contextlib.suppress(ProcessLookupError):
            os.kill(child, signal.SIGKILL)


@pytest.fixture
def killed(repo: Path, sleeping) -> Path:
    tool, _ = sleeping("lib.py", "new.py", "gone.py")
    tool.kill()
    tool.wait()
    [backup] = backups(repo)
    return backup


def test_a_check_that_fails_on_the_old_file_passes_and_the_file_comes_back(repo):
    done = run(repo, "--rev", "HEAD~1", "lib.py", "--", sys.executable, "-c", CHECK)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "detects the old code" in done.stdout
    assert "positive control" in done.stdout
    untouched(repo)


def test_a_check_that_passes_on_the_old_file_is_reported(repo):
    done = control(repo, "pass")
    assert done.returncode == 1
    assert "does not detect the old code" in done.stdout
    untouched(repo)


def test_a_file_missing_at_the_old_commit_is_absent_during_the_run_and_restored(repo):
    probe = "import os, sys; sys.exit(1 if not os.path.exists('new.py') else 0)"
    done = control_on(repo, ("new.py",), probe)
    assert done.returncode == 0, done.stdout + done.stderr
    assert (repo / "new.py").read_text() == "X = 1\n"


def test_a_file_that_exists_at_the_old_commit_is_present_during_the_run_and_absent_after(
    repo,
):
    probe = "import os, sys; sys.exit(1 if os.path.exists('gone.py') else 0)"
    done = control_on(repo, ("gone.py",), probe)
    assert done.returncode == 0, done.stdout + done.stderr
    assert not (repo / "gone.py").exists()


def test_the_file_mode_is_kept_when_a_missing_file_is_recreated(repo):
    (repo / "new.py").chmod(0o755)
    probe = "import os, sys; sys.exit(1 if not os.path.exists('new.py') else 0)"
    done = control_on(repo, ("new.py",), probe)
    assert done.returncode == 0
    assert (repo / "new.py").stat().st_mode & 0o777 == 0o755


def test_a_timeout_gives_no_conclusion_and_restores(repo):
    done = control(repo, on_old("time.sleep(60)\n"), "--timeout", "1")
    assert done.returncode == 2
    assert "no conclusion" in done.stderr
    untouched(repo)


def test_sigterm_stops_the_command_and_restores(repo, sleeping):
    tool, child = sleeping("lib.py")
    assert (repo / "lib.py").read_text() == "VALUE = 1\n"
    tool.send_signal(signal.SIGTERM)
    _, err = tool.communicate(timeout=30)
    assert tool.returncode == 2
    assert "stopped by signal" in err
    assert "the files are as they were" in err
    untouched(repo)
    stat = Path(f"/proc/{child}/stat")
    assert not stat.exists() or stat.read_text().split(") ")[1].startswith("Z")


def test_two_signals_at_once_still_restore_every_file(repo, sleeping):
    tool, _ = sleeping("lib.py", "new.py", "gone.py")
    tool.send_signal(signal.SIGSTOP)
    tool.send_signal(signal.SIGTERM)
    tool.send_signal(signal.SIGHUP)
    tool.send_signal(signal.SIGCONT)
    _, err = tool.communicate(timeout=30)
    assert tool.returncode == 2
    assert "the files are as they were" in err
    assert (repo / "lib.py").read_text() == CURRENT
    assert (repo / "new.py").read_text() == "X = 1\n"
    assert not (repo / "gone.py").exists()
    assert backups(repo) == []


def test_a_backup_removed_by_the_command_is_reported_and_the_files_still_come_back(
    repo,
):
    remove = on_old(
        "import glob, shutil\n"
        "for d in glob.glob('.state/negative-control/negative-control-*'):\n"
        "    shutil.rmtree(d)\n"
        "sys.exit(1)\n"
    )
    done = control(repo, remove)
    assert done.returncode == 2
    assert "the backup directory" in done.stderr and "is gone" in done.stderr
    assert (repo / "lib.py").read_text() == CURRENT
    assert backups(repo) == []


def edited_run(repo: Path) -> subprocess.CompletedProcess[str]:
    edit = on_old("open('lib.py', 'w').write('VALUE = 3\\n')\nsys.exit(1)\n")
    return control(repo, edit)


def test_an_edit_during_the_run_is_kept_beside_the_backup(repo):
    done = edited_run(repo)
    assert done.returncode == 2
    assert "changed during the run" in done.stderr
    assert (repo / "lib.py").read_text() == CURRENT
    [backup] = backups(repo)
    assert (backup / "files" / "lib.py.during-run").read_text() == "VALUE = 3\n"


def test_recover_keeps_a_backup_that_holds_an_edit_made_during_the_run(repo):
    edited_run(repo)
    [backup] = backups(repo)
    done = run(repo, "--recover", str(backup))
    assert done.returncode == 2
    assert "holds an edit made during that run" in done.stderr
    assert (backup / "files" / "lib.py.during-run").read_text() == "VALUE = 3\n"
    assert (repo / "lib.py").read_text() == CURRENT


def test_one_file_that_cannot_be_restored_does_not_stop_the_others(repo):
    clobber = on_old("os.remove('lib.py')\nos.mkdir('lib.py')\nsys.exit(1)\n")
    done = control_on(repo, ("lib.py", "new.py"), clobber)
    assert done.returncode == 2
    assert "lib.py was removed or replaced during the run" in done.stderr
    assert "lib.py was not restored" in done.stderr
    assert (repo / "new.py").read_text() == "X = 1\n"
    assert len(backups(repo)) == 1


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["--rev", "HEAD", "new.py"], "nothing to control"),
        (["--rev", "nope", "lib.py"], "is not a commit"),
        (["--rev", "HEAD~1", "/etc/hostname"], "not a regular file path inside"),
        (["--rev", "HEAD~1", "."], "not a regular file path inside"),
        (["--rev", "HEAD~1", "pyproject.toml"], "defines the environment"),
        (["--rev", "HEAD~1", "sub/uv.lock"], "defines the environment"),
        (["--rev", "HEAD~1", "sub/package.json"], "defines the environment"),
        (["--rev", "HEAD~1", "bun.lock"], "defines the environment"),
        (["--rev", "HEAD~1", "link.py"], "is a symbolic link"),
        (["--rev", "HEAD~1", "lib.py", "--timeout", "0"], "must be positive"),
        (["--rev", "HEAD~1", "lib.py", "--expect-exit", "0"], "at least 1"),
    ],
)
def test_bad_requests_exit_2_and_change_nothing(repo, args, message):
    (repo / "sub").mkdir()
    (repo / "link.py").symlink_to("lib.py")
    done = run(repo, *args, "--", sys.executable, "-c", "pass")
    assert done.returncode == 2
    assert message in done.stderr
    untouched(repo)


def test_a_path_that_climbs_out_of_the_repository_is_refused(repo, tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_text("keep\n")
    aged(outside)
    (repo / "d").mkdir()
    done = run(
        repo,
        "--rev",
        "HEAD~1",
        "d/../../outside.txt",
        "--",
        sys.executable,
        "-c",
        "pass",
    )
    assert done.returncode == 2
    assert "not a regular file path inside" in done.stderr
    assert outside.read_text() == "keep\n"
    assert outside.stat().st_mtime_ns == MTIME_NS
    untouched(repo)


def test_missing_arguments_exit_2(repo):
    assert run(repo, "--rev", "HEAD~1", "lib.py").returncode == 2
    assert run(repo, "--rev", "HEAD~1", "--", "true").returncode == 2
    assert run(repo, "lib.py", "--", "true").returncode == 2
    assert run(repo, "--recover", "x", "lib.py").returncode == 2


def test_the_command_missing_is_an_error_not_a_verdict(repo):
    done = run(repo, "--rev", "HEAD~1", "lib.py", "--", "no-such-program-here")
    assert done.returncode == 2
    assert "FileNotFoundError" in done.stderr
    untouched(repo)


def test_a_command_that_fails_on_the_current_files_gives_no_conclusion(repo):
    done = control(repo, "import sys; sys.exit(1)")
    assert done.returncode == 2
    assert "fails on the current files (exit 1)" in done.stderr
    untouched(repo)


def test_a_command_that_times_out_on_the_current_files_gives_no_conclusion(repo):
    done = control(repo, "import time; time.sleep(60)", "--timeout", "1")
    assert done.returncode == 2
    assert "ran past 1 s on the current files" in done.stderr
    untouched(repo)


def test_a_command_that_edits_the_files_in_the_positive_control_is_refused(repo):
    done = control(repo, "open('lib.py', 'a').write('# more\\n')")
    assert done.returncode == 2
    assert "changed the swapped files in the positive control" in done.stderr
    assert backups(repo) == []


@pytest.mark.parametrize(
    ("body", "options", "code"),
    [
        ("sys.exit(1)\n", [], 0),
        ("sys.exit(3)\n", ["--expect-exit", "3"], 0),
        ("sys.exit(5)\n", ["--expect-exit", "3"], 2),
        ("sys.exit(3)\n", [], 2),
        ("sys.exit(0)\n", ["--expect-exit", "3"], 1),
        ("os.kill(os.getpid(), 9)\n", [], 2),
    ],
)
def test_the_exit_code_on_the_old_files_decides_the_verdict(repo, body, options, code):
    done = control(repo, on_old(body), *options)
    assert done.returncode == code, done.stdout + done.stderr
    untouched(repo)


PYTEST = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"]


def test_a_real_pytest_run_that_fails_on_the_old_file_is_detected(repo):
    (repo / "test_lib.py").write_text(
        "import lib\n\n\ndef test_value():\n    assert lib.VALUE == 2\n"
    )
    done = run(repo, "--rev", "HEAD~1", "lib.py", "--", *PYTEST, "test_lib.py")
    assert done.returncode == 0, done.stdout + done.stderr
    untouched(repo)


def test_a_pytest_usage_error_gives_no_conclusion(repo):
    done = run(repo, "--rev", "HEAD~1", "lib.py", "--", *PYTEST, "--no-such-option")
    assert done.returncode == 2
    assert "fails on the current files (exit 4)" in done.stderr
    untouched(repo)


def test_a_pytest_collection_error_on_the_old_files_gives_no_conclusion(repo):
    (repo / "test_new.py").write_text(
        "import new\n\n\ndef test_x():\n    assert new.X == 1\n"
    )
    done = run(repo, "--rev", "HEAD~1", "new.py", "--", *PYTEST, "test_new.py")
    assert done.returncode == 2
    assert "exited 2 on the HEAD~1 versions, not 1" in done.stderr
    assert (repo / "new.py").read_text() == "X = 1\n"


def test_the_main_checkout_is_refused_and_left_alone(main_repo):
    done = run(
        main_repo, "--rev", "HEAD~1", "lib.py", "--", sys.executable, "-c", CHECK
    )
    assert done.returncode == 2
    assert "main checkout" in done.stderr
    assert "linked worktree" in done.stderr
    assert (main_repo / "lib.py").read_text() == "VALUE = 2\n"
    assert not (main_repo / ".state").exists()


def test_a_second_run_in_the_same_worktree_is_refused_while_the_first_runs(
    repo, sleeping
):
    tool, _ = sleeping("lib.py")
    done = control(repo, CHECK)
    assert done.returncode == 2
    assert f"pid {tool.pid}" in done.stderr
    assert (repo / "lib.py").read_text() == "VALUE = 1\n"
    tool.send_signal(signal.SIGTERM)
    tool.communicate(timeout=30)
    untouched(repo)


def test_any_backup_directory_is_a_leftover_even_when_its_pid_is_alive(repo):
    live = repo / ".state" / "negative-control" / f"negative-control-{os.getpid()}"
    live.mkdir(parents=True)
    done = control(repo, CHECK)
    assert done.returncode == 2
    assert f"--recover {live}" in done.stderr
    assert (repo / "lib.py").read_text() == CURRENT


def test_the_manifest_records_every_path(repo, killed):
    manifest = json.loads((killed / "MANIFEST.json").read_text())
    entries = {e["path"]: e for e in manifest["entries"]}
    assert set(entries) == {"lib.py", "new.py", "gone.py"}
    lib = entries["lib.py"]
    assert lib["sha256"] == hashlib.sha256(CURRENT.encode()).hexdigest()
    assert lib["mode"] == 0o640
    assert lib["mtime_ns"] == MTIME_NS
    assert lib["atime_ns"] == ATIME_NS
    assert entries["gone.py"]["sha256"] == "absent"
    assert entries["gone.py"]["mode"] is None
    assert (killed / "files" / "lib.py").read_text() == CURRENT


def test_a_killed_run_leaves_old_files_and_the_next_run_points_to_recover(repo, killed):
    assert (repo / "lib.py").read_text() == "VALUE = 1\n"
    assert not (repo / "new.py").exists()
    done = control(repo, CHECK)
    assert done.returncode == 2
    assert f"--recover {killed}" in done.stderr
    assert (repo / "lib.py").read_text() == "VALUE = 1\n"


def test_recover_puts_everything_back_and_removes_the_backup(repo, killed):
    done = run(repo, "--recover", str(killed))
    assert done.returncode == 0, done.stdout + done.stderr
    stat = (repo / "lib.py").stat()
    assert (stat.st_atime_ns, stat.st_mtime_ns) == (ATIME_NS, MTIME_NS)
    assert (repo / "lib.py").read_text() == CURRENT
    assert (repo / "new.py").read_text() == "X = 1\n"
    assert not (repo / "gone.py").exists()
    assert stat.st_mode & 0o777 == 0o640
    assert backups(repo) == []
    again = run(repo, "--rev", "HEAD~1", "lib.py", "--", sys.executable, "-c", CHECK)
    assert again.returncode == 0, again.stdout + again.stderr


def test_recover_keeps_the_backup_when_a_file_cannot_be_verified(repo, killed):
    (killed / "files" / "lib.py").write_text("tampered\n")
    done = run(repo, "--recover", str(killed))
    assert done.returncode == 2
    assert "lib.py was not restored" in done.stderr
    assert (repo / "lib.py").read_text() == "VALUE = 1\n"
    assert killed.is_dir()


def test_recover_refuses_a_directory_that_is_not_a_backup(repo, tmp_path):
    (repo / ".state" / "negative-control").mkdir(parents=True)
    elsewhere = tmp_path / "negative-control-1"
    elsewhere.mkdir()
    done = run(repo, "--recover", str(elsewhere))
    assert done.returncode == 2
    assert "is not a negative-control backup" in done.stderr
    assert elsewhere.is_dir()


def test_recover_waits_for_a_live_run(repo, sleeping):
    tool, _ = sleeping("lib.py")
    [backup] = backups(repo)
    done = run(repo, "--recover", str(backup))
    assert done.returncode == 2
    assert f"pid {tool.pid}" in done.stderr
    tool.send_signal(signal.SIGTERM)
    tool.communicate(timeout=30)


def import_value(repo: Path) -> str:
    code = "import lib; print(lib.VALUE)"
    done = subprocess.run(
        [sys.executable, "-c", code],
        cwd=repo,
        env=clean_env(),
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout.strip()


@pytest.fixture
def same_size(repo: Path) -> Path:
    (repo / "lib.py").write_text("VALUE = 2\n")
    aged(repo / "lib.py")
    return repo


def test_an_import_after_the_tool_sees_the_current_file_not_a_stale_bytecode_cache(
    same_size,
):
    done = run(
        same_size, "--rev", "HEAD~1", "lib.py", "--", sys.executable, "-c", CHECK
    )
    assert done.returncode == 0, done.stdout + done.stderr
    assert import_value(same_size) == "2"


def test_the_command_does_not_write_bytecode(same_size):
    done = run(
        same_size, "--rev", "HEAD~1", "lib.py", "--", sys.executable, "-c", CHECK
    )
    assert done.returncode == 0, done.stdout + done.stderr
    assert not (same_size / "__pycache__").exists()


def test_a_restored_file_keeps_its_modification_and_access_times(same_size):
    done = run(
        same_size, "--rev", "HEAD~1", "lib.py", "--", sys.executable, "-c", CHECK
    )
    assert done.returncode == 0, done.stdout + done.stderr
    stat = (same_size / "lib.py").stat()
    assert (stat.st_atime_ns, stat.st_mtime_ns) == (ATIME_NS, MTIME_NS)
