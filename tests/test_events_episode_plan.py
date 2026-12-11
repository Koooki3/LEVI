"""The episode-level evidence plan (L2-EVT-EPISODE-PLAN): one plan for the
whole episode -- the draft's boundaries, then candidate and change windows
within the frame cap -- delivered in the requests the model's context
allows. The context decides how the plan is split, not whether the event
windows are read. Pure functions on a synthetic 30 s episode."""

import numpy as np
import pytest

from levi.agent.observations import Overflow
from levi.events import sampling

TIMES = np.arange(300) / 10.0  # 30 s at 10 fps
W, S = 1.0, 0.1  # a mid-episode window is 21 frames


def episode(required, candidates, cap=1000, cameras=1, times=TIMES, **kw):
    return sampling.plan(
        times,
        required=list(required),
        tiers=[
            (
                sampling.CANDIDATES,
                [(t, f"c{i}", {}) for i, t in enumerate(candidates)],
            )
        ],
        window=W,
        spacing=S,
        cameras=cameras,
        cap=cap,
        **kw,
    )


def greedy(starts, limit, cameras=1, times=TIMES):
    """The cut indices of ``observations.plan_refinement``'s grouping:
    proposals in time order while a group's frames fit the image limit."""
    cuts, group = [0], set()
    for i, t in enumerate(starts):
        own = sampling.window_positions(times, t, W, S)
        if group and len(group | own) * cameras > limit:
            cuts.append(i)
            group = set(own)
        else:
            group |= own
    return [*cuts, len(starts)]


def deliver(starts, candidates, limit, cameras=1, cap=1000):
    plan = episode(starts, candidates, cap, cameras)
    return plan, sampling.episode_batches(
        TIMES,
        plan,
        [(t, [t]) for t in starts],
        greedy(starts, limit, cameras),
        window=W,
        spacing=S,
        cameras=cameras,
        limit=limit,
    )


def test_a_long_draft_split_in_batches_still_reads_its_event_windows():
    """Five boundaries (21 frames each) and two candidate windows under an
    image limit of 84: the draft takes two requests either way. Greedy
    seams (four boundaries, then one) leave the first request no room for
    either window; seams placed for the plan give each request its own."""
    starts, limit = [2.0, 8.0, 14.0, 20.0, 26.0], 84
    plan, d = deliver(starts, [5.0, 17.0], limit)
    assert greedy(starts, limit) == [0, 4, 5]
    assert plan.windows() == [5.0, 17.0]
    # The same number of requests as the draft alone needs.
    assert len(d.plans) == 2
    assert d.cuts == [0, 2, 5]
    assert d.partition == "balanced"
    assert [p.windows(sampling.CANDIDATES) for p in d.plans] == [[5.0], [17.0]]
    assert d.read_at == [[5.0], [17.0]]
    assert all(p.images <= limit for p in d.plans)
    delivery = d.accounting["delivery"]
    assert delivery["windows"] == 2 and delivery["delivered"] == 2
    assert delivery["undelivered"] == []
    seams = d.accounting["partition"]
    assert seams["left_out_images"] == 0 < seams["greedy_left_out_images"]


def test_a_window_across_a_seam_gives_both_requests_its_context():
    """Boundaries at 2.0 and 4.5 s do not fit one request of 41 images; the
    candidate at 4.0 s has frames on both sides of the seam (4.5 s): the
    first request reads it, and the second gets it too, as context."""
    plan, d = deliver([2.0, 4.5], [4.0], 41)
    assert plan.windows() == [4.0]
    assert d.cuts == [0, 1, 2]
    assert [p.windows() for p in d.plans] == [[4.0], [4.0]]
    first, second = (p.summary() for p in d.plans)
    assert first["context_copies"] == [] and second["context_copies"] == ["c0"]
    assert first["range"] == [None, 4.5] and second["range"] == [4.5, None]
    for p in d.plans:
        # Frames before and after the candidate in each request.
        assert {30, 50} <= p.positions
    # Read once, sent twice: the three accounts tell them apart.
    a = d.accounting
    assert a["unique"] == {"source_frames": 46, "cameras": 1, "images": 46}
    assert a["requests"]["images"] == 41 + 26
    assert a["requests"]["per_batch"] == [41, 26]
    assert a["requests"]["repeated_images"] == 21
    assert a["delivery"]["in_several_batches"] == 1
    assert a["acquisition"]["status"] == "unmeasured"
    assert a["acquisition"]["decoded_frames"] is None
    assert a["acquisition"]["decode_seconds"] is None


def test_the_draft_boundaries_are_kept_when_no_window_fits_a_request():
    """Under 25 images neither request has room for the 4.0 s window: it is
    named as undelivered, the draft's own frames are all read."""
    _, d = deliver([2.0, 4.5], [4.0], 25)
    assert [p.windows() for p in d.plans] == [[], []]
    assert [r for p in d.plans for _, r in p.skipped] == [
        "request_limit",
        "request_limit",
    ]
    assert d.plans[0].positions == sampling.window_positions(TIMES, 2.0, W, S)
    assert d.plans[1].positions == sampling.window_positions(TIMES, 4.5, W, S)
    assert [row["key"] for row in d.accounting["delivery"]["undelivered"]] == ["c0"]
    # One request of 26 has room on the far side only: still delivered.
    _, d = deliver([2.0, 4.5], [4.0], 26)
    assert [p.windows() for p in d.plans] == [[], [4.0]]
    assert d.accounting["delivery"]["undelivered"] == []


def test_unique_evidence_stays_within_the_cap_and_requests_are_counted_apart():
    """Random drafts, candidates, cameras, caps and limits: every request
    within the image limit, the frames read across all requests within the
    episode plan (so within the cap), each draft boundary's window in its
    own request, no more requests than the draft alone needs, and the
    balanced seams never leave out more window frames than greedy ones."""
    rng = np.random.default_rng(20261015)
    planned = 0
    for _ in range(400):
        cameras = int(rng.integers(1, 4))
        starts = sorted(rng.uniform(0, 29.9, size=int(rng.integers(2, 10))))
        found = list(rng.uniform(0, 29.9, size=int(rng.integers(0, 7))))
        cap = int(rng.integers(40, 400)) * cameras
        limit = int(rng.integers(21, 90)) * cameras
        try:
            plan, d = deliver(starts, found, limit, cameras, cap)
        except Overflow:
            continue
        planned += 1
        cuts = greedy(starts, limit, cameras)
        assert len(d.plans) == len(cuts) - 1 == d.accounting["batches"]
        assert d.cuts[0] == 0 and d.cuts[-1] == len(starts)
        assert all(a < b for a, b in zip(d.cuts, d.cuts[1:], strict=False))
        read = set()
        for k, p in enumerate(d.plans):
            assert p.images == len(p.positions) * cameras <= limit
            for t in starts[d.cuts[k] : d.cuts[k + 1]]:
                assert sampling.window_positions(TIMES, t, W, S) <= p.positions
            read |= p.positions
        assert read <= plan.positions
        a = d.accounting
        assert a["unique"]["source_frames"] == len(read)
        assert a["unique"]["images"] == len(read) * cameras <= cap
        assert a["requests"]["images"] == sum(p.images for p in d.plans)
        assert a["requests"]["images"] >= a["unique"]["images"]
        assert (
            a["requests"]["repeated_images"]
            == a["requests"]["images"] - a["unique"]["images"]
        )
        seams = a["partition"]
        assert seams["left_out_images"] <= seams["greedy_left_out_images"]
    assert planned > 150, planned


def _resume_case(rng):
    """A synthetic episode, its coarse grid and the episode plan's settings
    as a run makes them (``cap`` is the frame cap less the coarse frames)."""
    n = int(rng.integers(40, 200))
    steps = rng.choice([0.1, 0.1, 0.1, 0.2, 0.3], size=n - 1)
    times = np.concatenate([[0.0], np.cumsum(steps)])
    cameras = int(rng.integers(1, 4))
    grid = sorted(
        {int(np.abs(times - t).argmin()) for t in np.arange(0, times[-1], 2.0)}
        | {n - 1}
    )
    most = int(rng.integers(len(grid) * cameras + 5, len(grid) * cameras + 400))
    settings = {
        "required": sorted(rng.uniform(0, times[-1], size=rng.integers(2, 6))),
        "tiers": [
            (
                sampling.CANDIDATES,
                [(t, f"c{i}", {}) for i, t in enumerate(rng.uniform(0, times[-1], 8))],
            )
        ],
        "window": float(rng.choice([0.3, 0.6, 1.0])),
        "spacing": float(rng.choice([0.1, 0.2])),
        "cameras": cameras,
        "cap": most - len(grid) * cameras,
        "max_windows": {sampling.CANDIDATES: int(rng.integers(1, 6))},
        "limit": None,
    }
    return times, grid, cameras, most, settings


def test_a_resumed_episode_plan_reads_the_same_frames_and_charges_them_once():
    """A batched refinement whose first requests were persisted and whose
    next one failed is planned again on resume. The episode plan takes no
    image limit, so the limit of that moment cannot change it; the frames
    the ledger holds are free, so the plan is the first one again -- not a
    smaller one charged twice -- and the ledger never passes the cap."""
    rng = np.random.default_rng(1015)
    planned = 0
    for _ in range(3000):
        times, grid, cameras, most, settings = _resume_case(rng)
        coarse = frozenset(grid)
        try:
            first = sampling.plan(
                times,
                held=coarse,
                held_images=len(coarse) * cameras,
                ledger_cap=most,
                **settings,
            )
        except Overflow:
            continue
        planned += 1
        chosen = sorted(first.positions)
        # Everything persisted, or only some of it (the first batches).
        for persisted in (chosen, chosen[: len(chosen) // 2]):
            ledger = coarse | frozenset(persisted)
            again = sampling.plan(
                times,
                held=ledger,
                held_images=len(ledger) * cameras,
                ledger_cap=most,
                **settings,
            )
            assert again.positions == first.positions
            assert again.windows() == first.windows()
            assert len(ledger | again.positions) * cameras <= most
    assert planned > 300, planned


def test_only_a_plan_frozen_at_the_episode_version_plans_the_episode():
    """An approved plan keeps the planner it was approved with: a plan
    frozen before the episode plan (v1, v2) is refined as it was."""
    assert sampling.plans_episode(sampling.PLANNER_VERSION)
    assert sampling.plans_episode(
        f"levi.events.evidence_planner.v{sampling.EPISODE_PLAN_SINCE}"
    )
    for old in (
        "levi.events.evidence_planner.v2",
        "levi.events.evidence_planner.v1",
        None,
        "",
        "levi.events.evidence_planner",
    ):
        assert not sampling.plans_episode(old), old


def test_a_single_request_has_one_account_for_both():
    a = sampling.single_accounting({"images": 30, "cameras": 2})
    assert a["batches"] == 1
    assert a["unique"] == {"source_frames": 15, "cameras": 2, "images": 30}
    assert a["requests"]["images"] == 30 and a["requests"]["per_batch"] == [30]
    assert a["requests"]["repeated_images"] == 0
    assert a["acquisition"]["status"] == "unmeasured"


def test_a_group_whose_own_boundaries_do_not_fit_is_refused():
    """Cuts whose group alone passes the image limit (one 21-frame window
    under 20) are refused, so the caller tries a coarser spacing instead of
    sending more images than the request holds."""
    from levi.agent.observations import ContextOverflow

    plan = episode([2.0, 8.0], [])
    with pytest.raises(ContextOverflow, match="draft's own boundaries"):
        sampling.episode_batches(
            TIMES,
            plan,
            [(2.0, [2.0]), (8.0, [8.0])],
            [0, 1, 2],
            window=W,
            spacing=S,
            cameras=1,
            limit=20,
        )


def test_delivery_needs_an_image_limit():
    plan = episode([2.0], [])
    with pytest.raises(ValueError, match="image limit"):
        sampling.episode_batches(
            TIMES,
            plan,
            [(2.0, [2.0])],
            [0, 1],
            window=W,
            spacing=S,
            cameras=1,
            limit=None,
        )
