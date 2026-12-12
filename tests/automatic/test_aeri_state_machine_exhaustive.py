"""INV-05: the AERI state machine's safety properties over its whole finite
domain (L1), not a random walk.

The domain: every edge of ``TRANSITIONS`` x every transition reason x every
principal x every action kind x command (none, one) x the non-idempotent
flag x step (none, one) x episode role (none, forward, reset): 2,592,000
proposals to ``check_transition``; every non-edge once (it is refused
whatever it carries). For each accepted proposal:

P1 a human state (WAIT_HUMAN, FAULT_LOCKED) is left only into FAULT_LOCKED
   or by an operator's command; never straight back into motion.
P2 motion (FORWARD_ACTIVE, RESET_ACTIVE) is entered only by the
   orchestrator's ``policy_steps``.
P3 a physical action (``policy_steps``, ``home``) carries the
   non-idempotent flag and a step.
P4 an operator moves the run only with a command id.
P5 nothing leaves COMPLETED.
P6 out of FAULT_LOCKED, the journal's own rule (``Replay``) accepts what
   the table accepts: a legal move is never refused by the journal.
P7 the recovery's move (``Journal.recover``, which writes without asking
   the table) is legal from every state but COMPLETED, with an episode
   result exactly when it leaves an episode state (the only case in which
   ``Orchestrator._crash_result`` passes one).
P8 ``Journal.prepare`` of a run journal is called in two places only, the
   orchestrator's ``_tx`` (which asks ``check_transition`` first) and
   ``Journal.recover`` (P7): no state change bypasses the table.

Bound: the contract's enums as they are (16 states, 50 edges, 45 reasons,
12 action kinds, 4 principals); a new state, reason or action widens the
enumeration by itself.
"""

import ast
import itertools
from pathlib import Path
from types import SimpleNamespace

import pytest

from levi.automatic import journal as jl
from levi.automatic import state_machine as sm
from levi.domain import aeri

PRINCIPALS = ("orchestrator", "operator", "safety_guard", "recovery")
ROOT = Path(__file__).resolve().parents[2]


def accepted():
    """Every accepted proposal over the edges, as a tuple of its fields."""
    for (a, b), r, p, k, c, ni, st, role in itertools.product(
        sm.TRANSITIONS,
        aeri.TRANSITION_REASONS,
        PRINCIPALS,
        aeri.ACTION_KINDS,
        (None, "cmd-1"),
        (False, True),
        (None, 1),
        (None, "forward", "reset"),
    ):
        try:
            sm.check_transition(
                a,
                b,
                reason=r,
                principal_kind=p,
                command_id=c,
                action_kind=k,
                non_idempotent=ni,
                step=st,
                episode_role=role,
            )
        except sm.TransitionRefused:
            continue
        yield a, b, r, p, k, c, ni, st, role


@pytest.fixture(scope="module")
def table():
    return list(accepted())


def test_the_enumeration_is_the_whole_domain(table):
    edges = len(sm.TRANSITIONS)
    assert edges == len({(a, b) for a, b, *_ in table}), "every edge accepts something"
    assert len(aeri.TRANSITION_REASONS) * len(aeri.ACTION_KINDS) * edges > 0
    # Every pair that is not an edge is refused as illegal, whatever it carries.
    for a, b in itertools.product(sm.STATES, sm.STATES):
        if (a, b) not in sm.TRANSITIONS:
            with pytest.raises(sm.TransitionRefused) as refused:
                sm.check_transition(
                    a, b, reason="safety_stop", principal_kind="recovery",
                    command_id="cmd-1", action_kind="none", non_idempotent=True,
                    step=1, episode_role="forward",
                )  # fmt: skip
            assert refused.value.code == "E_ILLEGAL"


def test_p1_to_p5_hold_for_every_accepted_proposal(table):
    broken = []
    for a, b, r, p, k, c, ni, st, role in table:
        where = f"{a} -> {b} reason={r} by={p} action={k} command={c} ni={ni} step={st} role={role}"
        if a in sm.HUMAN_STATES and b != "FAULT_LOCKED" and not (p == "operator" and c):
            broken.append("P1 " + where)
        if a in sm.HUMAN_STATES and b in sm.MOTION_STATES:
            broken.append("P1 motion " + where)
        if b in sm.MOTION_STATES and not (k == "policy_steps" and p == "orchestrator"):
            broken.append("P2 " + where)
        if k in sm.NON_IDEMPOTENT_KINDS and not (ni and st is not None):
            broken.append("P3 " + where)
        if p == "operator" and c is None:
            broken.append("P4 " + where)
        if a in sm.TERMINAL:
            broken.append("P5 " + where)
    assert table, "the table accepts something"
    assert not broken, (
        f"{len(broken)} accepted proposals break a property:\n" + "\n".join(broken[:20])
    )


def test_p6_the_journal_accepts_every_legal_way_out_of_fault_locked(table):
    out = [row for row in table if row[0] == "FAULT_LOCKED"]
    assert {row[1] for row in out} == {"PREFLIGHT", "FAULT_LOCKED"}
    for a, b, r, p, k, c, *_ in out:
        event = SimpleNamespace(
            to_state=b,
            authority=SimpleNamespace(principal_kind=p, command_id=c),
            action=SimpleNamespace(kind=k),
        )
        jl.Replay._check_leaving_fault(event)  # raises JournalRefused if not


@pytest.mark.parametrize("state", [s for s in sm.STATES if s not in sm.TERMINAL])
def test_p7_recovery_is_legal_from_every_state_but_completed(state):
    def recover(result):
        return sm.check_transition(
            state, "FAULT_LOCKED", reason="recovery_ambiguous",
            principal_kind="recovery", command_id=None, action_kind="none",
            non_idempotent=False, step=None, episode_result=result,
        )  # fmt: skip

    recover(None)  # the prepared line
    recover(False)  # the commit without a result
    if state in aeri.EPISODE_STATES:
        recover(True)  # the episode the crash cut short
    else:
        with pytest.raises(sm.TransitionRefused):
            recover(True)


def calls_of_prepare(path: Path):
    """(enclosing function, receiver) of every ``<x>.prepare(...)`` call
    whose receiver names a journal."""
    found = []

    class Visitor(ast.NodeVisitor):
        def __init__(self):
            self.where = ["<module>"]  # the innermost enclosing function

        def visit_FunctionDef(self, node):
            self.where.append(node.name)
            self.generic_visit(node)
            self.where.pop()

        visit_AsyncFunctionDef = visit_FunctionDef

        def visit_Call(self, node):
            if isinstance(node.func, ast.Attribute) and node.func.attr == "prepare":
                receiver = ast.unparse(node.func.value)
                if "journal" in receiver or (
                    receiver == "self" and path.name == "journal.py"
                ):
                    found.append((self.where[-1], receiver))
            self.generic_visit(node)

    Visitor().visit(ast.parse(path.read_text()))
    return found


def test_p8_only_tx_and_recover_prepare_a_run_journal():
    sites = []
    for path in sorted((ROOT / "levi").rglob("*.py")):
        if "campaign" in path.parts:  # the campaign journal is another class
            continue
        if path.name == "journal.py" and path.parent.name != "automatic":
            continue
        sites += [
            (str(path.relative_to(ROOT)), fn, receiver)
            for fn, receiver in calls_of_prepare(path)
        ]
    assert sorted(sites) == [
        ("levi/automatic/journal.py", "recover", "self"),
        ("levi/automatic/orchestrator.py", "_tx", "self.journal"),
    ], sites
