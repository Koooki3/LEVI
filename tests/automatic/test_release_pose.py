"""Forward release references for the automatic reset grasp, on in-process fakes."""

import json

import pytest
from subtask_rig import FORWARD, REVERSE, notes
from test_subtask_grasp_assist import make

from levi.automatic import subtask_loop as st
from levi.automatic.orchestrator import Episode, Orchestrator


def pose(x, grip):
    return {"pose": [x, 0.1, 0.12, 3.1, 0.0, 0.5, grip], "state_fresh": True}


def enter_report(
    tmp_path, frames, checks, *, steps=6, forward=None, early=None, final="open"
):
    """Run the forward plan, checks, and reverse dispatch up to assist entry.
    Each list supplies one episode's committed observations; an open gripper
    after the script represents continued open observations."""
    rig = make(
        tmp_path,
        [],
        plans=[st.plan_answer(forward or FORWARD[:1]), st.plan_answer(REVERSE[:1])],
        subtask_max_steps=steps,
        subtask_early_check=early,
        assist_over={
            "grasp_source": "auto",
            "handoff": "holding_fact",
            "grasp_height": ["pink plate|0.075"],
        },
    )
    rig.vlm.check_script = st.checks(*checks)
    original = rig.robot.observe
    rig.post_action_reads = 0

    def observe():
        row = original()
        ctx = rig.orch.ctx
        if ctx is not None and rig.orch.state == "FORWARD_ACTIVE":
            segment = frames[ctx.number - 1]
            row.update(
                segment[ctx.last_step]
                if ctx.last_step < len(segment)
                else pose(0.52, 1.0)
            )
        elif ctx is not None and rig.orch.state == "ROBOT_HOME":
            rig.post_action_reads += 1
            if final == "unavailable":
                raise OSError("missing end observation")
            if final == "timeout":
                rig.clock.advance(3_000_000_000)
            stamp = rig.clock.now()
            opening = 0.2 if final == "blocked" else 1.0
            row.update(pose(0.52, 0.0 if final == "closed" else 1.0))
            row["observed_ns"] = stamp
            row["robot_state"] = {"gripper_position": opening}
            if final != "unproven":
                row["gripper_measurement"] = {
                    "route": "getstate",
                    "field": "gripper_pos",
                    "clock_domain": rig.clock.domain,
                    "generation": 10,
                    "read_from_ns": stamp,
                    "read_through_ns": stamp,
                    "value": opening,
                }
        return row

    rig.robot.observe = observe
    if final == "opposite_strict_read":

        def strict_read(*, max_age_ms):
            assert max_age_ms == 250
            row = observe()
            row["robot_state"]["gripper_position"] = 0.2
            row["gripper_measurement"]["value"] = 0.2
            return row

        rig.robot.observe_grasp_feedback = strict_read
    rig.orch.run()
    (entry,) = [data for kind, data in rig.gate.reports if kind == "enter"]
    return rig, entry


def test_failed_attempt_cannot_locate_the_object_for_an_accepted_retry(tmp_path):
    rig, entry = enter_report(
        tmp_path,
        [
            [pose(0.41, 0), pose(0.46, 1)],
            [pose(0.51, 1)] * 3 + [pose(0.52, 0)] * 3,
        ],
        [False, True],
    )
    assert len(notes(rig.orch, st.NOTE_RETRY)) == 1
    assert rig.post_action_reads == 0
    assert "release_pose" not in entry


def test_last_release_in_the_accepted_attempt_reaches_reverse_assist(tmp_path):
    rig, entry = enter_report(
        tmp_path,
        [[pose(0.41, 0), pose(0.42, 1), pose(0.45, 0), pose(0.46, 1)]],
        [True],
    )
    assert entry["release_pose"] == {
        "xyz": [0.46, 0.1, 0.12],
        "euler": [3.1, 0.0, 0.5],
    }
    assert rig.post_action_reads == 1
    (check,) = notes(rig.orch, "subtask_release_check")
    assert check["accepted"] is True
    proof = json.loads((rig.directory / check["file"]).read_text())
    assert proof["opening"] == proof["command"] == 1
    assert proof["generation"] == 10
    assert proof["captured_ms"] == proof["began_ns"] // 1_000_000


@pytest.mark.parametrize("reclosed", [False, True])
def test_early_check_continuation_shares_an_attempt_but_never_synthesizes_an_edge(
    tmp_path, reclosed
):
    first = [pose(0.41, 0), pose(0.46, 1)] + [pose(0.47, 0 if reclosed else 1)] * 38
    rig, entry = enter_report(
        tmp_path,
        [first, [pose(0.49, 1)]],
        [False, True],
        steps=43,
        early=st.EarlyCheck(
            every_steps=40, min_steps=1, cooldown_steps=1, max_checks=1
        ),
    )
    assert len(notes(rig.orch, st.NOTE_CONTINUED)) == 1
    if reclosed:
        assert "release_pose" not in entry
    else:
        assert entry["release_pose"]["xyz"][0] == 0.46


@pytest.mark.parametrize("moved", FORWARD[0])
def test_moving_the_object_again_or_moving_its_support_voids_the_earlier_release(
    tmp_path, moved
):
    _, entry = enter_report(
        tmp_path,
        [[pose(0.4, 0), pose(0.42, 1)], [pose(0.50, 1)]],
        [True, True],
        forward=[FORWARD[0], (moved, "table")],
    )
    assert "release_pose" not in entry


@pytest.mark.parametrize(
    "bad",
    [
        {},
        {"pose": [1, 2]},
        pose(float("nan"), 1),
        pose(0.49, 2),
        {**pose(0.49, 1), "state_fresh": False},
    ],
)
def test_bad_measurement_breaks_the_edge_and_voids_an_older_release(bad):
    task = st.Subtask(0, "eggplant", "plate", (), "move")
    orch = object.__new__(Orchestrator)
    orch.sub = st.SubtaskState(phase="forward", round_id="recorded:round1", plan=[task])
    orch._pending_release = None
    orch._release_poses = {}
    ctx = Episode("forward", "segment", 1, 1)
    for ctx.last_step, row in enumerate(
        [pose(0.40, 0), pose(0.41, 1), bad, pose(0.44, 1)]
    ):
        orch._watch_release(ctx, row)
    ctx.sealed = "complete"
    orch._finish_release_attempt(ctx, True)
    assert orch._release_poses == {}


def test_stale_state_at_open_cannot_locate_a_release(tmp_path):
    _, entry = enter_report(
        tmp_path,
        [[pose(0.41, 0), {**pose(0.46, 1), "state_fresh": False}]],
        [True],
    )
    assert "release_pose" not in entry


@pytest.mark.parametrize(
    ("final", "reason"),
    [
        ("closed", "final_command_not_open"),
        ("blocked", "measured_not_open"),
        ("opposite_strict_read", "measured_not_open"),
        ("unproven", "opening_unproven"),
        ("unavailable", "observation_unavailable"),
        ("timeout", "observation_timed_out"),
    ],
)
def test_feedback_after_the_final_action_can_veto_the_recorded_release(
    tmp_path, final, reason
):
    rig, entry = enter_report(
        tmp_path, [[pose(0.4, 0), pose(0.46, 1)]], [True], final=final
    )
    assert "release_pose" not in entry
    assert rig.post_action_reads == 1
    (check,) = notes(rig.orch, "subtask_release_check")
    assert check["accepted"] is False
    assert check["reason"] == reason


def test_repeated_camera_sequences_cancel_an_earlier_release(tmp_path):
    meta = {view: {"seq": 1, "age_ms": 2.0} for view in ("side", "wrist")}
    rows = [{**pose(0.46, grip), "image_meta": meta} for grip in (0, 1, 1)]
    _, entry = enter_report(tmp_path, [rows], [True])
    assert "release_pose" not in entry


def test_an_uncommitted_gap_cannot_create_a_release():
    task = st.Subtask(0, "eggplant", "plate", (), "move")
    orch = object.__new__(Orchestrator)
    orch.sub = st.SubtaskState(phase="forward", round_id="r", plan=[task])
    orch._pending_release = None
    orch._release_poses = {}
    ctx = Episode("forward", "segment", 1, 1)
    orch._watch_release(ctx, pose(0.40, 0))
    ctx.last_step = 2
    orch._watch_release(ctx, pose(0.44, 1))
    ctx.sealed = "complete"
    orch._finish_release_attempt(ctx, True)
    assert orch._release_poses == {}


def test_replanning_clears_even_an_already_accepted_release(tmp_path):
    rig, entry = enter_report(tmp_path, [[pose(0.41, 0), pose(0.46, 1)]], [True])
    assert "release_pose" in entry
    # Even if the replacement plan is refused, no old location survives it.
    rig.orch._vlm_wake = lambda: "unavailable"
    rig.orch._sub_wait = lambda reason: None
    rig.orch._plan_forward()
    assert rig.orch._release_poses == {}
    assert rig.orch._pending_release is None
