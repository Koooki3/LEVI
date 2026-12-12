"""levi/live/jsonio.py invariants (2026-12-12 invariant audit).

INV-06: ``update`` never destroys a file it cannot parse: the bytes are kept as
``<name>.corrupt-<ns>`` before the default is written.

INV-07: concurrent ``append_line`` calls with rotation lose no line and never
rotate a file that was not over ``max_bytes``. Two layers:
- L2, a finite-state model of the protocol, explored over every interleaving of
  2 and 3 writers (bounded: one line each, rotation after 1 line, 3 generations).
  It proves the protocol as modelled within that bound, not the Python code; the
  model of the code before the fix is the negative control and must fail.
- L3, the real function on the schedule that broke the old code (one writer
  paused inside its rotation while another appends), plus several processes.
"""

import errno
import json
import multiprocessing
import os
import pathlib
import threading
import time
from collections import deque

import pytest

from levi.live import config as live_config
from levi.live import jsonio

# ---------------------------------------------------------------- INV-06


def test_update_keeps_a_file_it_cannot_parse(tmp_path):
    path = tmp_path / "state.json"
    damaged = b'{"excluded": ["ep_0001", "ep_00'
    path.write_bytes(damaged)
    value = jsonio.update(path, lambda v: v.update(excluded=[]), default=dict)
    assert value == {"excluded": []}
    kept = list(tmp_path.glob("state.json.corrupt-*"))
    assert len(kept) == 1 and kept[0].read_bytes() == damaged


def test_update_of_a_missing_or_good_file_keeps_nothing_aside(tmp_path):
    path = tmp_path / "state.json"
    assert jsonio.update(path, lambda v: v.update(a=1), default=dict) == {"a": 1}
    assert jsonio.update(path, lambda v: v.update(b=2), default=dict) == {
        "a": 1,
        "b": 2,
    }
    assert not list(tmp_path.glob("*.corrupt-*"))


def failing_once(monkeypatch, target, call):
    """Path.read_text raises EIO on the ``call``-th read of ``target`` only."""
    real, seen = pathlib.Path.read_text, []

    def read_text(self, *args, **kwargs):
        if self == target:
            seen.append(1)
            if len(seen) == call:
                raise OSError(errno.EIO, "Input/output error")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(pathlib.Path, "read_text", read_text)


@pytest.mark.parametrize("call", [1, 2])
def test_one_failed_read_never_loses_the_rows(tmp_path, monkeypatch, call):
    """INV-06 under a one-off read error at either read update() could make:
    the rows survive in the file or in a ``.corrupt-<ns>`` sibling. Before
    2026-12-12 update() read twice; a good first read then a failed second one
    wrote the default over the only copy (review m1)."""
    path = tmp_path / "state.json"
    path.write_text(json.dumps({"excluded": ["ep_0001"]}))
    failing_once(monkeypatch, path, call)
    jsonio.update(path, lambda v: v.update(seen=True), default=dict)
    kept = [path, *tmp_path.glob("state.json.corrupt-*")]
    survivors = [json.loads(p.read_bytes()) for p in kept if p.exists()]
    assert any(v.get("excluded") == ["ep_0001"] for v in survivors), survivors


def test_a_file_removed_before_it_is_kept_aside_gives_the_default(
    tmp_path, monkeypatch
):
    """Rereview n1: a damaged file deleted between the failed read and the move
    aside is simply missing; the move used to raise FileNotFoundError."""
    path = tmp_path / "state.json"
    path.write_bytes(b'{"a": ')
    real = os.replace

    def replace(src, dst):
        if str(dst).startswith(f"{path}.corrupt-"):
            os.unlink(src)
        return real(src, dst)

    monkeypatch.setattr(jsonio.os, "replace", replace)
    assert jsonio.update(path, lambda v: v.update(b=1), default=dict) == {"b": 1}
    assert json.loads(path.read_text()) == {"b": 1}


@pytest.mark.parametrize("max_bytes", [0, -1, -(2**20)])
def test_a_size_of_zero_or_less_never_rotates(tmp_path, monkeypatch, max_bytes):
    """append_line ends and writes its line for any max_bytes; below 0 every
    file, even an empty one, was over the limit and it rotated for ever (m5)."""
    path = tmp_path / "events.jsonl"
    path.write_text('{"a": 1}\n')
    replaced = []

    def replace(src, dst):
        replaced.append(dst)
        assert len(replaced) < 20, "append_line keeps rotating"

    monkeypatch.setattr(jsonio.os, "replace", replace)
    jsonio.append_line(path, {"b": 2}, max_bytes=max_bytes)
    assert replaced == []
    assert path.read_text() == '{"a": 1}\n{"b": 2}\n'


def test_a_negative_log_size_is_refused():
    config = live_config.Config()
    config.validate()
    config.resources.log_max_mb = -1
    with pytest.raises(ValueError, match="resources.log_max_mb must be >= 0"):
        config.validate()


# ---------------------------------------------------------------- INV-07, L2 model

MAX, KEEP = 1, 3  # rotate a file holding more than one line; .1 and .2 kept


def _initial(writers):
    # one oversized current file "log" (inode 0, two old lines)
    return {
        "fs": {"log": 0},
        "lines": {0: ("old", "old")},
        "locks": {},
        "pc": tuple(0 for _ in range(writers)),
        "h": tuple(None for _ in range(writers)),
        "next": 1,
        "bad": None,
        "rotated": (),  # sizes of the files rotated, in order
    }


def _freeze(st):
    return (
        tuple(sorted(st["fs"].items())),
        tuple(sorted(st["lines"].items())),
        tuple(sorted(st["locks"].items())),
        st["pc"],
        st["h"],
        st["next"],
        st["bad"],
        st["rotated"],
    )


def _thaw(st):
    return {
        **st,
        "fs": dict(st["fs"]),
        "lines": dict(st["lines"]),
        "locks": dict(st["locks"]),
    }


def _shift(st):
    for n in range(KEEP - 1, 0, -1):
        if f"log.{n}" in st["fs"]:
            st["fs"][f"log.{n + 1}"] = st["fs"].pop(f"log.{n}")
    st["fs"].pop(f"log.{KEEP + 1}", None)


def _open(st, w):
    if "log" not in st["fs"]:
        st["fs"]["log"] = st["next"]
        st["lines"][st["next"]] = ()
        st["next"] += 1
    return st["fs"]["log"]


def _set(st, w, pc, h="keep"):
    pcs = list(st["pc"])
    pcs[w] = pc
    st["pc"] = tuple(pcs)
    if h != "keep":
        hs = list(st["h"])
        hs[w] = h
        st["h"] = tuple(hs)


def step_fixed(st, w):
    """One atomic step of writer w in append_line as fixed; None if blocked."""
    pc, h = st["pc"][w], st["h"][w]
    st = _thaw(st)
    if pc == 0:  # path.open("a")
        _set(st, w, 1, _open(st, w))
    elif pc == 1:  # flock(handle)
        if st["locks"].get(h) not in (None, w):
            return None
        st["locks"][h] = w
        _set(st, w, 2)
    elif pc == 2:  # compare the inode at path with the one held
        if st["fs"].get("log") != h:
            del st["locks"][h]
            _set(st, w, 0, None)
        elif len(st["lines"][h]) > MAX:  # rotate under the lock, then retry
            st["rotated"] += (len(st["lines"][h]),)
            _shift(st)
            st["fs"]["log.1"] = st["fs"].pop("log")
            del st["locks"][h]
            _set(st, w, 0, None)
        else:
            st["lines"][h] += (f"w{w}",)
            del st["locks"][h]
            _set(st, w, 9, None)
    else:
        return None
    return st


def step_old(st, w):
    """append_line before 2026-12-12: size check and rotation outside any lock."""
    pc, h = st["pc"][w], st["h"][w]
    st = _thaw(st)
    if pc == 0:  # path.exists() and stat().st_size > max_bytes
        big = "log" in st["fs"] and len(st["lines"][st["fs"]["log"]]) > MAX
        _set(st, w, 1 if big else 3)
    elif pc == 1:  # move .1 -> .2 ...
        _shift(st)
        _set(st, w, 2)
    elif pc == 2:  # os.replace(path, path.1)
        if "log" not in st["fs"]:
            st["bad"] = f"writer {w}: FileNotFoundError in os.replace, its line is lost"
            _set(st, w, 9)
            return st
        st["rotated"] += (len(st["lines"][st["fs"]["log"]]),)
        st["fs"]["log.1"] = st["fs"].pop("log")
        _set(st, w, 3)
    elif pc == 3:
        _set(st, w, 4, _open(st, w))
    elif pc == 4:
        if st["locks"].get(h) not in (None, w):
            return None
        st["locks"][h] = w
        st["lines"][h] += (f"w{w}",)
        del st["locks"][h]
        _set(st, w, 9, None)
    else:
        return None
    return st


def violations(step, writers):
    """Every reachable state, breadth first; returns (states seen, violations)."""
    start = _initial(writers)
    seen = {_freeze(start)}
    queue = deque([start])
    found = []
    while queue:
        st = queue.popleft()
        if st["bad"]:
            found.append(st["bad"])
            continue
        if any(size <= MAX for size in st["rotated"]):
            found.append(f"rotated a file that was not over the limit: {st['rotated']}")
            continue
        moves = [s for w in range(writers) if (s := step(st, w)) is not None]
        if not moves:
            if any(pc != 9 for pc in st["pc"]):
                found.append(f"deadlock at {st['pc']}")
            written = sorted(
                x for lines in st["lines"].values() for x in lines if x != "old"
            )
            if written != sorted(f"w{w}" for w in range(writers)):
                found.append(f"lines {written} after {writers} writers")
            continue
        for nxt in moves:
            key = _freeze(nxt)
            if key not in seen:
                seen.add(key)
                queue.append(nxt)
    return len(seen), found


@pytest.mark.parametrize("writers", [2, 3])
def test_model_of_append_line_has_no_violation_in_any_interleaving(writers):
    states, found = violations(step_fixed, writers)
    assert (
        states == {2: 40, 3: 238}[writers]
    )  # every reachable state (counted 2026-12-12)
    assert not found, found[:3]


def test_model_of_the_old_append_line_finds_the_race():
    """Negative control: the same exploration finds the 2026-12-12 counterexample."""
    _, found = violations(step_old, 2)
    assert any("FileNotFoundError" in f for f in found), found[:3]


# ---------------------------------------------------------------- INV-07, L3 real code


def _lines(tmp_path):
    out = []
    for f in sorted(tmp_path.glob("audit.jsonl*")):
        out += [json.loads(x)["who"] for x in f.read_text().splitlines()]
    return out


def test_a_writer_paused_inside_its_rotation_does_not_race_another(
    tmp_path, monkeypatch
):
    path = tmp_path / "audit.jsonl"
    path.write_text("".join(json.dumps({"who": "old"}) + "\n" for _ in range(20)))
    paused, other_started = threading.Event(), threading.Event()
    real_replace = os.replace

    def replace(src, dst):
        if threading.current_thread().name == "A" and not paused.is_set():
            paused.set()
            other_started.wait(5)
            time.sleep(0.3)  # the other writer runs now, if nothing holds it back
        return real_replace(src, dst)

    monkeypatch.setattr(jsonio.os, "replace", replace)
    errors = []

    def write(who):
        if who == "B":
            paused.wait(5)
            other_started.set()
        try:
            jsonio.append_line(path, {"who": who}, max_bytes=100, keep=5)
        except Exception as exc:  # noqa: BLE001 - the test reports any failure
            errors.append(f"{who}: {exc!r}")

    threads = [threading.Thread(target=write, args=(w,), name=w) for w in "AB"]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert not errors, errors
    got = _lines(tmp_path)
    assert sorted(x for x in got if x != "old") == ["A", "B"]
    # keep=5, so no generation may go: before the fix A's late os.replace put B's
    # fresh file over the rotated one and the 20 old lines were gone, silently
    assert got.count("old") == 20
    assert len(list(tmp_path.glob("audit.jsonl.*"))) == 1  # rotated once, not twice


def _writer(path, who, n):
    for i in range(n):
        jsonio.append_line(path, {"who": f"{who}-{i}"}, max_bytes=400, keep=1000)


def test_several_processes_lose_no_line(tmp_path):
    path = tmp_path / "audit.jsonl"
    ctx = multiprocessing.get_context("fork")
    procs = [ctx.Process(target=_writer, args=(path, w, 60)) for w in range(4)]
    for p in procs:
        p.start()
    for p in procs:
        p.join(60)
    assert all(p.exitcode == 0 for p in procs), [p.exitcode for p in procs]
    got = _lines(tmp_path)
    assert sorted(got) == sorted(f"{w}-{i}" for w in range(4) for i in range(60))
