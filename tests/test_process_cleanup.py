"""Nothing LEVI starts outlives it: worker groups are terminated when the
service stops or reclaimed after it was killed, a paused run stops its model
request, and a hung SAM3 worker is stopped."""

import errno
import http.server
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from conftest import scaled

from levi import children


def group(script="sleep 60 & sleep 60"):
    """A process group with a leader and a child, like a worker that forks."""
    process = subprocess.Popen(
        ["/bin/sh", "-c", script], start_new_session=True, stdin=subprocess.DEVNULL
    )
    for _ in range(50):
        if (
            len(
                children._members(
                    {"pid": process.pid, "identity": children.identity(process.pid)}
                )
            )
            >= 2
        ):
            break
        time.sleep(0.05)
    return process


def alive(row):
    return bool(children._members(row))


def test_stopping_the_service_terminates_its_groups_including_grandchildren():
    process = group()
    row = children.track(process, "sam3", "job-1")
    members = children._members(row)
    assert len(members) >= 2, "the leader and its child"
    stopped = children.stop_owned(grace=2)
    process.wait(timeout=5)
    assert [r["label"] for r in stopped] == ["job-1"]
    assert not alive(row), "the child dies with the leader"
    assert children.listed() == []


def test_a_killed_owner_leaves_groups_the_next_start_reclaims():
    mine = group()
    theirs = group()
    try:
        children.track(mine, "conversion", "live-owner")
        orphan = children.track(theirs, "sam3", "dead-owner")
        # The owner of this row was a service that no longer exists.
        rows = json.loads(children._path().read_text())
        for row in rows:
            if row["label"] == "dead-owner":
                row["owner"]["identity"]["start_ticks"] = "0"
        children._path().write_text(json.dumps(rows))
        reclaimed = children.reclaim(grace=2)
        theirs.wait(timeout=5)
        assert [r["label"] for r in reclaimed] == ["dead-owner"]
        assert not alive(orphan)
        assert mine.poll() is None, "a live owner's worker is left alone"
        assert [r["label"] for r in children.listed()] == ["live-owner"]
    finally:
        children.stop_owned(grace=2)
        mine.wait(timeout=5)


@pytest.mark.parametrize("state", ["Z", "X", "x"])
def test_an_exited_process_has_no_identity(monkeypatch, state):
    """Zombie and dead (X, shown while a process is reaped) both mean exited."""
    pid = os.getpid()
    alive = children.identity(pid)
    assert alive is not None
    real = children.Path
    stat = Path(f"/proc/{pid}/stat").read_text()
    head, tail = stat.rsplit(")", 1)
    fields = tail.split()
    fields[0] = state
    text = head + ") " + " ".join(fields) + "\n"

    class FakePath(type(real())):
        def read_text(self, *args, **kwargs):
            if str(self) == f"/proc/{pid}/stat":
                return text
            return super().read_text(*args, **kwargs)

    monkeypatch.setattr(children, "Path", FakePath)
    assert children.identity(pid) is None


def test_a_live_owner_whose_executable_was_deleted_keeps_its_groups(tmp_path):
    """INV-11: an owner whose binary is deleted or replaced while it runs is
    still alive; reclaim must not take it for a killed service and stop its
    workers (before 2026-12-12 identity() returned None for it)."""
    binary = tmp_path / "owner-sleep"
    shutil.copy2("/bin/sleep", binary)
    owner = subprocess.Popen([str(binary), "60"], stdin=subprocess.DEVNULL)
    worker = group("sleep 60")
    try:
        deadline = time.monotonic() + scaled(2.5)
        while time.monotonic() < deadline:  # until the copy has exec'd
            who = children.identity(owner.pid)
            if who and who["executable"] == str(binary.resolve()):
                break
            time.sleep(0.05)
        row = children.track(worker, "sam3", "owned-by-deleted-binary")
        rows = json.loads(children._path().read_text())
        for r in rows:
            if r["label"] == "owned-by-deleted-binary":
                r["owner"] = {"pid": owner.pid, "identity": who}
        children._path().write_text(json.dumps(rows))
        binary.unlink()
        assert children.identity(owner.pid) == who
        assert children.reclaim(grace=2) == []
        assert alive(row), "a live owner's worker is left alone"
    finally:
        owner.kill()
        owner.wait()
        children.stop_owned(grace=2)
        if worker.poll() is None:
            os.killpg(worker.pid, 9)
        worker.wait()


REGISTRY_STATES = {
    "missing": None,
    "valid": b"[]",
    "empty": b"",
    "truncated": b'[{"pid": 1, "kind": "sam3"',
    "not-utf8": b"\xff\xfe[]",
}
REGISTRY_OPS = ("track", "untrack", "stop_owned", "reclaim")


@pytest.mark.parametrize("op", REGISTRY_OPS)
@pytest.mark.parametrize("content", REGISTRY_STATES)
def test_a_damaged_registry_is_kept_aside_by_every_writer(tmp_path, content, op):
    """INV-12, every registry state x every operation that rewrites it: a file
    that exists and does not parse is the only record of the groups it lists,
    so its bytes survive in a ``.corrupt-<ns>`` sibling, and the rewritten
    registry parses (before 2026-12-12 it was silently replaced by ``[]``)."""
    before = REGISTRY_STATES[content]
    registry = tmp_path / "processes.json"
    if before is not None:
        registry.write_bytes(before)
    process = group("sleep 60") if op == "track" else None
    try:
        if op == "track":
            assert children.track(process, "sam3", "x", state=tmp_path)
        elif op == "untrack":
            children.untrack(2**22 + 1, state=tmp_path)
        else:
            getattr(children, op)(grace=0.5, state=tmp_path)
    finally:
        if process is not None:
            os.killpg(process.pid, 9)
            process.wait()
    kept = sorted(tmp_path.glob("processes.json.corrupt-*"))
    damaged = content not in ("missing", "valid")
    assert [p.read_bytes() for p in kept] == ([before] if damaged else [])
    rows = json.loads(registry.read_text())
    assert isinstance(rows, list)
    assert len(rows) == (1 if op == "track" else 0)


def test_one_failed_read_of_the_registry_keeps_its_rows(tmp_path, monkeypatch):
    """INV-12 under a one-off read error: before 2026-12-12 the registry was
    read again to decide whether to keep it, that second read succeeded, and
    the rows were rewritten as ``[]`` (review m1). One read decides now."""
    registry = tmp_path / "processes.json"
    before = json.dumps([{"pid": 2**22 + 3, "kind": "sam3", "label": "x"}])
    registry.write_text(before)
    real, seen = Path.read_text, []

    def read_text(self, *args, **kwargs):
        if self == registry and not seen:
            seen.append(1)
            raise OSError(errno.EIO, "Input/output error")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", read_text)
    children.untrack(2**22 + 1, state=tmp_path)
    kept = [registry, *tmp_path.glob("processes.json.corrupt-*")]
    survivors = [p.read_bytes().decode() for p in kept if p.exists()]
    assert before in survivors, survivors


def test_a_reused_pid_is_never_signalled():
    process = group("sleep 60")
    try:
        row = children.track(process, "pilot", "x")
        row["identity"] = {**row["identity"], "start_ticks": str(10**12)}
        assert children.terminate(row, grace=0.5) is False
        assert process.poll() is None
    finally:
        os.killpg(process.pid, 9)
        process.wait()


def test_the_service_lifespan_stops_what_it_started(client):
    process = group()
    row = children.track(process, "sam3", "during-service")
    with client:
        pass  # entering and leaving runs the lifespan once more
    process.wait(timeout=10)
    assert not alive(row)


# --------------------------------------------------------------- model request


class SlowModel(http.server.BaseHTTPRequestHandler):
    """An Ollama that takes a minute to answer, or until the test releases it."""

    release = threading.Event()

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        self.release.wait(60)

    def log_message(self, *args):
        pass


@pytest.fixture
def slow_model():
    # The handler waits on this fixture's own event, and closing the server
    # joins the handler threads, so no request thread outlives the test.
    handler = type("SlowModel", (SlowModel,), {"release": threading.Event()})
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    server.daemon_threads = False
    serving = threading.Thread(target=server.serve_forever, daemon=True)
    serving.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    handler.release.set()
    server.shutdown()
    server.server_close()
    serving.join(timeout=10)


def test_pausing_a_run_cuts_its_model_request(slow_model):
    from levi.inference.ollama import OllamaError
    from levi.inference.transport import _OPEN, OllamaTransport, abort, requests_of

    class Config:
        base_url = slow_model
        allow_localhost = True

    outcome = {}

    def call():
        with requests_of("run-1"):
            began = time.monotonic()
            try:
                OllamaTransport(Config(), timeout=120).request(
                    "POST", "/api/chat", {"model": "m"}
                )
            except OllamaError as exc:
                outcome["error"] = str(exc)
            outcome["seconds"] = time.monotonic() - began

    worker = threading.Thread(target=call)
    worker.start()
    # Wait until the request's socket is registered, then abort once. Polling
    # abort() itself for "is it connected" was a race: abort() also marks the
    # owner stopped, so a call that came before the connection (20 ms is not
    # always enough) cut the request that connected next, the request was over,
    # and every later abort() returned 0 for good ("the request never
    # connected" on CI run 43618551011, and 5 times in 6 runs of this test alone).
    deadline = time.monotonic() + scaled(10)
    while not _OPEN.get("run-1") and time.monotonic() < deadline:
        time.sleep(0.01)
    if not _OPEN.get("run-1"):
        pytest.fail("the request never connected")
    assert abort("run-1") == 1, "the connected request is the one cut"
    worker.join(timeout=scaled(10))
    assert "paused or cancelled" in outcome["error"]
    assert outcome["seconds"] < 5
    assert abort("run-2") == 0, "other runs are not touched"


def test_a_request_after_the_stop_is_cut_at_once(slow_model):
    from levi.inference.ollama import OllamaError
    from levi.inference.transport import _OWNER, OllamaTransport, abort

    class Config:
        base_url = slow_model
        allow_localhost = True

    # Stopped between the control check and the connection.
    token = _OWNER.set("run-3")
    try:
        abort("run-3")
        began = time.monotonic()
        with pytest.raises(OllamaError, match="paused or cancelled"):
            OllamaTransport(Config(), timeout=120).request(
                "POST", "/api/chat", {"model": "m"}
            )
        assert time.monotonic() - began < 5
    finally:
        _OWNER.reset(token)


def test_keep_alive_is_explicit_and_configurable(monkeypatch):
    from levi.inference.ollama import keep_alive

    assert keep_alive() == "2m"
    monkeypatch.setenv("LEVI_OLLAMA_KEEP_ALIVE", "0")
    assert keep_alive() == 0
    monkeypatch.setenv("LEVI_OLLAMA_KEEP_ALIVE", "30s")
    assert keep_alive() == "30s"


# --------------------------------------------------------------------- SAM3


def test_a_sam3_worker_without_progress_is_stopped(tmp_path, monkeypatch):
    from backend import app

    monkeypatch.setenv("LEVI_SAM3_STALL_SECONDS", "1")
    log = tmp_path / "job.log"
    log.write_text("loading\n")
    job_path = tmp_path / "job.json"
    job = {
        "job_id": "20260923-120000-000",
        "status": "running",
        "progress_path": str(tmp_path / "job.progress.json"),
        "log_path": str(log),
    }
    job_path.write_text(json.dumps(job))
    process = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"],
        start_new_session=True,
    )
    children.track(process, "sam3", job["job_id"])
    watcher = threading.Thread(target=app._watch_sam3, args=(process, job_path))
    watcher.start()
    watcher.join(timeout=20)
    assert not watcher.is_alive()
    assert process.poll() is not None
    value = json.loads(job_path.read_text())
    assert value["status"] == "failed"
    assert "no progress" in value["error"]
    assert children.listed() == []


def test_a_finished_sam3_worker_is_left_to_its_job(tmp_path):
    from backend import app

    job_path = tmp_path / "job.json"
    job_path.write_text(
        json.dumps(
            {
                "status": "running",
                "progress_path": str(tmp_path / "p.json"),
                "log_path": str(tmp_path / "l.log"),
            }
        )
    )
    process = subprocess.Popen([sys.executable, "-c", "pass"], start_new_session=True)
    app._watch_sam3(process, job_path)
    assert json.loads(job_path.read_text())["status"] == "running"


def test_what_a_finished_leader_started_is_stopped_when_it_is_forgotten():
    # The leader exits shortly after starting; its child keeps running in the
    # group. (It must still be alive when it is tracked, as a real worker is.)
    process = subprocess.Popen(
        ["/bin/sh", "-c", "sleep 60 & sleep 0.5; exit 0"], start_new_session=True
    )
    row = children.track(process, "pilot", "adapter")
    process.wait(timeout=5)
    left = children._members(row)
    assert left, "the orphaned child is still in the group"
    children.untrack(process.pid, grace=2)
    assert not children._members(row)
    assert children.listed() == []


def test_a_reused_leader_pid_protects_its_new_group():
    process = group("sleep 60")
    try:
        row = children.track(process, "sam3", "x")
        stale = {**row, "identity": {**row["identity"], "start_ticks": "1"}}
        # A live process holds the PID but is not the recorded one.
        assert children._members(stale) == []
    finally:
        os.killpg(process.pid, 9)
        process.wait()
