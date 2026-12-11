"""Event identity (L2-EVT-MERGE-IDENTITY): a candidate fact is merged only
into a duplicate detection of the same fact -- same actor, same event type,
same source -- while overlapping evidence windows are read once and keep
every member's identity (``sampling.Window.member_candidate_ids``)."""

import numpy as np
import pandas as pd
import pytest

from levi.events import candidates, sampling
from levi.events.contracts import EventCandidate, SignalSource


def cand(cid, actor, event_type, at, salience=0.9, kind="measured", feature=None):
    feature = feature or ("action" if kind == "commanded" else "observation.state")
    return EventCandidate(
        id=cid,
        episode_index=0,
        event_type=event_type,
        actor_id=actor,
        center_time_s=at,
        time_window_s=(at - 0.1, at),
        source_frame_index=round(at * 10),
        sources=[SignalSource(feature=feature, dimension="gripper", kind=kind)],
        salience=salience,
    )


def proposed_ids(found):
    return sorted(c.id for c in found if c.status == "proposed")


# ------------------------------------------------------------ facts


def test_two_arms_closing_together_stay_two_candidates():
    """The reviewer's counterexample: left and right arm close at 10.0 s and
    10.3 s; the old rule folded the right arm's close into the left's."""
    found = candidates.merge(
        [
            cand("left_close", "left", "gripper_close", 10.0),
            cand("right_close", "right", "gripper_close", 10.3),
        ]
    )
    assert proposed_ids(found) == ["left_close", "right_close"]
    assert not [c for c in found if c.status == "merged"]


def test_close_and_open_of_one_arm_stay_two_candidates():
    found = candidates.merge(
        [
            cand("close", "arm_0", "gripper_close", 10.0),
            cand("open", "arm_0", "gripper_open", 10.3),
        ]
    )
    assert proposed_ids(found) == ["close", "open"]


def test_neighbouring_events_of_other_types_are_not_merged():
    """A change point next to a gripper close of the same arm is another
    fact (another detector, another meaning): both stay proposed."""
    found = candidates.merge(
        [
            cand("close", "arm_0", "gripper_close", 10.0),
            cand("cp", "arm_0", "change_point", 10.1, salience=0.6),
            cand("still", "arm_0", "still_start", 10.2, salience=0.3),
        ]
    )
    assert proposed_ids(found) == ["close", "cp", "still"]


def test_duplicate_detections_of_one_fact_are_still_merged():
    """The measured and the commanded gripper of one arm cross 0.2 s apart:
    the same fact, detected twice; the stronger keeps its time and takes the
    other's sources and window."""
    found = candidates.merge(
        [
            cand("measured", "arm_0", "gripper_close", 10.0),
            cand("commanded", "arm_0", "gripper_close", 10.2, kind="commanded"),
        ]
    )
    kept = [c for c in found if c.status == "proposed"]
    merged = [c for c in found if c.status == "merged"]
    assert [c.id for c in kept] == ["measured"]
    assert [c.id for c in merged] == ["commanded"]
    assert kept[0].center_time_s == 10.0
    assert {s.kind for s in kept[0].sources} == {"measured", "commanded"}
    assert kept[0].time_window_s == pytest.approx((9.9, 10.2))


def test_duplicates_merge_only_within_merge_seconds():
    found = candidates.merge(
        [
            cand("a", "arm_0", "gripper_close", 10.0),
            cand("b", "arm_0", "gripper_close", 10.6),
        ],
        0.5,
    )
    assert proposed_ids(found) == ["a", "b"]


def test_identity_merge_does_not_depend_on_input_order():
    found = [
        cand("l", "left", "gripper_close", 10.0),
        cand("r", "right", "gripper_close", 10.3),
        cand("l2", "left", "gripper_close", 10.2, kind="commanded"),
        cand("o", "left", "gripper_open", 10.4),
    ]
    first = candidates.merge(found)
    again = candidates.merge(list(reversed(found)))
    assert [(c.id, c.status) for c in first] == [(c.id, c.status) for c in again]
    assert proposed_ids(first) == ["l", "o", "r"]


TWO_ARMS = {
    "fps": 10,
    "features": {
        "observation.state": {
            "dtype": "float32",
            "shape": [8],
            "names": ["left_x", "left_y", "left_z", "left_gripper",
                      "right_x", "right_y", "right_z", "right_gripper"],
        },
        "timestamp": {"dtype": "float32", "shape": [1], "names": None},
    },
}  # fmt: skip


def test_read_keeps_both_arms_closing_within_merge_seconds():
    """End to end through ``candidates.read``: both arms close 0.3 s apart."""
    n = 120
    t = np.arange(n) / 10
    left = np.where(t < 5.0, 1.0, 0.0)
    right = np.where(t < 5.3, 1.0, 0.0)
    rows = [
        [0.4, 0.0, 0.1, float(left[i]), 0.6, 0.0, 0.1, float(right[i])]
        for i in range(n)
    ]
    data = pd.DataFrame({"timestamp": t, "observation.state": rows})
    found = candidates.read(data, TWO_ARMS, sources=("gripper",))
    closes = {
        (c.actor_id, c.event_type)
        for c in found
        if c.status == "proposed" and c.event_type == "gripper_close"
    }
    assert closes == {("left", "gripper_close"), ("right", "gripper_close")}


# ------------------------------------------------------------ windows

TIMES = np.arange(200) / 10


def plan(**kw):
    args = {
        "required": [],
        "tiers": [],
        "window": 1.0,
        "spacing": 0.1,
        "cameras": 1,
        "cap": 400,
    }
    return sampling.plan(TIMES, **{**args, **kw})


def test_overlapping_candidate_windows_are_one_window_with_every_member():
    items = sampling.candidate_windows(
        [(10.0, "left_close", {}), (10.3, "right_close", {}), (15.0, "far", {})],
        0.5,
    )
    assert [(at, key) for at, key, _, _ in items] == [
        (10.0, "left_close"),
        (15.0, "far"),
    ]
    assert [m[0] for m in items[0][3]] == ["left_close", "right_close"]
    result = plan(tiers=[(sampling.CANDIDATES, items)])
    first, _ = result.accepted[0]
    assert first.member_candidate_ids == ("left_close", "right_close")
    # One read of the frames both members need: each member's own window.
    left = sampling.window_positions(TIMES, 10.0, 1.0, 0.1)
    right = sampling.window_positions(TIMES, 10.3, 1.0, 0.1)
    assert first.positions == left | right
    summary = result.summary()
    assert summary["accepted"][0]["members"] == ["left_close", "right_close"]
    assert summary["member_context"]["missing_before"] == []
    assert summary["member_context"]["missing_after"] == []
    assert summary["member_context"]["members"] == 3


def test_a_refinement_reads_every_member_of_a_shared_window():
    """``read_at`` gives the instants whose windows (``frame_scope``'s
    arithmetic) are exactly the planned frames: each member's time, so the
    frames read are the frames planned and the cap holds."""
    items = sampling.candidate_windows(
        [(10.0, "l", {}), (10.3, "r", {}), (15.0, "far", {})], 0.5
    )
    result = plan(required=[2.0], tiers=[(sampling.CANDIDATES, items)])
    assert result.windows() == [10.0, 15.0]
    assert result.read_at() == [10.0, 10.3, 15.0]
    read = set()
    for t in [2.0, *result.read_at()]:
        read |= sampling.window_positions(TIMES, t, 1.0, 0.1)
    assert read == result.positions


def test_a_shared_window_counts_once_against_max_windows():
    items = sampling.candidate_windows(
        [(10.0, "l", {}), (10.3, "r", {}), (15.0, "far", {})], 0.5
    )
    result = plan(
        tiers=[(sampling.CANDIDATES, items)],
        max_windows={sampling.CANDIDATES: 1},
    )
    assert [w.member_candidate_ids for w, _ in result.accepted] == [("l", "r")]
    assert [(w.key, why) for w, why in result.skipped] == [("far", "max_windows")]
    # A skipped window still names its members.
    assert result.summary()["skipped"][0]["members"] == ["far"]


def test_members_of_a_covered_window_keep_their_identity():
    items = sampling.candidate_windows([(10.0, "a", {}), (10.2, "b", {})], 0.5)
    result = plan(required=[10.0, 10.2], tiers=[(sampling.CANDIDATES, items)])
    assert [w.member_candidate_ids for w in result.covered] == [("a", "b")]
    assert result.summary()["member_context"]["members"] == 2


def test_member_context_reports_a_member_without_frames_before_it():
    """A member at the episode's first frame has nothing before it: the plan
    says so instead of claiming two-sided evidence."""
    items = sampling.candidate_windows([(0.0, "start", {}), (0.2, "next", {})], 0.5)
    result = plan(tiers=[(sampling.CANDIDATES, items)])
    context = result.summary()["member_context"]
    assert context["missing_before"] == ["start"]
    assert context["missing_after"] == []


def test_windows_without_members_plan_as_before():
    """Tier items of three fields (the change windows, older callers) plan
    exactly as they did: positions around ``at`` only, no members."""
    result = plan(tiers=[(sampling.UNCERTAIN, [(5.0, "v0", {})])])
    w, _ = result.accepted[0]
    assert w.member_candidate_ids == ()
    assert w.positions == sampling.window_positions(TIMES, 5.0, 1.0, 0.1)
    assert "members" not in result.summary()["accepted"][0]


def test_merge_version_is_approved_with_an_on_plan(monkeypatch):
    before = candidates.algorithm()
    assert before["constants"]["candidates.MERGE_VERSION"] == candidates.MERGE_VERSION
    assert candidates.MERGE_VERSION.endswith(".v2")
    assert before["version"] == sampling.PLANNER_VERSION
    monkeypatch.setattr(candidates, "MERGE_VERSION", "levi.events.candidate_merge.v1")
    assert candidates.algorithm()["sha256"] != before["sha256"]
