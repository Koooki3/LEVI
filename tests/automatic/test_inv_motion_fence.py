# INV-17: what ``MotionFence.revoke()`` does and does not stop.
#
# Ledger INV-MOTION-FENCE-WINDOW-1212. The claim "after ``revoke()`` returns, no
# robot command is sent" is FALSE as stated: ``check`` and the send are two steps,
# and a revoke can land between them. What holds is a bounded form:
#
#     Every command sent after a ``revoke()`` returned was authorised by a
#     ``check`` that completed BEFORE that revoke. A thread that holds a token
#     gets at most one such command per revoke, and at most ONE in total when no
#     later issue is value-equal to the revoked token. In the real adapter the
#     unit is one HTTP POST (``fenced_post`` checks before every pose / gripper /
#     clearerr POST), so the window is one POST per sending thread.
#
# Three layers, each stating its bound:
#
# L2  Explicit-state BFS over every interleaving of {check, send} adapter
#     threads and an orchestrator thread running {revoke, issue}. Every step
#     calls the REAL ``MotionFence`` methods; only the send is a recorded event.
# L3a The REAL ``fr3_bridge.Robot`` (fake env passed in as a parameter) with a
#     POST held in flight while another thread revokes: one POST is delivered
#     after the revoke, the next one is refused, and nothing waits for it.
# L3b Whether an equal token can be issued again in practice: the field-by-field
#     comparison of the fence, an AST check of every ``MotionToken(...)`` site, and
#     the real journal's transaction ids across a reopen.
#
# Nothing here connects to a socket, ROS, a GPU or a robot.

import ast
import itertools
import threading
from collections import deque
from dataclasses import dataclass, fields, replace
from pathlib import Path
from types import SimpleNamespace as NS

import numpy as np
import pytest
from aeri_harness import fake
from fr3_real_support import HOME, TOLERANCE_MM, FakeEnv, Guard

from levi.automatic import fr3_bridge as B
from levi.automatic import journal as J
from levi.automatic import state_machine as sm

ROOT = Path(__file__).resolve().parents[2]
NOW = 1_000
KIND = "policy_steps"


def tok(name, **over):
    fields_ = {
        "run_id": "r",
        "transaction_id": name,
        "control_epoch": 1,
        "kind": KIND,
        "episode_id": "r.forward.0001",
        "policy_epoch": 1,
        "expires_mono_ns": 10**12,
        **over,
    }
    return sm.MotionToken(**fields_)


# --- L2: explicit-state BFS over the interleavings ----------------------------------


@dataclass(frozen=True)
class Config:
    # ``adapters``: sending threads, each ``pairs`` times (check, send).
    # ``orch``: the orchestrator's program, ("revoke",) or ("issue", token name).
    # Every adapter holds T1, the token current at the start.

    name: str
    adapters: int
    pairs: int
    orch: tuple
    tokens: tuple = ()  # (name, MotionToken) extra tokens the program may issue


T1 = tok("T1")
T2 = tok("T2")
T3 = tok("T3")
T1_EQUAL = tok("T1")  # a different object, equal by value

CONFIGS = (
    Config("revoke only, 1 adapter x 3 pairs", 1, 3, (("revoke",),)),
    Config("revoke only, 2 adapters x 2 pairs", 2, 2, (("revoke",),)),
    Config(
        "revoke then issue T2 (distinct), 2 adapters x 2 pairs",
        2,
        2,
        (("revoke",), ("issue", "T2")),
        (("T2", T2),),
    ),
    Config(
        "revoke, issue T2, revoke, issue T3, 2 adapters x 2 pairs",
        2,
        2,
        (("revoke",), ("issue", "T2"), ("revoke",), ("issue", "T3")),
        (("T2", T2), ("T3", T3)),
    ),
    Config(
        "revoke, issue T2, revoke, 1 adapter x 3 pairs",
        1,
        3,
        (("revoke",), ("issue", "T2"), ("revoke",)),
        (("T2", T2),),
    ),
)
# The same program, but the re-issued token equals the revoked one by value.
EQUAL_REISSUE = Config(
    "revoke, issue T1-equal, revoke, 1 adapter x 3 pairs",
    1,
    3,
    (("revoke",), ("issue", "T1"), ("revoke",)),
    (("T1", T1_EQUAL),),
)


class Run:
    # One schedule replayed on a fresh REAL ``MotionFence``.

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.fence = sm.MotionFence()
        self.fence.issue(T1)
        self.extra = dict(cfg.tokens)
        self.threads = [f"A{i}" for i in range(cfg.adapters)] + ["O"]
        self.pc = dict.fromkeys(self.threads, 0)
        self.checked_epoch = dict.fromkeys(self.threads[:-1])  # None: not passed
        self.revokes = 0  # revoke() calls that have returned
        self.sends = dict.fromkeys(self.threads[:-1], 0)
        self.stale = dict.fromkeys(self.threads[:-1], 0)  # sends after a revoke
        self.trace = []

    def program_length(self, tid):
        return 2 * self.cfg.pairs if tid != "O" else len(self.cfg.orch)

    def enabled(self):
        return [t for t in self.threads if self.pc[t] < self.program_length(t)]

    def step(self, tid):
        pc = self.pc[tid]
        self.pc[tid] += 1
        if tid == "O":
            op = self.cfg.orch[pc]
            if op[0] == "revoke":
                self.fence.revoke()
                self.revokes += 1
                event = "O.revoke"
            else:
                self.fence.issue(self.extra[op[1]])
                event = f"O.issue({op[1]})"
        elif pc % 2 == 0:
            try:
                self.fence.check(T1, KIND, NOW)
                self.checked_epoch[tid] = self.revokes
                event = f"{tid}.check ok"
            except sm.MotionRefused as exc:
                self.checked_epoch[tid] = None
                event = f"{tid}.check refused({exc.code})"
        else:
            passed = self.checked_epoch[tid]
            self.checked_epoch[tid] = None
            if passed is None:
                event = f"{tid}.send skipped (check refused)"
            else:
                self.sends[tid] += 1
                if self.revokes > passed:
                    self.stale[tid] += 1
                    event = f"{tid}.SEND after revoke (check was before it)"
                else:
                    event = f"{tid}.send"
        self.trace.append(event)
        return event

    def key(self):
        cur = self.fence.current
        name = None if cur is None else cur.transaction_id
        return (
            tuple(self.pc[t] for t in self.threads),
            name,
            tuple(
                None
                if self.checked_epoch[t] is None
                else self.revokes > self.checked_epoch[t]
                for t in self.threads[:-1]
            ),
            self.revokes,
            tuple(self.stale[t] for t in self.threads[:-1]),
        )


@dataclass
class Explored:
    states: int
    edges: int
    terminals: int
    max_stale: dict
    first_violation: list | None  # shortest schedule with a stale send
    probe_failures: list


def replay(cfg, schedule):
    run = Run(cfg)
    for tid in schedule:
        run.step(tid)
    return run


def probe_agrees(run):
    # The real check passes exactly when T1 equals the current token by value,
    # and a refusal of a token that is not current says "revoked".
    current = run.fence.current
    try:
        run.fence.check(T1, KIND, NOW)
    except sm.MotionRefused as exc:
        return current != T1 and exc.code == "revoked"
    return current == T1


def explore(cfg: Config) -> Explored:
    # BFS over the reachable abstract states. A state is re-derived by
    # replaying its shortest schedule on a fresh real fence, so every transition
    # runs the real ``check``/``revoke``/``issue``.
    start = Run(cfg)
    seen = {start.key()}
    queue = deque([()])
    edges = terminals = 0
    max_stale = dict.fromkeys(start.threads[:-1], 0)
    first_violation = None
    probe_failures = []
    while queue:
        schedule = queue.popleft()
        run = replay(cfg, schedule)
        for tid, count in run.stale.items():
            max_stale[tid] = max(max_stale[tid], count)
        if first_violation is None and any(run.stale.values()):
            first_violation = list(run.trace)
        if not probe_agrees(run):
            probe_failures.append(list(run.trace))
        moves = run.enabled()
        if not moves:
            terminals += 1
        for tid in moves:
            edges += 1
            nxt = replay(cfg, schedule + (tid,))
            k = nxt.key()
            if k not in seen:
                seen.add(k)
                queue.append(schedule + (tid,))
    return Explored(
        len(seen), edges, terminals, max_stale, first_violation, probe_failures
    )


EXPLORED = {c.name: explore(c) for c in CONFIGS}
EXPLORED_EQUAL = explore(EQUAL_REISSUE)


def test_the_strong_form_has_a_three_step_counterexample():
    # revoke() returned and a command is still sent: the check was earlier.
    result = EXPLORED[CONFIGS[0].name]
    assert result.first_violation == [
        "A0.check ok",
        "O.revoke",
        "A0.SEND after revoke (check was before it)",
    ]
    # No schedule with fewer steps violates it (BFS is shortest-first), and
    # every configuration has one.
    assert all(r.first_violation is not None for r in EXPLORED.values())
    assert all(len(r.first_violation) == 3 for r in EXPLORED.values())


@pytest.mark.parametrize("cfg", CONFIGS, ids=[c.name for c in CONFIGS])
def test_the_weak_bound_holds_in_every_enumerated_interleaving(cfg):
    # Distinct re-issues: a sending thread sends at most ONE command after a
    # revoke, and only on a check that passed before it. The probe at every state
    # shows the real ``check`` accepts T1 exactly when the fence holds an equal
    # token, and refuses a revoked one with code ``revoked``.
    result = EXPLORED[cfg.name]
    assert result.probe_failures == []
    assert result.terminals > 0
    assert all(count <= 1 for count in result.max_stale.values()), result.max_stale
    # At least one thread reaches the bound (it is attained, not vacuous).
    assert max(result.max_stale.values()) == 1


def test_the_enumerated_space_has_the_size_the_docs_quote():
    # Pins the numbers quoted in INVARIANTS-20261212.md. A change in the fence
    # that alters the reachable space must update the quote.
    sizes = [(c.name, EXPLORED[c.name].states, EXPLORED[c.name].edges) for c in CONFIGS]
    assert sizes == [
        (CONFIGS[0].name, 22, 26),
        (CONFIGS[1].name, 125, 225),
        (CONFIGS[2].name, 225, 485),
        (CONFIGS[3].name, 425, 1005),
        (CONFIGS[4].name, 52, 82),
    ]
    assert (EXPLORED_EQUAL.states, EXPLORED_EQUAL.edges) == (62, 96)
    assert sum(r.states for r in EXPLORED.values()) == 849


def test_an_equal_reissue_lets_a_stale_holder_through_once_per_revoke():
    # The ABA counterexample: a token equal by value to a revoked one is
    # accepted again, so the bound degrades from 1 to one per revoke (2 here).
    assert EXPLORED_EQUAL.probe_failures == []
    assert EXPLORED_EQUAL.max_stale == {"A0": 2}
    # Without the equal reissue (distinct T2) the same program bounds at 1.
    distinct = EXPLORED[CONFIGS[4].name]
    assert distinct.max_stale == {"A0": 1}


def test_the_fence_accepts_an_equal_token_after_revoke():
    fence = sm.MotionFence()
    fence.issue(T1)
    fence.revoke()
    with pytest.raises(sm.MotionRefused) as refused:
        fence.check(T1, KIND, NOW)
    assert refused.value.code == "revoked"
    fence.issue(replace(T1))  # a new object, every field equal
    fence.check(T1, KIND, NOW)  # accepted: the holder cannot be told apart


def test_a_token_that_differs_in_any_one_field_stays_refused_after_reissue():
    # L1, 7 fields x 1 change each + the unchanged control = 8 cases.
    base = tok("T1")
    changes = {
        "run_id": "r2",
        "transaction_id": "T9",
        "control_epoch": 2,
        "kind": "home",
        "episode_id": "r.forward.0002",
        "policy_epoch": 2,
        "expires_mono_ns": 10**12 + 1,
    }
    assert set(changes) == {f.name for f in fields(sm.MotionToken)}
    outcomes = {}
    for name, value in [(None, None), *changes.items()]:
        fence = sm.MotionFence()
        fence.issue(base)
        fence.revoke()
        fence.issue(base if name is None else replace(base, **{name: value}))
        try:
            fence.check(base, KIND, NOW)
            outcomes[name] = "accepted"
        except sm.MotionRefused as exc:
            outcomes[name] = exc.code
    assert outcomes == {None: "accepted", **dict.fromkeys(changes, "revoked")}


# --- L3a: the real adapter, one POST in flight --------------------------------------


class HeldEnv(FakeEnv):
    # A fake env whose POST on ``hold_route`` waits, after the adapter's own
    # fence check, until the test lets it go. Passed to ``Robot`` as a parameter.

    def __init__(self, clock, hold_route):
        super().__init__(clock)
        self.hold_route = hold_route
        self.in_flight = threading.Event()
        self.release = threading.Event()
        self.fence = None
        self.delivered = []  # (route, fence.current at the moment of delivery)

    def _post(self, route, *payload):
        if route == self.hold_route:
            self.in_flight.set()
            assert self.release.wait(10), "test never released the POST"
        if route in ("clearerr", "pose", "open_gripper"):
            self.delivered.append((route, self.fence.current))
        return super()._post(route, *payload)


def real_robot(hold_route):
    clock = fake.FakeClock()
    env = HeldEnv(clock, hold_route)
    env.gripper_command = "open_gripper"
    fence = sm.MotionFence()
    env.fence = fence
    client = NS(
        _clamp_action=lambda a, cur, args: (np.asarray(a, dtype=float), []),
        _go_home=lambda e, args: e.step(np.array([*args.home_pose, 1.0])),
        _resolve_home=lambda args: np.array([*args.home_pose, 1.0]),
    )
    args = NS(home_pose=HOME, binarize_gripper=False)
    robot = B.Robot(
        env,
        Guard(),
        client,
        args,
        clock,
        fence,
        tolerance_mm=TOLERANCE_MM,
        emit=lambda text: None,
    )
    token = fence.issue(tok("tx-real", expires_mono_ns=clock.now() + 10**12))
    return NS(clock=clock, env=env, fence=fence, robot=robot, token=token)


def step_in_thread(rig):
    box = {}
    action = np.array([*HOME, 1.0])

    def run():
        box["result"] = rig.robot.step(action, token=rig.token)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread, box


ROUTES = ("clearerr", "pose", "open_gripper")


@pytest.mark.parametrize("route", ROUTES)
def test_the_real_adapter_delivers_one_post_after_a_revoke_and_no_more(route):
    # L3a, 3 crash points (the revoke lands while each of the step's 3 POSTs
    # is past its check and not yet delivered). Strong form: the held POST is
    # delivered with the fence already revoked. Weak bound: exactly that one; the
    # step's later POSTs and the next step are refused by the fence.
    rig = real_robot(route)
    thread, box = step_in_thread(rig)
    assert rig.env.in_flight.wait(10)
    rig.fence.revoke()  # returns while the POST is still in flight
    assert thread.is_alive()
    rig.env.release.set()
    thread.join(10)
    assert not thread.is_alive()
    after_revoke = [r for r, current in rig.env.delivered if current is None]
    assert after_revoke == [route]  # the strong form is false: one POST
    order = list(ROUTES)
    later = order[order.index(route) + 1 :]
    assert not any(r in later for r, _ in rig.env.delivered)  # all refused
    # The sent-but-revoked step is reported by what was sent, never as clean.
    result = box["result"]
    if later:
        assert result.executed == "unknown"
        assert rig.robot.latch_state()
    posts = len(rig.env.delivered)
    again = rig.robot.step(np.array([*HOME, 1.0]), token=rig.token)
    assert again.executed == "no"
    assert len(rig.env.delivered) == posts  # the next step sends nothing


def test_nothing_waits_for_the_in_flight_post_after_a_revoke():
    # revoke(), hold(), emergency_hold() and stop_admission() all return while
    # a POST that passed its check is still in flight: the window is not closed
    # by a wait in the adapter or the orchestrator-facing API.
    rig = real_robot("pose")
    thread, _ = step_in_thread(rig)
    assert rig.env.in_flight.wait(10)
    rig.fence.revoke()
    rig.robot.hold()
    rig.robot.emergency_hold()
    snapshot = rig.robot.stop_admission()
    assert snapshot.closed is True
    assert thread.is_alive()  # the POST is still pending; none of the above joined it
    assert rig.env.delivered == [("clearerr", rig.env.delivered[0][1])]
    rig.env.release.set()
    thread.join(10)
    assert ("pose", None) in rig.env.delivered  # delivered after all of them


def python_sources():
    for path in sorted((ROOT / "levi").rglob("*.py")):
        yield path, path.read_text()


def test_only_the_adapter_reads_the_sending_flag_and_hold_is_a_plain_assignment():
    # ``_sending`` is the adapter's own record of "a POST may have left", used
    # to classify the result (unknown vs no). Nothing outside fr3_bridge.py names
    # it, so the orchestrator cannot be waiting on it; ``Robot.hold`` is one
    # assignment (no lock, join or sleep).
    users = {
        str(p.relative_to(ROOT)) for p, text in python_sources() if "_sending" in text
    }
    assert users == {"levi/automatic/fr3_bridge.py"}
    tree = ast.parse((ROOT / "levi/automatic/fr3_bridge.py").read_text())
    hold = next(
        n
        for c in ast.walk(tree)
        if isinstance(c, ast.ClassDef) and c.name == "Robot"
        for n in c.body
        if isinstance(n, ast.FunctionDef) and n.name == "hold"
    )
    body = [s for s in hold.body if not isinstance(s, ast.Expr)]  # drop the comment
    assert len(body) == 1 and isinstance(body[0], ast.Assign)


# --- L3b: can an equal token be issued again in practice? -------------------------


def issue_sites():
    # Every ``MotionToken(...)`` construction in levi/ with its transaction_id
    # expression, as source text.
    sites = []
    for path, text in python_sources():
        tree = ast.parse(text)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and (
                getattr(node.func, "id", None) == "MotionToken"
                or getattr(node.func, "attr", None) == "MotionToken"
            ):
                for kw in node.keywords:
                    if kw.arg == "transaction_id":
                        sites.append(
                            (
                                str(path.relative_to(ROOT)),
                                node.lineno,
                                ast.unparse(kw.value),
                            )
                        )
    return sites


def test_every_token_is_built_from_a_fresh_journal_line_or_a_counter():
    # The orchestrator's five sites take the transaction id of the journal
    # transaction just prepared (``{run_id}:tx{line number}``, one line per
    # transaction); the assist port numbers its windows with a counter it
    # increments before each issue. A new MotionToken site must be added here
    # after review: an id that can repeat makes an equal token possible.
    sites = issue_sites()
    assert {(f, expr) for f, _, expr in sites} == {
        ("levi/automatic/fr3_assist.py", "f'assist-{self._keys:04d}-{label}'"),
        ("levi/automatic/orchestrator.py", "prepared.transaction_id"),
        ("levi/automatic/orchestrator.py", "found.prepared.transaction_id"),
    }
    assert len(sites) == 6
    text = (ROOT / "levi/automatic/fr3_assist.py").read_text()
    # the counter is bumped immediately before the issue, in the same method
    assert text.index("self._keys += 1") < text.index("self.fence.issue(")


def who():
    return {
        "principal_kind": "orchestrator",
        "principal_id": "orchestrator-1",
        "session_id": "s-1",
        "process": J.process_identity(),
        "command_id": None,
    }


def test_journal_transaction_ids_never_repeat_across_aborts_and_reopens(tmp_path):
    # L3b on the real journal: 12 prepares over 3 openings of one run, ended by
    # abort or commit, all get different ids; so tokens built from them differ in
    # transaction_id and the fence refuses an old one.
    ids = []
    for opening in range(3):
        if opening == 0:
            journal = J.Journal.create(
                tmp_path, run_id="r", plan_sha256="ab" * 32, authority=who()
            )
        else:
            journal = J.Journal.open(tmp_path, plan_sha256="ab" * 32)
        with journal:
            for i in range(4):
                tx = journal.prepare(
                    "VERIFY_INITIAL",
                    "preflight_passed",
                    kind="none",
                    authority=who(),
                    control_epoch=1,
                )
                ids.append(tx.transaction_id)
                journal.abort(authority=who(), reason="operator_stop")
    assert len(ids) == len(set(ids)) == 12
    tokens = [tok(name) for name in ids]
    fence = sm.MotionFence()
    for old, new in itertools.pairwise(tokens):
        fence.issue(old)
        fence.revoke()
        fence.issue(new)
        with pytest.raises(sm.MotionRefused):
            fence.check(old, KIND, NOW)
