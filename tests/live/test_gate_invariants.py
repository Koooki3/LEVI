"""INV-08, the live GPU gate (levi/live/gating.py), checked over every row of a
bounded table (L1) rather than a few samples.

A row is a ``gate.json`` content (each field the supervisor writes, each value
it can write, plus the values a clock step or a hand edit leaves), who asks
(the worker or a person) and which ports listen right now. The properties:

S1 every row gives a bool; nothing raises.
S2 with no live supervisor behind the file (stale, future, missing, not a
   number, not finite), the worker is held, and a person is held whenever a
   listed policy port listens: a server that came up after the supervisor
   died is protected.
S3 a fresh file is obeyed: closed exactly when it does not say ``open: true``
   (a missing ``open`` is the documented open).
S4 a dead supervisor's idle file holds no person back when no listed port
   listens (the gate does not turn people away for nothing).
S5 content that is not an object: no supervisor gates anyone (documented).

Before 2026-12-12 S2 failed for an ``updated_at`` far in the future (a clock
that stepped back after the supervisor wrote ``open: true`` and died: open for
as long as the step; now at most ``2 * STALE_S``) and for an infinite one, S1 failed for a non-numeric one
(ValueError out of ``check``), and S3 read ``"open": "false"`` as open.
"""

import itertools

import pytest

from levi.live import gating, gpumgr

NOW = 1_800_000_000.0
P, Q = 8000, 9999  # a configured policy port, and one that is not
OPEN = {"true": True, "false": False, "absent": None, "string-false": "false"}
IDLE = {"true": True, "false": False, "absent": None}
AGE = {
    "fresh": NOW - 5,
    "ahead": NOW + 5,  # a reader that took its time before the write
    "stale": NOW - gating.STALE_S - 40,
    "future": NOW + 3600,
    "absent": None,
    "not-a-number": "x",
    "infinite": float("inf"),
}
PORTS = {"absent": None, "none": [], "configured": [P]}
LISTENING = {"nothing": set(), "configured": {P}, "other": {Q}}
LIVE = {"fresh", "ahead"}  # the rows with a supervisor alive behind them


def rows():
    for o, i, a, p, worker, heard in itertools.product(
        OPEN, IDLE, AGE, PORTS, (False, True), LISTENING
    ):
        gate = {}
        for key, table, name in (
            ("open", OPEN, o),
            ("idle", IDLE, i),
            ("updated_at", AGE, a),
            ("policy_ports", PORTS, p),
        ):
            if table[name] is not None:
                gate[key] = table[name]
        yield (o, i, a, p, worker, heard), gate


def test_the_gate_holds_its_properties_on_every_row(monkeypatch):
    violations = []
    count = 0
    for (o, i, a, p, worker, heard), gate in rows():
        count += 1
        monkeypatch.setattr(gpumgr, "listening_ports", lambda h=heard: LISTENING[h])
        where = f"open={o} idle={i} updated_at={a} ports={p} worker={worker} listening={heard}"
        try:
            result = gating.closed(gate, now=NOW, worker=worker)
        except Exception as e:  # noqa: BLE001 - S1 is "nothing raises"
            violations.append(f"S1 raised {type(e).__name__}: {where}")
            continue
        if type(result) is not bool:
            violations.append(f"S1 not a bool: {where}")
        protected = p == "configured" and heard == "configured"
        if a not in LIVE:
            if worker and not result:
                violations.append(
                    f"S2 worker let through without a supervisor: {where}"
                )
            if not worker and protected and not result:
                violations.append(
                    f"S2 person let through past a listening policy port: {where}"
                )
            if not worker and i == "true" and not protected and result:
                violations.append(f"S4 person held back by an idle dead gate: {where}")
        elif result != (o not in ("true", "absent")):
            violations.append(f"S3 a fresh file not obeyed: {where}")
    assert count == len(OPEN) * len(IDLE) * len(AGE) * len(PORTS) * 2 * len(LISTENING)
    assert not violations, f"{len(violations)} of {count} rows:\n" + "\n".join(
        violations[:20]
    )


@pytest.mark.parametrize("content", [None, "junk", [], 3, [{"open": False}]])
def test_content_that_is_not_an_object_gates_nobody(content):
    """S5, the documented side of a missing or damaged file."""
    assert gating.closed(content, now=NOW) is False


def test_fresh_is_the_one_rule_the_resumer_reads(tmp_path):
    """The resumer used its own copy of the freshness rule (same future-time
    hole); it now asks gating.fresh, so a future file vouches for nothing."""
    from levi.live import jsonio, resumer

    r = resumer.GateResumer(None, None, tmp_path, wall=lambda: NOW)
    jsonio.write(tmp_path / "gate.json", {"open": True, "updated_at": NOW + 3600})
    assert r.gate() is None
    jsonio.write(tmp_path / "gate.json", {"open": True, "updated_at": NOW - 1})
    assert r.gate() is not None
    jsonio.write(tmp_path / "gate.json", {"open": "false", "updated_at": NOW - 1})
    assert r.gate() is None
