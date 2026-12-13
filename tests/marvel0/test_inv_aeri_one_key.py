# INV-03: at most one key is written to terminal D per prompt, across page
# restarts and service restarts.  Ledger INV-AERI-ONE-KEY-PER-PROMPT-1212.
#
# What the product does (levi/marvel0/aeri_run.py, Supervisor):
#   * the evidence that a key was written lives in memory only: _keyed (a set of
#     prompt ids), _pending, _unconfirmed.  They are reset by _begin_readers
#     (line 873), which runs at a new start and at adoption.
#   * what survives a restart on disk: the request records (accepted, sent,
#     done, by request id) and record.json.  The pty master does not: an adopted
#     D "has no keyboard any more" (adopt(), line 2406), so _press refuses with
#     key_failed (line 1960) before it touches _keyed or writes (line 1983).
#   * a browser page restart changes nothing on the server: the gate is
#     server-side (_keyed, _pending), not in the page.
#
# Three layers, each with its bound:
#   L3  real code, no model: the real derive/offer on the real r08 screen
#       (levi/marvel0/aeri_state.py), the real ScreenBuf fed in every split, the
#       real request-record replay (Supervisor._replayed) on real files.
#   L2  explicit-state BFS over {press attempts, crash/restart at every
#       micro-step of a press, D consuming a key, the not-taken timeout,
#       observation}.  The gate decision at each press is the REAL st.offer on a
#       real Context; the rest of _press / _transaction / _check_pending is
#       mirrored line by line (see MIRROR below).  The fake terminal is the
#       counter ``writes`` in the state.
#   L3  structure pins: AST checks that the mirrored statements are in the order
#       the model has, and that _keyed / _master are assigned only where the
#       model says, so the model cannot drift from the code unnoticed.
#
# Mirror map (aeri_run.py line numbers at main 693a8e14):
#   step "replayed"  <- _transaction 1440-1446 (_replayed before and inside the lock)
#   step "accepted"  <- _transaction 1447-1452 (put_request accepted)
#   step "gate"      <- _press 1920-1960: _current() -> _observe -> _check_pending
#                       (1079, 1176-1187), st.offer (REAL), master None -> key_failed
#   step "locks"     <- _press 1965-1970 (_keyed.add, _pending = Pending)
#   step "sent"      <- _transaction 1455-1462 (mark_sent, put_request sent)
#   step "write"     <- _press 1983 (os.write on the master)
#   step "done"      <- _transaction 1471-1476
#   restart          <- process death: memory gone (new Supervisor), adopt() 2406:
#                       _master is None
import ast
import dataclasses
import itertools
import json
from collections import deque
from dataclasses import dataclass
from pathlib import Path

import pytest
from test_marvel0_aeri_state import SECRET, Rig, cut

from levi.marvel0 import aeri_run, record
from levi.marvel0 import aeri_screen as sc
from levi.marvel0 import aeri_state as st

ROOT = Path(__file__).resolve().parents[2]
RUN_PY = ROOT / "levi/marvel0/aeri_run.py"

# --- three real prompts of the real run, derived by the real state code ----------

PROMPTS = (
    ("首轮回位会打开夹爪", "home_o"),
    ("检查机械臂返回 Home", "home_p"),
    ("确认知道回位会开爪", "home_h"),
)


def real_prompts(tmp_path):
    out = []
    for i, (marker, kind) in enumerate(PROMPTS):
        rig = Rig(tmp_path / f"p{i}")
        d = rig.look(rig.jview(14), cut(marker))
        assert d.settled and d.prompt["kind"] == kind
        out.append((d, rig.last))
    return out


def context(f, keyed, pending, unconfirmed):
    return st.Context(
        now=f.now,
        secret=SECRET,
        seq=7,
        run_id=f.record["run_id"],
        presence_age_s=1.0,
        keyed=frozenset(keyed),
        pending=pending,
        unconfirmed=unconfirmed,
    )


# --- L2 model ---------------------------------------------------------------------

REQUESTS = ("r1", "r2", "r3")
MAX_PRESSES = 6
MAX_RESTARTS = 3
STEPS = ("replayed", "accepted", "gate", "locks", "sent", "write", "done")


@dataclass(frozen=True)
class S:
    restarts: int = 0
    presses: int = 0
    keyed: frozenset = frozenset()  # prompt indexes (memory)
    pending: tuple | None = None  # (prompt index, D's consumed count at the press)
    expired: bool = False  # the not-taken limit has passed for pending
    unconfirmed: int | None = None  # memory
    master: bool = True  # only the process that spawned D has the keyboard
    disk: frozenset = frozenset()  # (request id, status) rows on disk
    d_prompt: int = 0
    d_consumed: int = 0
    inbox: int = 0  # bytes written and not yet consumed by D
    writes: tuple = (0, 0, 0, 0)  # keys written, by the prompt the page saw
    press: tuple | None = None  # (request id, action, step index, prompt index)


@dataclass(frozen=True)
class Gates:
    memory: bool = True  # _keyed / _pending / _unconfirmed reach the offer
    master: bool = True  # no keyboard after a restart: key_failed
    replay: bool = True  # a request id already on disk never reaches the work


class Model:
    def __init__(self, prompts, gates):
        self.prompts = prompts
        self.gates = gates
        self.offer_cache = {}
        self.offer_calls = 0

    def offered(self, idx, keyed, pending, unconfirmed):
        # The REAL ``st.offer`` for D's prompt ``idx``: the allowed key ids.
        if idx >= len(self.prompts):
            return ()
        if not self.gates.memory:
            keyed, pending, unconfirmed = frozenset(), False, None
        key = (idx, keyed, pending, unconfirmed)
        if key not in self.offer_cache:
            d, f = self.prompts[idx]
            ids = tuple(
                e["id"]
                for e in st.offer(
                    d,
                    f,
                    context(
                        f,
                        keyed_ids(self, keyed),
                        pending,
                        unconfirmed_id(self, unconfirmed),
                    ),
                )
                if e["allowed"]
            )
            self.offer_cache[key] = ids
            self.offer_calls += 1
        return self.offer_cache[key]

    def observe(self, s):
        # ``_check_pending``: taken -> pending cleared; limit passed -> unconfirmed.
        if s.pending is None:
            return s
        idx, base = s.pending
        if s.d_consumed > base or s.d_prompt >= len(self.prompts):
            return dataclasses.replace(s, pending=None, expired=False)
        if s.expired:
            return dataclasses.replace(s, pending=None, expired=False, unconfirmed=idx)
        return s

    def moves(self, s):
        out = []
        if s.press is None:
            out.append(("observe", self.observe(s)))
            if s.presses < MAX_PRESSES:
                for rid in REQUESTS:
                    for action in self.possible_actions(s):
                        out.append(
                            (
                                f"press({rid},{action})",
                                dataclasses.replace(
                                    s,
                                    presses=s.presses + 1,
                                    press=(rid, action, 0, s.d_prompt),
                                ),
                            )
                        )
        else:
            out.append(self.advance(s))
        if s.pending is not None and not s.expired:
            out.append(("limit passes", dataclasses.replace(s, expired=True)))
        if s.inbox > 0:
            out.append(
                (
                    "D takes a key",
                    dataclasses.replace(
                        s,
                        inbox=s.inbox - 1,
                        d_consumed=s.d_consumed + 1,
                        d_prompt=s.d_prompt + 1,
                    ),
                )
            )
        if s.restarts < MAX_RESTARTS:
            out.append(
                (
                    "RESTART (crash)",
                    dataclasses.replace(
                        s,
                        restarts=s.restarts + 1,
                        keyed=frozenset(),
                        pending=None,
                        expired=False,
                        unconfirmed=None,
                        master=False,
                        press=None,
                    ),
                )
            )
        return out

    def possible_actions(self, s):
        # The keys of the prompt D shows: the page can ask for any of them
        # (the gate decides), so the model asks for every key of the prompt.
        if s.d_prompt >= len(self.prompts):
            return ()
        d, f = self.prompts[s.d_prompt]
        return tuple(e["id"] for e in st.offer(d, f, context(f, (), False, None)))

    def advance(self, s):
        rid, action, step, idx = s.press
        return getattr(self, "step_" + STEPS[step])(s, rid, action, step, idx)

    def step_replayed(self, s, rid, action, step, idx):
        known = {r for r, _ in s.disk}
        if self.gates.replay and rid in known:
            return (
                f"{rid}: replayed, nothing sent",
                dataclasses.replace(s, press=None),
            )
        return (
            f"{rid}: new request",
            dataclasses.replace(s, press=(rid, action, step + 1, idx)),
        )

    def step_accepted(self, s, rid, action, step, idx):
        return (
            f"{rid}: accepted on disk",
            dataclasses.replace(
                s, press=(rid, action, step + 1, idx), disk=s.disk | {(rid, "accepted")}
            ),
        )

    def step_gate(self, s, rid, action, step, idx):
        s = self.observe(s)
        idx = s.d_prompt
        allowed = self.offered(idx, s.keyed, s.pending is not None, s.unconfirmed)
        refused = dataclasses.replace(
            s, press=None, disk=frozenset(r for r in s.disk if r[0] != rid)
        )
        if action not in allowed:
            return (f"{rid}: refused by the offer", refused)
        if self.gates.master and not s.master:
            return (f"{rid}: no keyboard (key_failed)", refused)
        return (
            f"{rid}: gate open",
            dataclasses.replace(s, press=(rid, action, step + 1, idx)),
        )

    def step_locks(self, s, rid, action, step, idx):
        return (
            f"{rid}: keyed + pending set",
            dataclasses.replace(
                s,
                press=(rid, action, step + 1, idx),
                keyed=s.keyed | {idx},
                pending=(idx, s.d_consumed),
                expired=False,
            ),
        )

    def step_sent(self, s, rid, action, step, idx):
        rows = (s.disk - {(rid, "accepted")}) | {(rid, "sent")}
        return (
            f"{rid}: sent on disk",
            dataclasses.replace(s, press=(rid, action, step + 1, idx), disk=rows),
        )

    def step_write(self, s, rid, action, step, idx):
        writes = list(s.writes)
        writes[idx] += 1
        return (
            f"{rid}: KEY WRITTEN for prompt {idx}",
            dataclasses.replace(
                s,
                press=(rid, action, step + 1, idx),
                inbox=s.inbox + 1,
                writes=tuple(writes),
            ),
        )

    def step_done(self, s, rid, action, step, idx):
        rows = (s.disk - {(rid, "sent")}) | {(rid, "done")}
        return (f"{rid}: done on disk", dataclasses.replace(s, press=None, disk=rows))


def keyed_ids(model, keyed):
    return {model.prompts[i][0].prompt["id"] for i in keyed}


def unconfirmed_id(model, idx):
    return None if idx is None else model.prompts[idx][0].prompt["id"]


@dataclass
class Result:
    states: int
    edges: int
    max_writes: int
    first_double: list | None
    max_inbox: int


def explore(model: Model, stop_at_double) -> Result:
    start = S()
    seen = {start: None}
    queue = deque([start])
    edges = 0
    worst, first_double, max_inbox = 0, None, 0
    while queue:
        s = queue.popleft()
        count = max(s.writes)
        max_inbox = max(max_inbox, s.inbox)
        worst = max(worst, count)
        if count > 1 and first_double is None:
            first_double = trace(seen, s)
            if stop_at_double:
                break
        for label, nxt in model.moves(s):
            edges += 1
            if nxt not in seen:
                seen[nxt] = (s, label)
                queue.append(nxt)
    return Result(len(seen), edges, worst, first_double, max_inbox)


def trace(seen, s):
    steps = []
    while seen[s] is not None:
        s, label = seen[s]
        steps.append(label)
    return steps[::-1]


@pytest.fixture(scope="module")
def prompts(tmp_path_factory):
    return real_prompts(tmp_path_factory.mktemp("prompts"))


@pytest.fixture(scope="module")
def full(prompts):
    model = Model(prompts, Gates(True, True, True))
    return model, explore(model, False)


def test_no_prompt_gets_two_keys_over_the_enumerated_space(full):
    # Bound: 3 real prompts (home_o, home_p, home_h), every key of each (2 per
    # prompt), 3 request ids, at most 4 press attempts, at most 2 restarts at any
    # point (every micro-step of a press), D taking keys, the not-taken limit.
    model, result = full
    assert result.max_writes == 1
    assert result.first_double is None
    assert model.offer_calls > 0  # the real offer decided, not a stub


def test_the_size_of_the_space_is_pinned(full):
    # The sentence in INVARIANTS-20261212.md quotes these numbers.
    _, result = full
    assert (result.states, result.edges) == PINNED


PINNED = (24244, 59624)


def test_without_the_memory_gate_one_prompt_gets_two_keys_in_one_process(prompts):
    result = explore(Model(prompts, Gates(False, True, True)), True)
    assert result.max_writes == 2
    assert [t for t in result.first_double if "RESTART" in t] == []  # no restart needed


def test_without_the_keyboard_gate_a_restart_lets_a_second_key_through(prompts):
    result = explore(Model(prompts, Gates(True, False, True)), True)
    assert result.max_writes == 2
    assert any("RESTART" in t for t in result.first_double)


def test_the_request_replay_gate_is_redundant_for_one_key_per_prompt(prompts):
    result = explore(Model(prompts, Gates(True, True, False)), False)
    assert result.max_writes == 1


def test_the_first_key_can_stay_unconsumed_but_a_second_never_queues(full):
    _, result = full
    assert result.max_inbox == 1


# --- L3 on real code ----------------------------------------------------------------


def test_the_real_offer_refuses_every_key_of_a_prompt_once_one_was_written(prompts):
    # L1: 3 prompts x (keyed | pending | unconfirmed) = 9 cases, plus the 3 open ones.
    for d, f in prompts:
        pid = d.prompt["id"]
        open_ = st.offer(d, f, context(f, (), False, None))
        assert {e["why_not"]["code"] for e in open_ if not e["allowed"]} == set()
        for keyed, pending, unconfirmed, code in (
            ((pid,), False, None, "key_sent"),
            ((), True, None, "key_sent"),
            ((), False, pid, "key_unconfirmed"),
        ):
            shut = st.offer(d, f, context(f, keyed, pending, unconfirmed))
            assert [e["why_not"]["code"] for e in shut] == [code] * len(shut)


def test_a_prompt_id_does_not_depend_on_how_the_screen_was_read(tmp_path):
    # L1: the real ScreenBuf fed in two pieces at every byte position of the last
    # 120 bytes of each prompt line (the page re-reads a growing file: a prompt is
    # first seen unfinished).  The id is kind:offset of the line's first byte.
    for n, (marker, kind) in enumerate(PROMPTS):
        data = cut(marker)
        whole = Rig(tmp_path / f"w{n}")
        want = whole.look(whole.jview(14), data).prompt["id"]
        for split in range(len(data) - 120, len(data) + 1):

            class Chunked(Rig):
                def screen(self, data_, split=split):
                    buf = sc.ScreenBuf()
                    buf.feed(data_[:split])
                    buf.feed(data_[split:])
                    return sc.read(buf, self.lex)

            rig = Chunked(tmp_path / f"c{n}_{split}")
            assert rig.look(rig.jview(14), data).prompt["id"] == want
    assert want.startswith("home_h:")


def test_a_request_found_on_disk_never_reaches_the_work_again(tmp_path):
    # The real _replayed on real request files: accepted, sent and done rows all
    # stop a retry; the unfinished ones answer "request_incomplete".
    fingerprint = record.fingerprint("key", {"action": "home_o"})
    for status in ("accepted", "sent", "done"):
        folder = tmp_path / status
        (folder / "requests").mkdir(parents=True)
        entry = {"fingerprint": fingerprint, "action": "key", "status": status}
        if status == "done":
            entry["answer"] = {"accepted": True}
        record.put_request(folder, "req-0001", entry)
        outside = aeri_run.Supervisor._replayed(
            None, folder, "req-0001", fingerprint, False
        )
        inside = aeri_run.Supervisor._replayed(
            None, folder, "req-0001", fingerprint, True
        )
        if status == "done":
            assert outside == inside == {"accepted": True, "replayed": True}
        else:
            assert outside is None  # held back by the check inside the lock
            assert inside["reason"] == "request_incomplete" and not inside["accepted"]


# --- the model stays tied to the code ------------------------------------------------


def press_source():
    tree = ast.parse(RUN_PY.read_text())
    return next(
        n
        for c in ast.walk(tree)
        if isinstance(c, ast.ClassDef) and c.name == "Supervisor"
        for n in c.body
        if isinstance(n, ast.FunctionDef) and n.name == "_press"
    )


def test_press_orders_gate_keyboard_locks_sent_write_as_the_model_does():
    body = press_source()
    text = ast.unparse(body)
    order = [
        "entries = st.offer(d, f, c)",
        "raise Refuse(why['code']",
        "self._master is None",
        "self._keyed.add(prompt['id'])",
        "self._pending = Pending(",
        "mark_sent()",
        "os.write(self._master, wire)",
    ]
    at = [text.index(piece) for piece in order]
    assert at == sorted(at), dict(zip(order, at))


def test_keyed_is_cleared_only_when_the_readers_start_over_and_master_is_never_given_back():
    tree = ast.parse(RUN_PY.read_text())
    sup = next(
        c
        for c in ast.walk(tree)
        if isinstance(c, ast.ClassDef) and c.name == "Supervisor"
    )
    where = {"_keyed": set(), "_master": set()}
    for fn in (n for n in sup.body if isinstance(n, ast.FunctionDef)):
        for node in ast.walk(fn):
            targets = []
            if isinstance(node, ast.Assign):
                targets = node.targets
            elif isinstance(node, ast.AnnAssign):
                targets = [node.target]
            for target in itertools.chain.from_iterable(
                t.elts if isinstance(t, ast.Tuple) else [t] for t in targets
            ):
                if (
                    isinstance(target, ast.Attribute)
                    and isinstance(target.value, ast.Name)
                    and target.value.id == "self"
                    and target.attr in where
                ):
                    where[target.attr].add(fn.name)
    # _keyed is rebuilt only with the readers (a new run, or an adopted one);
    # _master is set by the launch that spawned D and cleared when D is closed.
    assert where["_keyed"] == {"__init__", "_begin_readers"}
    assert where["_master"] == {"__init__", "_launch", "_release"}
    begin = {
        n.name
        for n in sup.body
        if isinstance(n, ast.FunctionDef)
        and any(
            isinstance(c, ast.Call) and getattr(c.func, "attr", "") == "_begin_readers"
            for c in ast.walk(n)
        )
    }
    assert begin == {"_reset_run", "_adopt_read"}
    assert json.dumps(sorted(begin))  # (for the failure message)
