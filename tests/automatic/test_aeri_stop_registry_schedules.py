"""INV-14 over the real orchestrator: every schedule of one or two operator
stops against a resume and the run after it.

A stop arrives from another thread, so while the run holds its state lock the
stop only registers (the real interleaving). The schedules are every hook point
the resume and the run pass (``crash_hook``: before/after each prepare, commit,
execute, acknowledgement; 34 in this scenario), one stop at each, and every
ordered pair of them. For each schedule, after the runner's safe point:

S1  no stop is reported lost (all were registered after the resume began);
S2  none is left pending;
S3  each one either ended the run (WAIT_HUMAN or COMPLETED, ``operator_stop``)
    or arrived while the run was completing on its own and is noted
    ``stop_command_overtaken``;
S4  a commit consumes only stops whose mark is older than it;
S5  the journal passes ``check_journal``.

Counterexample found with it (2026-12-12): a stop during the last transaction
to COMPLETED (``run_completed``) was accepted, never consumed and stayed
pending for ever (``stop()`` kept answering ``stop_requested``).

Bound: this scenario (one episode, one resume), 34 single and 595 paired
schedules; a pair whose second hook is never reached (the first stop ended
the run sooner) runs as the single schedule. ``test_aeri_stop_registry.py`` keeps the hand-picked cases
(a stop before the resume, ids used again).
"""

import itertools
import threading
import time

import pytest
from aeri_harness import build, committed, config
from conftest import scaled

from levi.automatic import orchestrator as O
from levi.automatic import state_machine as sm


def waiting(tmp_path):
    r = build(tmp_path, cfg=config(episodes=1), policy={"acquire_fails": True})
    assert r.orch.run() == "WAIT_HUMAN"
    r.policy.acquire_fails = False
    return r


def resume_and_run(r):
    found = r.orch.resume(
        "c-1",
        expected_seq=r.orch.journal.next_seq,
        environment_handled=True,
        health_rechecked=True,
    )
    if found.ok:
        r.orch.run()
    r.orch.crash_hook = None
    r.orch.complete_waiting_stop()  # the runner's safe point


def points(tmp_path):
    r = waiting(tmp_path)
    seen = []
    r.orch.crash_hook = seen.append
    resume_and_run(r)
    assert r.orch.state == "COMPLETED"
    return len(seen)


def scheduled(tmp_path, at):
    """Run the scenario with a stop from another thread at each hook index in
    ``at``; return the orchestrator and what the registry did."""
    r = waiting(tmp_path)
    marks, consumed = {}, []
    real_consume = r.orch._consume_stops

    def consume(command_id, committed_seq, **kwargs):
        before = dict(r.orch._stop_marks)
        real_consume(command_id, committed_seq, **kwargs)
        taken = set(before) - set(r.orch._stop_marks)
        consumed.extend((c, before[c], committed_seq) for c in taken)

    r.orch._consume_stops = consume
    count = itertools.count()

    def hook(point):
        index = next(count)
        for n, wanted in enumerate(at):
            if wanted == index:
                command = f"s-{n}"
                thread = threading.Thread(target=r.orch.stop, args=(command,))
                thread.start()
                thread.join(scaled(5))
                assert not thread.is_alive()
                marks[command] = r.orch._stop_marks.get(command)

    r.orch.crash_hook = hook
    resume_and_run(r)
    return r, marks, consumed


def check(r, marks, consumed):
    # A stop after the run has completed is refused (not_running): no entry.
    registered = [c for c, mark in marks.items() if mark is not None]
    notes = [e.note for e in r.orch.journal.events if e.record == "note"]
    assert "stop_command_lost" not in [n.code for n in notes]  # S1
    assert r.orch._stops == {}  # S2
    last = committed(r.orch)[-1]
    overtaken = {
        c
        for n in notes
        if n.code == "stop_command_overtaken"
        for c in n.detail.split(", ")
    }
    for command in registered:  # S3
        ended = last[1] in ("WAIT_HUMAN", "COMPLETED") and last[2] == "operator_stop"
        assert ended or command in overtaken, (command, last)
    for command, mark, seq in consumed:  # S4
        assert mark[1] < seq, (command, mark, seq)
    assert sm.check_journal(r.orch.journal.events) == []  # S5
    for command in registered:
        assert r.orch.stop(command).code in ("repeated", "command_used"), command


@pytest.fixture(autouse=True)
def short_lock_wait(monkeypatch):
    monkeypatch.setattr(O, "STOP_LOCK_WAIT_S", 0.002)


POINTS = 34  # hook calls in the scenario; the single-stop test recounts them


def test_every_single_stop_schedule_keeps_the_registry_invariants(tmp_path):
    total = points(tmp_path / "dry")
    assert total == POINTS, "the scenario changed: update POINTS and the docstring"
    for index in range(total):
        check(*scheduled(tmp_path / f"one-{index}", [index]))


def test_a_stop_while_the_run_completes_on_its_own_is_noted_as_overtaken(tmp_path):
    r = waiting(tmp_path)
    original = r.orch.journal.prepare
    box = {}

    def prepare(to, *args, **kwargs):
        if to == "COMPLETED" and "stop" not in box:
            thread = threading.Thread(
                target=lambda: box.setdefault("stop", r.orch.stop("s-late"))
            )
            thread.start()
            thread.join(scaled(5))
        return original(to, *args, **kwargs)

    r.orch.journal.prepare = prepare
    resume_and_run(r)
    assert box["stop"].code == "stop_requested"
    assert committed(r.orch)[-1][1:] == ("COMPLETED", "run_completed")
    assert r.orch._stops == {} and not r.orch.stop_requested()
    notes = [e.note for e in r.orch.journal.events if e.record == "note"]
    assert any(
        n.code == "stop_command_overtaken" and n.detail == "s-late" for n in notes
    )
    assert r.orch.stop("s-late").code == "repeated"


@pytest.mark.parametrize("first", range(POINTS))
def test_every_pair_of_stop_schedules_keeps_the_registry_invariants(tmp_path, first):
    """Split by the first stop's hook so the 595 pairs spread over workers."""
    for second in range(first, POINTS):
        check(*scheduled(tmp_path / f"two-{second}", [first, second]))


def test_a_stop_that_reads_its_mark_after_completed_is_published_is_refused(
    tmp_path, monkeypatch
):
    """Rereview2 m6: stop() passed its state check before the COMPLETED commit was
    applied and read its mark after the commit was published, so it was registered
    with the commit's own sequence number; the commit's consume (waiting on the
    registry lock) left it, and stop_requested() stayed true for ever. The delay is
    injected in _stop_mark only, where the stop thread can really be descheduled.
    Now the mark is read first and a terminal mark refuses the stop."""
    monkeypatch.setattr(O, "STOP_LOCK_WAIT_S", 0.002)
    r = waiting(tmp_path)
    orch = r.orch
    real_mark, entered, box = orch._stop_mark, threading.Event(), {}

    def published():
        return any(
            e.record == "committed" and e.to_state == "COMPLETED"
            for e in orch.journal.events
        )

    def slow_mark():
        if threading.current_thread().name == "stop-thread":
            entered.set()  # inside stop(), holding the registry lock
            deadline = time.monotonic() + scaled(5)
            while not published() and time.monotonic() < deadline:
                time.sleep(0.001)
        return real_mark()

    orch._stop_mark = slow_mark
    prepare = orch.journal.prepare

    def prepare_then_stop(to, *args, **kwargs):
        event = prepare(to, *args, **kwargs)
        if to == "COMPLETED" and "thread" not in box:
            box["thread"] = threading.Thread(
                target=lambda: box.setdefault("result", orch.stop("s-race")),
                name="stop-thread",
            )
            box["thread"].start()
            assert entered.wait(scaled(5))
        return event

    orch.journal.prepare = prepare_then_stop
    assert orch.resume(
        "c-1",
        expected_seq=orch.journal.next_seq,
        environment_handled=True,
        health_rechecked=True,
    ).ok
    orch.run()
    box["thread"].join(scaled(5))
    assert not box["thread"].is_alive()
    assert committed(orch)[-1][1] == "COMPLETED"
    assert box["result"].code == "not_running" and not box["result"].ok
    assert orch._stops == {} and not orch.stop_requested()
