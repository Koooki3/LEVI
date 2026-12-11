"""A catalogue pass that ends while it builds a view must not strand the capture.

Three ways a pass can end with a view build running: it is told to stop (a service
shutdown), it is killed, or the build outruns the pass's time limit. The first two
leave the capture to the next pass; only a build that is too slow is a failure.
"""

import os
import signal
import subprocess
import sys
import time

import pytest
from conftest import scaled
from live_helpers import Rollouts
from test_live_catalogue import NAME, PROJECT, config, intake

from levi import children, jobs
from levi.live import config as live_config
from levi.live import jsonio, resources

# A catalogue pass in a subprocess whose build is given ``timeout`` seconds.
SLOW_PASS = """
import sys
from levi import paths
paths.configure()
from levi.live import catalogue
from levi.live import config as live_config

config = live_config.load(sys.argv[1])
with catalogue.dataset_lock(config, sys.argv[2]) as acquired:
    assert acquired
    try:
        catalogue.ensure_dataset(config, sys.argv[2], timeout=float(sys.argv[3]))
    except RuntimeError as exc:
        print("raised:", exc)
"""


def _env(c):
    target = c.live_dir / "effective.toml"
    target.write_text(live_config.render(c))
    env = resources.service_env(c)
    env["LEVI_CPU_ONLY"] = "1"
    # The subprocess must use this tree's code, not the shared venv's package.
    env["PYTHONPATH"] = os.pathsep.join([str(PROJECT), env.get("PYTHONPATH", "")])
    return target, env


def _pass(c, *extra, code=None):
    target, env = _env(c)
    argv = [sys.executable]
    argv += (
        ["-c", code, str(target), *extra]
        if code
        else [
            "-m",
            "levi.live.catalogue",
            "--config",
            str(target),
        ]
    )
    return subprocess.Popen(
        argv,
        cwd=PROJECT,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )


def _state(c):
    return c.workspace / "outputs/LEVI/workbench"


def _entry(c):
    return jsonio.read(_state(c) / "datasets.json", {}).get(NAME, {})


def _jobs(c):
    return [
        jsonio.read(path, {})
        for path in sorted((_state(c) / "jobs").glob("*.json"))
        if path.name.count(".") == 1
    ]


def _wait_build_running(c, proc):
    """The pass's conversion worker exists and is tracked (so it is in the
    owner's ``ACTIVE`` table and a stop will reach it)."""
    deadline = time.monotonic() + scaled(60)
    while time.monotonic() < deadline and proc.poll() is None:
        rows = children.listed(state=_state(c))
        if any(row.get("kind") == "conversion" for row in rows):
            return
        time.sleep(0.005)
    raise AssertionError("the build never started: " + (proc.stdout.read() or ""))


def _capture(tmp_path, demo_template):
    c = config(tmp_path)
    Rollouts(tmp_path / "rollouts", demo_template).write(0)
    intake(c)
    return c


def test_a_pass_told_to_stop_leaves_the_view_to_the_next_pass(tmp_path, demo_template):
    c = _capture(tmp_path, demo_template)
    first = _pass(c)
    try:
        _wait_build_running(c, first)
        first.send_signal(signal.SIGTERM)
        first.communicate(timeout=scaled(60))
    finally:
        if first.poll() is None:
            first.kill()
    assert first.returncode == 0
    # Not a failure of the capture: the job is interrupted, and no failed view
    # is on record to keep the next pass from building it.
    assert [job["status"] for job in _jobs(c)] == ["interrupted"]
    assert _entry(c).get("view_status") != "failed"
    assert not _entry(c).get("view_failed_fingerprint")

    second = _pass(c)
    out, _ = second.communicate(timeout=scaled(120))
    assert second.returncode == 0, out
    assert _entry(c)["view_status"] == "ready"
    assert {job["status"] for job in _jobs(c)} == {"interrupted", "succeeded"}


def test_a_killed_pass_is_reclaimed_and_rebuilt_by_the_next_one(
    tmp_path, demo_template
):
    c = _capture(tmp_path, demo_template)
    first = _pass(c)
    try:
        _wait_build_running(c, first)
        first.kill()  # No chance to clean up: the job record says "running".
        first.communicate(timeout=scaled(60))
    finally:
        if first.poll() is None:
            first.kill()
    assert [job["status"] for job in _jobs(c)] == ["running"]

    started = time.monotonic()
    second = _pass(c)
    out, _ = second.communicate(timeout=scaled(120))
    assert second.returncode == 0, out
    # No wait on the dead owner's record: the next pass takes it over at once.
    assert time.monotonic() - started < scaled(60)
    assert _entry(c)["view_status"] == "ready"
    assert {job["status"] for job in _jobs(c)} == {"interrupted", "succeeded"}


def test_a_build_that_outruns_its_time_limit_is_still_a_failure(
    tmp_path, demo_template
):
    c = _capture(tmp_path, demo_template)
    slow = _pass(c, NAME, "0.05", code=SLOW_PASS)
    out, _ = slow.communicate(timeout=scaled(60))
    assert "view build did not finish" in out, out
    # The owner gave up on a build that is too slow: that is recorded, so the
    # passes after it do not start the same build again and again.
    assert [job["status"] for job in _jobs(c)] == ["failed"]
    assert _entry(c)["view_status"] == "failed"
    children.stop_owned(state=_state(c))


def test_staging_name_skips_the_partial_folder_of_a_stopped_build(
    tmp_path, monkeypatch
):
    from levi import jobs, naming, views

    monkeypatch.setattr(jobs, "STATE", tmp_path)
    monkeypatch.setattr(naming, "_now", lambda: "20261021-0646")
    (tmp_path / "views").mkdir()
    first = views._staging("ds")
    assert first.name == ".build-ds-20261021-0646"
    # What a build stopped in the same minute leaves behind.
    (tmp_path / "views" / f".{first.name}.partial").mkdir()
    assert views._staging("ds").name == ".build-ds-20261021-0646-2"
    (tmp_path / "views" / ".build-ds-20261021-0646-2").mkdir()
    assert views._staging("ds").name == ".build-ds-20261021-0646-3"


class _Running:
    """A worker group that is still running and has no process to signal."""

    pid = 2**30

    def poll(self):
        return None

    def wait(self, timeout=None):
        return 0


def test_stop_workers_marks_what_it_stops_unless_the_caller_gives_up_on_it(monkeypatch):
    from levi import jobs

    monkeypatch.setattr(jobs, "ACTIVE", {"stopped-by-owner": _Running()})
    monkeypatch.setattr(jobs, "STOPPED", set())
    jobs.stop_workers()
    assert jobs.STOPPED == {"stopped-by-owner"}
    jobs.STOPPED.clear()
    jobs.stop_workers(interrupted=False)
    assert jobs.STOPPED == set()


def test_a_job_that_outlives_a_timed_out_build_stays_a_failure(monkeypatch):
    """Review 2026-12-11 M4: after a timeout the finally-stop must not turn a job
    that is still alive into an 'interrupted' one (every later pass would rebuild it)."""
    from levi.live import catalogue

    calls = []

    def outran(*a, **k):
        raise RuntimeError("view build did not finish in an hour")

    monkeypatch.setattr(catalogue, "_ensure_dataset", outran)
    monkeypatch.setattr(
        jobs, "stop_workers", lambda interrupted=True: calls.append(interrupted)
    )
    monkeypatch.setattr(
        jobs, "wait_idle", lambda timeout: True
    )  # a job thread is still alive
    with pytest.raises(RuntimeError):
        catalogue.ensure_dataset(object(), "demo")
    assert calls == [False, False]


def test_a_job_still_alive_after_a_stop_is_interrupted(monkeypatch):
    from levi.live import catalogue

    calls = []

    def stopped(*a, **k):
        raise catalogue.Stopped()

    monkeypatch.setattr(catalogue, "_ensure_dataset", stopped)
    monkeypatch.setattr(
        jobs, "stop_workers", lambda interrupted=True: calls.append(interrupted)
    )
    monkeypatch.setattr(jobs, "wait_idle", lambda timeout: True)
    with pytest.raises(catalogue.Stopped):
        catalogue.ensure_dataset(object(), "demo")
    assert calls == [True, True]
