# INV-16 (INV-PHASE-ROW0-AHEAD-STALE-1212): PhaseEngine._row0_ahead and a gripper value learned late.
#
# The doubt: ``_row0_ahead`` is set once, at install, as ``o > s - _SNAP`` ("row 0 not issued yet"). If the commanded
# gripper value is learned only after the phase has passed row 0, ``_rebuild`` would still read the stale True and add a
# dead g = 0 entry to ``_G``, which ``_win`` and ``_barrier`` apply to the rows ahead of the phase.
#
# Two tests drive the real engine through its public API only (private state is read, never set):
#
# * ``test_late_gripper_cannot_follow_a_phase_advance``: bounded exhaustive over every sequence of 12 engine operations
#   (set_chunk, append, swap, replan, splice_plain, ticks with a finite and with a non-finite pose, rejected, executed,
#   reset, new_episode). At every commit that advances the phase the gripper value is already known and row 0 is already
#   decided; and every decision taken in ``begin`` reads a flag equal to ``o > s - _SNAP`` at that moment. So the
#   engine has no state "phase past row 0, gripper unknown" for the flag to go stale in.
# * ``test_late_known_gripper_leaves_the_windows_ahead_unchanged``: identity oracle. The only way to make the gripper
#   value known late with the public API is to start the run with ticks whose measured pose is not finite (the engine
#   learns the gripper from the measured pose; such a commit raises and does not move the phase), with appends arriving
#   meanwhile. That run and the run where the value is known from the first tick must issue identical targets, phases,
#   gripper commands and identical change rows / windows from the first finite tick on.

import itertools
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
import phase
from phase import Measured, PhaseEngine, PhaseParams
from test_phase import DT, PerfectArm, b_of, make_master

OPS = (
    "set",
    "app",
    "swap_now",
    "swap_old",
    "replan",
    "splice",
    "tick",
    "tick_nan",
    "tick_rej",
    "reset",
    "new_episode",
    "executed",
)
# Domain of the exhaustive sequence test: 12 operations ** DEPTH sequences, two parameter sets.
DEPTH = 4
PARAM_SETS = (
    PhaseParams(lambda_max=2.5, w_pre_close=10),
    PhaseParams(lambda_max=2.5, w_pre_close=10, swap_reanchor=True, lead=True),
)
SEQUENCES = len(OPS) ** DEPTH * len(PARAM_SETS)


def _rows(master, n, h, change_at):
    # h rows of the master path, open, closing from row `change_at` on (None: no change).
    rows = master[n * 2 : n * 2 + h].copy()
    rows[:, 6] = 1.0
    if change_at is not None:
        rows[change_at:, 6] = 0.0
    return rows


class _Run:
    # One engine plus the bookkeeping the sequence test reports.

    def __init__(self, params):
        self.master = make_master(80, seed=4, step=0.004)
        self.eng = PhaseEngine(params)
        self.pose = self.master[0].copy()
        self.pose[6] = 1.0
        self.t = 0
        self.n = 0
        self.advanced_unknown = []  # commits that moved the phase before row 0 was decided
        self.stale_at_decision = []  # decisions in begin that read a flag different from o > s - _SNAP
        self.late_decisions = 0  # decisions in begin with the gripper value unknown before it (non-vacuity)

    def tick(self, finite, reject):
        eng = self.eng
        pose = self.pose if finite else np.full(7, np.nan, np.float32)
        m = Measured(pose, None, self.t * DT)
        self.t += 1
        was_unknown = not eng._g_known()
        undecided = eng._row0_change is None
        eng.begin(m, None)
        if undecided and eng._row0_change is not None:
            if was_unknown:
                self.late_decisions += 1
            if eng._row0_ahead != (eng._o > eng._s - phase._SNAP):
                self.stale_at_decision.append(eng._row0_ahead)
        s0, known, decided = eng._s, eng._g_known(), eng._row0_change is not None
        try:
            out = eng.commit()
        except (
            RuntimeError
        ):  # no previous target to hold: the first pose was not finite
            return
        if eng._s > s0 + 1e-12 and not (known and decided):
            self.advanced_unknown.append((known, decided))
        if reject:
            eng.rejected()
            return
        eng.executed(out.target)
        self.pose = out.target.copy()
        self.pose[6] = float(b_of(out.target[6]))

    def op(self, name):
        eng = self.eng
        self.n += 1
        rows = _rows(self.master, self.n, 5, 0 if self.n % 2 else 2)
        if name in ("tick", "tick_nan", "tick_rej"):
            self.tick(finite=name != "tick_nan", reject=name == "tick_rej")
            return
        calls = {
            "set": lambda: eng.set_chunk(rows, "sync"),
            "app": lambda: eng.append(rows),
            "swap_now": lambda: eng.swap(rows, eng._s),
            "swap_old": lambda: eng.swap(rows, eng._s - 1.0),
            "replan": lambda: eng.replan(rows),
            "splice": lambda: eng.splice_plain(
                rows, Measured(self.pose, None, self.t * DT), 4
            ),
            "reset": eng.reset,
            "new_episode": eng.new_episode,
            "executed": lambda: eng.executed(self.pose),
        }
        try:
            calls[name]()
        except RuntimeError:  # append without a plan, and the like
            pass


def test_late_gripper_cannot_follow_a_phase_advance():
    sequences = late = 0
    violations = []
    for params in PARAM_SETS:
        for seq in itertools.product(OPS, repeat=DEPTH):
            run = _Run(params)
            for name in seq:
                run.op(name)
            sequences += 1
            late += run.late_decisions
            if run.advanced_unknown or run.stale_at_decision:
                violations.append((seq, run.advanced_unknown, run.stale_at_decision))
    assert sequences == SEQUENCES == 41472
    assert not violations, violations[:3]
    # non-vacuity: sequences in which the gripper value was unknown and then decided inside begin exist
    assert late > 0, "no sequence learned the gripper value late; the domain is vacuous"


def _chunk_sequence(h, every, change_at, g0, appends):
    # First chunk (closing from `change_at` against open g0 = 1, or opening against closed g0 = 0) and the appended
    # chunks, which continue the last gripper bit.
    master = make_master(h * (appends + 3) + 4, seed=4, step=0.004)
    first = master[:h].copy()
    first[:, 6] = float(g0)
    if change_at is not None:
        first[change_at:, 6] = float(1 - g0)
    nxt = [master[h * (i + 1) : h * (i + 2)].copy() for i in range(appends)]
    for rows in nxt:
        rows[:, 6] = first[-1, 6]
    pose = first[0].copy()
    pose[6] = float(g0)
    return first, nxt, pose


def _observe(eng, out):
    return (
        out.target.tobytes(),
        out.s,
        out.u,
        out.e,
        out.lam,
        out.binding,
        out.hold,
        None if out.grip_event is None else out.grip_event["kind"],
        tuple(eng._G),
        tuple(sorted(eng._pre.items())),
        tuple(eng._win),
    )


def _run(h, every, change_at, g0, k_late, pre_appends, appends):
    # Drive set_chunk, `pre_appends` appends, `k_late` ticks with a non-finite pose (gripper value unknown, k_late = 0
    # for none), then finite ticks with an append after every `every` ticks. Returns (engine states, per-tick records).
    first, nxt, pose = _chunk_sequence(h, every, change_at, g0, appends + pre_appends)
    eng = PhaseEngine(PhaseParams(lambda_max=2.5, w_pre_close=10))
    arm = PerfectArm(pose)
    eng.set_chunk(first, "sync")
    nan = np.full(7, np.nan, np.float32)
    pending = list(nxt)
    unknown_after_setup = not eng._g_known()
    for i in range(max(k_late, pre_appends)):
        if i < k_late:
            s0 = eng._s
            eng.begin(Measured(nan, None, (i - k_late) * DT), None)
            try:
                eng.commit()
                raise AssertionError("a commit with no known last target must raise")
            except RuntimeError:
                pass
            assert eng._s == s0 and not eng._g_known()
        if i < pre_appends:
            eng.append(pending.pop(0))
    records, decided = [], None
    for tick in range(every * appends):
        m = Measured(arm.pose(), None, tick * DT)
        if eng.begin(m, None).past_end:
            break
        if decided is None:
            decided = (
                eng._g_known(),
                eng._row0_ahead,
                eng._row0_change,
                eng._s - eng._o,
            )
        out = eng.commit()
        arm.step(out.target)
        eng.executed(out.target)
        records.append(_observe(eng, out))
        if (tick + 1) % every == 0 and pending:
            eng.append(pending.pop(0))
    return unknown_after_setup, decided, records


def test_late_known_gripper_leaves_the_windows_ahead_unchanged():
    cases = late_cases = row0_cases = 0
    for h, every, k_late, pre_appends, g0 in itertools.product(
        range(1, 7), range(1, 8), (1, 3), (0, 2), (1, 0)
    ):
        for change_at in (None, *range(h)):
            known = _run(h, every, change_at, g0, 0, pre_appends, 8)
            late = _run(h, every, change_at, g0, k_late, pre_appends, 8)
            ctx = (h, every, k_late, pre_appends, g0, change_at)
            assert known[2] == late[2], (
                ctx
            )  # rows and gripper commands from the first finite tick on
            # the decision for row 0 is taken in the first begin, with the phase before the plan's row 0, in both runs
            assert late[1][0] and late[1][1] and late[1][3] <= 0.0, (ctx, late[1])
            assert late[1][2] == (change_at == 0), (ctx, late[1])
            assert known[1][2:] == late[1][2:], ctx
            cases += 1
            late_cases += int(late[0])
            row0_cases += int(change_at == 0)
    assert cases == 1512
    assert (
        late_cases == cases
    )  # the gripper value really was unknown when the plan was installed
    assert row0_cases == 336
