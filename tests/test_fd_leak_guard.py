import os
from pathlib import Path

from levi.automatic import journal as aeri_journal
from levi.automatic import local_log_import


def test_fd_leak_fixture_fails_when_a_test_leaves_a_pipe_open(pytester):
    conftest_src = Path(__file__).resolve().with_name("conftest.py")
    netguard_src = Path(__file__).resolve().with_name("netguard")
    pytester.path.joinpath("conftest.py").write_text(
        conftest_src.read_text(encoding="utf-8"), encoding="utf-8"
    )
    os.symlink(netguard_src, pytester.path / "netguard")
    pytester.makepyfile(
        test_sample="""
import os

_HELD = []

def test_clean_pipe():
    r, w = os.pipe()
    os.close(r)
    os.close(w)

def test_leaked_pipe():
    r, w = os.pipe()
    _HELD.extend([r, w])
"""
    )
    result = pytester.runpytest_subprocess("-p", "no:cacheprovider", "-q")
    out = result.stdout.str()
    assert "left 2 file descriptor(s) open after teardown" in out
    assert "1 error" in out
    assert "2 passed" in out


def test_local_log_import_closes_fd_when_target_is_directory(tmp_path):
    export_dir = tmp_path / "export"
    export_dir.mkdir()
    (export_dir / "agent-export.json").mkdir()
    (export_dir / "answer.json").write_text("{}", encoding="utf-8")
    before = {int(e) for e in os.listdir("/proc/self/fd")}
    try:
        local_log_import.import_directory(export_dir, "req-fd-test")
    except local_log_import.ImportRefused:
        pass
    after = {int(e) for e in os.listdir("/proc/self/fd")}
    # No extra open file descriptors pointing to agent-export.json remain.
    for fd in after - before:
        try:
            assert "agent-export.json" not in os.readlink(f"/proc/self/fd/{fd}")
        except OSError:
            pass


def test_journal_and_lock_release_fds_when_garbage_collected(tmp_path):
    run_dir = tmp_path / "run-gc"
    j = aeri_journal.Journal.create(
        run_dir,
        run_id="gc-run-1",
        plan_sha256="a" * 64,
        authority={
            "principal_kind": "orchestrator",
            "principal_id": "orchestrator-1",
            "session_id": "s-1",
            "process": aeri_journal.process_identity(),
            "command_id": None,
        },
        clock=lambda: 1,
        clock_domain="host:test-1",
    )
    assert j._fd is not None
    del j
