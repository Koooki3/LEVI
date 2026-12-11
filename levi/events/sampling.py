"""Share a refinement's frame budget among windows, greedily, in tiers.

The engineering version of the design note's Overview -> Skim -> Focus
(an idea from VideoSeek: Lin et al. 2026, "VideoSeek: Long-Horizon Video
Agent with Tool-Guided Seeking", CVPR 2026, arXiv:2603.20185; only the idea,
see ``third_party.json``): no model decides where to look; LEVI does, by a
fixed rule, within the
plan's frame cap (``workflow.max_evidence_frames``, less the coarse frames
already read) and the model's image limit:

1. **required**: global context and the draft. The coarse pass already
   spent its frames (the caller takes them off the cap); the windows around
   the draft's own boundaries come next and are never dropped. When they
   alone do not fit, ``plan`` raises ``Overflow`` (or ``ContextOverflow``
   for the image limit), as ``observations.frame_scope`` does: frames are
   never silently thinned.
2. **candidates**: windows around event candidates from the recorded
   signals, in their evidence priority, at most ``max_windows``.
3. **uncertain**: the coarse intervals where the picture changed most
   (``observations.changes``, the published ``evidence.refine_top_k``).

Within a tier every window is whole or absent: a window that does not fit is
skipped and the next, possibly smaller, one is tried. A window whose frames
are all already chosen costs nothing; it is recorded as ``covered``. Frame
positions are computed exactly as ``observations.frame_scope`` computes them
for a boundary (tested), so the frames planned here are the frames read.

Candidates of different facts close together in time (two arms closing at
once; a close and a change point) stay separate candidates
(``candidates.merge``), but their windows overlap. ``candidate_windows``
groups them: one ``Window`` whose frames are each member's own window,
read once, counted once against ``max_windows``, with every member's id
(``member_candidate_ids``). The plan then checks that the frames it chose
give every member of an accepted or covered window a frame before and a
frame after it within the window (``Plan.member_context``); a member
without one (at an episode's first or last frame) is named, not hidden.

A draft too long for one request (planner v3, ``episode_batches``) is
planned once on the whole episode, without the image limit, and then
delivered in as many requests as the draft alone needs: the model's context
decides how the plan is split, not whether its windows are read. Each
request reads its proposals' boundary windows (never dropped), the windows
centred in its time range and, as context, those reaching across a seam;
what does not fit a request is named (``REQUEST_LIMIT``). Unique evidence
(distinct source frames x cameras), request images and acquisition are
three separate accounts.

Pure: arrays and numbers in, a ``Plan`` out.
"""

import math
import re
from dataclasses import dataclass, field
from itertools import pairwise

import numpy as np

REQUIRED, CANDIDATES, UNCERTAIN = "required", "candidates", "uncertain"
# The candidate readers and this planner, as an on plan freezes them
# (``candidates.algorithm``). Raise it with any change to how candidates are
# found, merged or ordered or how windows are chosen that its constants do
# not show: an approved plan must then be approved again.
# v2 (2026-10-15): overlapping candidate windows are one window that keeps
# every member (``candidate_windows``); v1 read one merged candidate's window.
# v3 (2026-10-15): a draft too long for one request is planned on the whole
# episode and delivered in batches that keep their windows
# (``episode_batches``); before, its batches read no window.
PLANNER_VERSION = "levi.events.evidence_planner.v3"
# The first planner version that plans a batched refinement on the whole
# episode. The version an on plan froze decides (``plans_episode``), so a plan
# approved before keeps its batches, whatever the running code's version.
EPISODE_PLAN_SINCE = 3
# Most entries of one list in a plan's summary (the counts stay exact).
SUMMARY_ROWS = 32


def window_positions(times, at, window, spacing):
    """Table rows of the window around ``at``: the row nearest each instant
    from ``window`` before to ``window`` after, ``spacing`` apart, clipped to
    the episode. The arithmetic of ``observations.frame_scope``."""
    targets = np.arange(
        max(times[0], at - window),
        min(times[-1], at + window) + 1e-8,
        spacing,
    )
    return frozenset(int(np.abs(times - t).argmin()) for t in targets)


def candidate_windows(items, merge_seconds):
    """Candidate tier items grouped into shared windows. ``items``:
    ``[(at, id, detail), ...]`` of the kept candidates in priority order.
    Each joins the first earlier group whose first member is within
    ``merge_seconds`` of it, whatever its actor or type; returns
    ``[(at, key, detail, members), ...]`` -- the first member's time, id and
    detail, and ``members`` ``((id, at), ...)`` in priority order -- the
    four-field tier items ``plan`` reads."""
    groups = []
    for at, key, detail in items:
        at = float(at)
        home = next((g for g in groups if abs(g[0] - at) <= merge_seconds + 1e-9), None)
        if home is None:
            groups.append((at, str(key), dict(detail or {}), [(str(key), at)]))
        else:
            home[3].append((str(key), at))
    return [(at, key, detail, tuple(members)) for at, key, detail, members in groups]


@dataclass(frozen=True)
class Window:
    """One window that may be refined: where, why, and how much it adds.
    A shared candidate window (``candidate_windows``) names its members
    (``member_candidate_ids``, at ``member_times``) and its positions are
    the union of their own windows; other windows have no members."""

    at: float
    tier: str
    key: str
    positions: frozenset
    detail: dict = field(default_factory=dict, compare=False)
    member_candidate_ids: tuple = ()
    member_times: tuple = field(default=(), compare=False)


@dataclass
class Plan:
    """Which windows a refinement reads. ``accepted`` in the order they were
    taken; ``covered`` cost nothing; ``skipped`` did not fit (``reason``:
    ``budget`` or ``max_windows``)."""

    positions: frozenset
    images: int
    budget: int
    cameras: int
    required_frames: int
    accepted: list = field(default_factory=list)
    covered: list = field(default_factory=list)
    skipped: list = field(default_factory=list)
    added: dict = field(default_factory=dict)
    # Per member of an accepted or covered window: ``(id, at, before,
    # after)``, whether a chosen frame lies within the window before (after)
    # its time.
    member_context: list = field(default_factory=list)
    # One batch of an episode plan (``episode_batches``): the time range
    # ``(lo, hi)`` whose windows it reads (None for an open end) and the keys
    # of the windows it reads as context for a neighbouring batch. None and
    # empty on any other plan, whose summary then does not name them.
    range: tuple | None = None
    context_copies: list = field(default_factory=list)

    def windows(self, tier=None):
        """Centres (seconds) of the accepted windows, of one tier or all."""
        return [w.at for w, _ in self.accepted if tier is None or w.tier == tier]

    def read_at(self, tier=None):
        """The instants whose windows a refinement reads to take exactly the
        accepted windows' frames: each member's time of a shared window (its
        frames are the union of the members' windows), the centre of any
        other. Distinct, in the order taken."""
        out = []
        for w, _ in self.accepted:
            if tier is None or w.tier == tier:
                for t in w.member_times or (w.at,):
                    if t not in out:
                        out.append(t)
        return out

    def summary(self):
        """A compact, JSON-ready record of the plan (for run events and
        provenance)."""

        def row(w, frames=None):
            out = {"tier": w.tier, "key": w.key, "at": round(w.at, 3), **w.detail}
            if w.member_candidate_ids:
                out["members"] = list(w.member_candidate_ids)
            if frames is not None:
                out["frames"] = frames
            return out

        before = [m for m, _, ok, _ in self.member_context if not ok]
        after = [m for m, _, _, ok in self.member_context if not ok]
        batch = (
            {
                "range": [None if math.isinf(t) else round(t, 3) for t in self.range],
                "context_copies": list(self.context_copies[:SUMMARY_ROWS]),
            }
            if self.range is not None
            else {}
        )

        return {
            "budget_images": self.budget,
            "images": self.images,
            "cameras": self.cameras,
            "required_frames": self.required_frames,
            "added_frames": dict(self.added),
            "accepted": [row(w, n) for w, n in self.accepted[:SUMMARY_ROWS]],
            "covered": [row(w) for w in self.covered[:SUMMARY_ROWS]],
            "skipped": [
                {**row(w), "reason": reason}
                for w, reason in self.skipped[:SUMMARY_ROWS]
            ],
            "counts": {
                "accepted": len(self.accepted),
                "covered": len(self.covered),
                "skipped": len(self.skipped),
            },
            "member_context": {
                "members": len(self.member_context),
                "missing_before": before[:SUMMARY_ROWS],
                "missing_after": after[:SUMMARY_ROWS],
            },
            **batch,
        }


def _images(positions, cameras):
    return len(positions) * max(1, cameras)


def _member_context(times, chosen, windows, window):
    """``Plan.member_context`` of ``windows`` given the ``chosen`` rows."""
    at = times[sorted(chosen)]
    out = []
    for w in windows:
        for member, t in zip(w.member_candidate_ids, w.member_times, strict=True):
            before = bool(np.any((at < t - 1e-9) & (at >= t - window - 1e-9)))
            after = bool(np.any((at > t + 1e-9) & (at <= t + window + 1e-9)))
            out.append((member, t, before, after))
    return out


def plan(
    times,
    *,
    required,
    tiers,
    window,
    spacing,
    cameras,
    cap,
    limit=None,
    max_windows=None,
    held=frozenset(),
    held_images=0,
    ledger_cap=None,
):
    """The windows a refinement reads.

    ``required``: boundary instants that must be read (seconds). ``tiers``:
    ``[(name, [(at, key, detail), ...]), ...]`` in priority order, each list
    already in its own order; an item may carry a fourth field, its members
    ``((id, at), ...)`` (``candidate_windows``), and its window is then the
    union of the members' windows. ``max_windows``: ``{tier: n}``, the most
    windows (that add frames) a tier may take. ``cap``: the frame cap left
    for this refinement, in images (frames x cameras); ``limit``: the
    model's image limit, or None.

    ``ledger_cap``: the plan's frame cap for the whole episode, checked
    against what the episode's evidence ledger will hold afterwards:
    ``held_images`` (its rows now) plus every camera's frame at each chosen
    position not in ``held`` (positions every camera already holds). A
    refinement whose frames were persisted but whose request never finished
    is planned again on resume, under the image limit of that moment; greedy
    plans under two limits are not nested, so without this the two together
    could pass the cap. On a first refinement the ledger holds only the
    coarse frames, which ``cap`` already leaves out, and the plan is the one
    made without it (tested).
    """
    from levi.agent.observations import ContextOverflow, Overflow

    times = np.asarray(times, dtype=float)
    cameras = max(1, int(cameras))
    chosen = set()
    for at in required:
        chosen |= window_positions(times, at, window, spacing)

    def ledger_ok(positions):
        return (
            ledger_cap is None
            or held_images + _images(set(positions) - set(held), cameras) <= ledger_cap
        )

    def check(positions):
        images = _images(positions, cameras)
        if images > cap or not ledger_ok(positions):
            raise Overflow(
                "Observation coverage exceeds approved frame cap; revise the "
                "plan, do not silently undersample"
            )
        if limit is not None and images > limit:
            raise ContextOverflow(
                f"{images} images exceed the {limit} the model's context holds"
            )

    check(chosen)
    budget = cap if limit is None else min(cap, limit)
    result = Plan(
        positions=frozenset(),
        images=0,
        budget=budget,
        cameras=cameras,
        required_frames=len(chosen),
        added={REQUIRED: len(chosen)},
    )
    taken = {}
    for tier, items in tiers:
        most = (max_windows or {}).get(tier)
        result.added.setdefault(tier, 0)
        for at, key, detail, *rest in items:
            members = tuple(rest[0]) if rest else ()
            positions = window_positions(times, float(at), window, spacing)
            for _, t in members:
                positions |= window_positions(times, float(t), window, spacing)
            w = Window(
                float(at),
                tier,
                str(key),
                positions,
                dict(detail or {}),
                tuple(str(m) for m, _ in members),
                tuple(float(t) for _, t in members),
            )
            new = w.positions - chosen
            if not new:
                result.covered.append(w)
                continue
            if most is not None and taken.get(tier, 0) >= most:
                result.skipped.append((w, "max_windows"))
                continue
            if _images(chosen | new, cameras) > budget or not ledger_ok(chosen | new):
                result.skipped.append((w, "budget"))
                continue
            chosen |= new
            taken[tier] = taken.get(tier, 0) + 1
            result.added[tier] += len(new)
            result.accepted.append((w, len(new)))
    if not chosen:
        # frame_scope reads the first and last frame when nothing is asked.
        chosen = {0, len(times) - 1}
        check(chosen)
    result.positions = frozenset(chosen)
    result.images = _images(chosen, cameras)
    result.member_context = _member_context(
        times, chosen, [w for w, _ in result.accepted] + result.covered, window
    )
    return result


def legacy(times, *, required, ranked, window, spacing, cameras, cap, limit=None):
    """What the refinement reads without event intelligence: the draft's
    boundaries plus the published change windows, dropped from the least
    changed (the end of ``ranked``) until the rest fit -- the rule of
    ``observations.harness_windows``. Returns the kept window centres, or
    raises like ``plan`` when the draft alone does not fit. For like-for-like
    comparisons (``ablation``)."""
    times = np.asarray(times, dtype=float)
    # Raises when the draft alone does not fit, as ``plan`` does.
    base = plan(
        times,
        required=required,
        tiers=[],
        window=window,
        spacing=spacing,
        cameras=cameras,
        cap=cap,
        limit=limit,
    )
    drafted = set()
    for at in required:
        drafted |= window_positions(times, at, window, spacing)
    kept = list(ranked)
    while kept:
        chosen = set(drafted)
        for at in kept:
            chosen |= window_positions(times, at, window, spacing)
        if _images(chosen, cameras) <= base.budget:
            return kept, frozenset(chosen)
        kept = kept[:-1]
    return [], base.positions


# ------------------------------------------------- the episode-level plan

# Why a batch of an episode plan did not read a window: no room left in
# that request (the episode plan itself never skips a window for it).
REQUEST_LIMIT = "request_limit"
ACCOUNTING_SCHEMA = "levi.event_evidence_accounting.v1"


def plans_episode(version):
    """Whether an on plan frozen with planner ``version`` (its
    ``event_algorithm["version"]``) plans a batched refinement on the whole
    episode (``EPISODE_PLAN_SINCE``). Anything else -- an older version, no
    version -- keeps the batches it was approved with."""
    found = re.fullmatch(r"levi\.events\.evidence_planner\.v(\d+)", str(version or ""))
    return bool(found) and int(found.group(1)) >= EPISODE_PLAN_SINCE


def _acquisition():
    # The third account: what it cost to get the frames (decoding, its time).
    # Measured by the trace work (L2-PERF-TRACE); until then the fields say
    # so instead of a guess.
    return {"status": "unmeasured", "decoded_frames": None, "decode_seconds": None}


def single_accounting(summary):
    """The three accounts of a refinement made in one request, from its
    plan ``summary``: what is read is what is sent."""
    images = int(summary["images"])
    cameras = max(1, int(summary["cameras"]))
    return {
        "schema": ACCOUNTING_SCHEMA,
        "scope": "refinement",
        "planner_version": PLANNER_VERSION,
        "batches": 1,
        "unique": {
            "source_frames": images // cameras,
            "cameras": cameras,
            "images": images,
        },
        "requests": {"images": images, "per_batch": [images], "repeated_images": 0},
        "acquisition": _acquisition(),
    }


@dataclass
class Delivery:
    """An episode plan split into requests (``episode_batches``): the cut
    indices into the draft's proposals, one ``Plan`` per request with the
    instants its windows are read at, how the seams were placed and the
    three accounts."""

    cuts: list
    plans: list
    read_at: list
    partition: str
    accounting: dict


def _instants(w):
    return w.member_times or (w.at,)


def _span(w, window):
    instants = _instants(w)
    return min(instants) - window, max(instants) + window


def _bounds(starts, cuts, k):
    """The time range of batch ``k``: from its first proposal's start (the
    first batch from the episode's start) to the next batch's."""
    lo = -math.inf if k == 0 else float(starts[cuts[k]])
    hi = math.inf if k == len(cuts) - 2 else float(starts[cuts[k + 1]])
    return lo, hi


def _partition(own, starts, windows, cuts, cameras, limit):
    """Seams for ``len(cuts) - 1`` requests -- the number the draft alone
    needs (``cuts``, greedy, so never more requests) -- placed so that the
    fewest frames of the windows in each request's range are left out.
    ``own``: each proposal's frame rows. Returns (cuts, "balanced" or
    "greedy", left-out images, greedy's left-out images); greedy's seams
    are kept unless others leave out strictly less."""
    m = len(own)
    count = len(cuts) - 1
    left_out = {}
    for i in range(m):
        acc = set()
        for j in range(i + 1, m + 1):
            acc |= own[j - 1]
            if _images(acc, cameras) > limit:
                # A wider group only holds more.
                break
            lo = -math.inf if i == 0 else float(starts[i])
            hi = math.inf if j == m else float(starts[j])
            load = set(acc)
            for w in windows:
                if lo <= w.at < hi:
                    load |= w.positions
            left_out[i, j] = max(0, _images(load, cameras) - limit)
    greedy = sum(left_out.get(pair, math.inf) for pair in pairwise(cuts))
    best = [[math.inf] * (m + 1) for _ in range(count + 1)]
    back = [[None] * (m + 1) for _ in range(count + 1)]
    best[0][0] = 0
    for k in range(1, count + 1):
        for j in range(k, m + 1):
            for i in range(k - 1, j):
                if best[k - 1][i] == math.inf or (i, j) not in left_out:
                    continue
                cost = best[k - 1][i] + left_out[i, j]
                if cost < best[k][j]:
                    best[k][j], back[k][j] = cost, i
    if best[count][m] < greedy:
        out, j = [m], m
        for k in range(count, 0, -1):
            j = back[k][j]
            out.append(j)
        return out[::-1], "balanced", best[count][m], greedy
    return list(cuts), "greedy", greedy, greedy


def episode_batches(
    times, episode, proposals, cuts, *, window, spacing, cameras, limit
):
    """Deliver an ``episode`` plan (``plan`` over the whole draft, without
    an image limit) in requests of at most ``limit`` images.

    ``proposals``: ``[(start, instants), ...]`` of the draft in start
    order, ``instants`` every boundary of that proposal; ``cuts``: the
    indices where the draft alone must be split (greedy), whose count of
    requests is kept: the episode plan adds no request. Seams may move
    (``_partition``) so that each request keeps room for the windows in its
    time range.

    Each request reads its proposals' boundary windows, never dropped, then
    the episode plan's windows (accepted, then covered) whose centre falls
    in its range, then -- as context -- those of a neighbouring range whose
    frames reach across the seam into its own, each whole or skipped
    (``REQUEST_LIMIT``). Every frame read is one the episode plan chose, so
    the frames across all requests stay within its cap; a frame read by two
    requests is one source frame and two request images (``accounting``).
    """
    from levi.agent.observations import ContextOverflow

    if limit is None:
        raise ValueError(
            "Delivering an episode plan in batches needs the model's image limit"
        )
    times = np.asarray(times, dtype=float)
    cameras = max(1, int(cameras))
    starts = [float(s) for s, _ in proposals]
    own = [
        frozenset().union(
            *(window_positions(times, float(t), window, spacing) for t in instants)
        )
        for _, instants in proposals
    ]
    for a, b in pairwise(cuts):
        # The grouping that made ``cuts`` may start a group with a proposal
        # that alone does not fit; the caller then tries a coarser spacing.
        need = _images(frozenset().union(*own[a:b]), cameras)
        if need > limit:
            raise ContextOverflow(
                f"{need} images of the draft's own boundaries exceed the "
                f"{limit} one request holds"
            )
    windows = [w for w, _ in episode.accepted] + list(episode.covered)
    cuts, seams, left_out, greedy_left_out = _partition(
        own, starts, [w for w, _ in episode.accepted], cuts, cameras, limit
    )
    plans, read_at = [], []
    reads = [0] * len(windows)
    for k in range(len(cuts) - 1):
        lo, hi = _bounds(starts, cuts, k)
        chosen = set().union(*own[cuts[k] : cuts[k + 1]])
        result = Plan(
            positions=frozenset(),
            images=0,
            budget=limit,
            cameras=cameras,
            required_frames=len(chosen),
            added={REQUIRED: len(chosen)},
            range=(lo, hi),
        )
        home = [n for n, w in enumerate(windows) if lo <= w.at < hi]
        near = [
            n
            for n, w in enumerate(windows)
            if n not in home and _span(w, window)[0] < hi and _span(w, window)[1] >= lo
        ]
        for n in home + near:
            w = windows[n]
            result.added.setdefault(w.tier, 0)
            new = w.positions - chosen
            if not new:
                result.covered.append(w)
            elif _images(chosen | new, cameras) > limit:
                result.skipped.append((w, REQUEST_LIMIT))
                continue
            else:
                chosen |= new
                result.added[w.tier] += len(new)
                result.accepted.append((w, len(new)))
            reads[n] += 1
            if n in near:
                result.context_copies.append(w.key)
        result.positions = frozenset(chosen)
        result.images = _images(chosen, cameras)
        result.member_context = _member_context(
            times, chosen, [w for w, _ in result.accepted] + result.covered, window
        )
        plans.append(result)
        read_at.append(result.read_at())
    read = frozenset().union(*(p.positions for p in plans))
    sent = [p.images for p in plans]
    unique = _images(read, cameras)

    def finite(value):
        return None if value == math.inf else int(value)

    accounting = {
        "schema": ACCOUNTING_SCHEMA,
        "scope": "refinement",
        "planner_version": PLANNER_VERSION,
        "batches": len(plans),
        "unique": {"source_frames": len(read), "cameras": cameras, "images": unique},
        "requests": {
            "images": sum(sent),
            "per_batch": sent,
            "repeated_images": sum(sent) - unique,
        },
        "acquisition": _acquisition(),
        "partition": {
            "seams": seams,
            "left_out_images": finite(left_out),
            "greedy_left_out_images": finite(greedy_left_out),
        },
        "delivery": {
            "windows": len(windows),
            "delivered": sum(1 for n in reads if n),
            "in_several_batches": sum(1 for n in reads if n > 1),
            "undelivered": [
                {"tier": w.tier, "key": w.key, "at": round(w.at, 3)}
                for w, n in zip(windows, reads, strict=True)
                if not n
            ][:SUMMARY_ROWS],
        },
        "episode_plan": episode.summary(),
    }
    return Delivery(cuts, plans, read_at, seams, accounting)
