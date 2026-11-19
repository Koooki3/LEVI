"""Release-pose guards at the FR3 send boundary, with a real bridge over a fake FR3."""

import threading
from dataclasses import replace

import pytest
from assist_rig import EULER, START, AssistEnv, build, matrix_to_quat_xyzw, rot
from test_auto_grasp import drive, gate_for, release_at, rig
from test_fr3_assist_gate import assist_token

from levi.automatic import fr3_bridge as bridge


def mutating_posts(env, start=0):
    return [route for route, _ in env.posts[start:] if route != "getstate"]


def shift_x(env):
    env.from_xyz[0] += 0.04
    env.target_xyz[0] += 0.04


def release_guard():
    return bridge.AssistReleaseGuard(START[0], START[1], EULER[2], 0.01, 0.1, 250)


def test_guarded_client_uses_the_post_confirmation_position(monkeypatch):
    r = build()
    r.robot.stop_admission()
    token = assist_token(r)
    confirm = r.robot._confirm_gripper

    def advance_and_shift():
        confirm()
        r.clock.advance(100_000_000)
        shift_x(r.env)

    monkeypatch.setattr(r.robot, "_confirm_gripper", advance_and_shift)
    with r.robot.assist_under_closed_gate(token=token) as send:
        result = send(
            [*START[:2], START[2] - 0.01, *EULER, 1.0], release_guard=release_guard()
        )
    assert result.executed == "no" and "release_pose_not_reached" in result.detail
    assert not mutating_posts(r.env)
    assert not r.robot.latch_state() and r.robot.admission_snapshot().mode == "closed"


@pytest.mark.parametrize("key", ["z-", "close"])
def test_release_key_rechecks_xy_after_a_pending_gripper_confirmation(monkeypatch, key):
    r = rig(obj_xy=START[:2], max_steps=120)
    gate = gate_for(r)
    reference = release_at(r)
    report = gate.assist_report
    confirm = r.robot._confirm_gripper
    injected = []

    def report_proposal(kind, data):
        report(kind, data)
        if kind != "proposal" or data["key"] != key or injected:
            return

        def confirm_then_drift():
            # A real already-in-flight open reply must observe two steady readings.
            r.robot._grip_pending = {
                "target": "open",
                "route": "open_gripper",
                "kind": "in_flight",
                "before": 1.0,
                "reply": "open gripper goal already in flight",
            }
            started = r.clock.now()
            confirm()
            assert r.clock.now() > started and r.robot._grip_pending is None
            injected.append(len(r.env.posts))
            shift_x(r.env)
            monkeypatch.setattr(r.robot, "_confirm_gripper", confirm)

        monkeypatch.setattr(r.robot, "_confirm_gripper", confirm_then_drift)

    monkeypatch.setattr(gate, "assist_report", report_proposal)
    outcome, _ = drive(r, gate, enter={"release_pose": reference})
    assert outcome == ("abort", "refused_release_pose_not_reached")
    assert len(injected) == 1
    assert not mutating_posts(r.env, injected[0])
    assert r.robot.admission_snapshot().mode == "closed" and r.fence.current is None
    if key == "z-":
        # Start a new takeover with the same gate/port and a visually located
        # target at the new position. It must be free to close outside the old XY.
        r.cam.obj = tuple(r.env._xyz()[:2])
        r.cam.elongated = False
        (next_outcome, _), _ = drive(r, gate)
        assert next_outcome == "handback" and r.cam.calls
        assert "close_gripper" in mutating_posts(r.env, injected[0])


@pytest.mark.parametrize(
    "feedback,reason",
    [
        ("yaw", "release_yaw_not_reached"),
        ("delayed", "release_alignment_stale"),
        ("absent_server_pose", "release_pose_unproven"),
        ("nonfinite_client_pose", "release_pose_unproven"),
    ],
)
def test_invalid_latest_read_refuses_before_first_motion_post(
    monkeypatch, feedback, reason
):
    r = build()
    read = r.env.get_observation
    if feedback == "yaw":
        q = [
            float(v)
            for v in matrix_to_quat_xyzw(rot(EULER[0], EULER[1], EULER[2] + 0.3))
        ]
        r.env.from_quat, r.env.target_quat = list(q), list(q)
    elif feedback == "absent_server_pose":
        r.env.drop_pose_in_state = True
    else:

        def invalid_read():
            value = read()
            if feedback == "delayed":
                r.clock.advance(251_000_000)
            else:
                value["robot_state"]["cartesian_position"][0] = float("nan")
            return value

        monkeypatch.setattr(r.env, "get_observation", invalid_read)

    r.robot.stop_admission()
    token = assist_token(r)
    with r.robot.assist_under_closed_gate(token=token) as send:
        result = send([*START, *EULER, 0.0], release_guard=release_guard())
    assert result.executed == "no" and reason in result.detail
    assert not mutating_posts(r.env)
    assert not r.robot.latch_state() and r.robot.admission_snapshot().mode == "closed"


def test_external_stop_during_bridge_confirmation_blocks_release_close(monkeypatch):
    stop = {"flag": False}
    r = rig(obj_xy=START[:2], max_steps=120, stop=stop)
    gate = gate_for(r)
    reference = release_at(r)
    report = gate.assist_report
    confirm = r.robot._confirm_gripper
    at_stop = []

    def report_proposal(kind, data):
        report(kind, data)
        if kind == "proposal" and data["key"] == "close":

            def confirm_then_stop():
                confirm()
                stop["flag"] = True
                at_stop.append(len(r.env.posts))
                monkeypatch.setattr(r.robot, "_confirm_gripper", confirm)

            monkeypatch.setattr(r.robot, "_confirm_gripper", confirm_then_stop)

    monkeypatch.setattr(gate, "assist_report", report_proposal)
    outcome, _ = drive(r, gate, enter={"release_pose": reference})
    assert outcome == ("stop", None)
    assert len(at_stop) == 1 and not mutating_posts(r.env, at_stop[0])
    assert r.robot.admission_snapshot().mode == "closed" and r.fence.current is None


@pytest.mark.parametrize("clear_first", [False, True])
def test_new_client_measurement_wins_even_after_initial_bridge_check(
    monkeypatch, clear_first
):
    r = build()
    client_step = r.env.step

    def client_observes_drift(action):
        if clear_first:
            r.env._post("clearerr")
        shift_x(r.env)
        return client_step(action)  # reads getstate again before its next POST

    monkeypatch.setattr(r.env, "step", client_observes_drift)
    r.robot.stop_admission()
    token = assist_token(r)
    with r.robot.assist_under_closed_gate(token=token) as send:
        result = send([*START, *EULER, 0.0], release_guard=release_guard())
    assert "release_pose_not_reached" in result.detail
    assert result.executed == ("unknown" if clear_first else "no")
    assert bool(r.robot.latch_state()) is clear_first
    assert r.robot.admission_snapshot().mode == "closed"
    assert mutating_posts(r.env) == (["clearerr"] if clear_first else [])


@pytest.mark.parametrize("first_guard_passes", [True, False])
def test_reference_is_scoped_to_one_assist_send_and_does_not_leak(first_guard_passes):
    r = build()
    r.robot.stop_admission()
    if not first_guard_passes:
        shift_x(r.env)
    token = assist_token(r)
    with r.robot.assist_under_closed_gate(token=token) as send:
        guarded = send([*START, *EULER, 1.0], release_guard=release_guard())
    assert guarded.executed == ("yes" if first_guard_passes else "no")
    if first_guard_passes:
        shift_x(r.env)
    before = len(r.env.posts)
    r.port.begin()
    with r.port.window("close"):
        r.port.gripper_step(0.0, r.env._xyz(), EULER)
    assert mutating_posts(r.env, before) == ["clearerr", "pose", "close_gripper"]
    assert r.robot.admission_snapshot().mode == "closed"


@pytest.mark.parametrize(
    "after,expected_writes",
    [
        ("clearerr", ["clearerr"]),
        ("pose", ["clearerr", "pose"]),
        ("close_gripper", ["clearerr", "pose", "close_gripper"]),
        (None, ["clearerr", "pose", "close_gripper"]),
    ],
)
def test_server_pose_is_read_after_each_write_ack(monkeypatch, after, expected_writes):
    r = build()
    post = r.env._post

    def move_at_ack(route, payload=None):
        reply = post(route, payload)
        if route == after:
            shift_x(r.env)
        return reply

    monkeypatch.setattr(r.env, "_post", move_at_ack)
    r.robot.stop_admission()
    with r.robot.assist_under_closed_gate(token=assist_token(r)) as send:
        result = send(
            [*START[:2], START[2] - 0.005, *EULER, 0.0], release_guard=release_guard()
        )
    assert mutating_posts(r.env) == expected_writes
    assert result.executed == ("unknown" if after else "yes")
    assert bool(r.robot.latch_state()) == bool(after)
    if after:
        assert result.detail == "release_pose_not_reached"
    routes = [route for route, _ in r.env.posts]
    for i, route in enumerate(routes):
        if route != "getstate":
            assert i and routes[i - 1] == "getstate"


def test_concurrent_off_target_measurement_at_final_admission_vetoes_write(monkeypatch):
    r = build()
    current = r.robot._assist_motion_current
    checks = []

    def observe_at_final_check():
        permitted = current()
        if r.robot._release_dispatch is not None:
            checks.append(True)
            if len(checks) == 2:
                shift_x(r.env)
                observer = threading.Thread(target=r.env._get_state)
                observer.start()
                observer.join(timeout=1)
                assert not observer.is_alive(), (
                    "status reads must stay independent of admission"
                )
        return permitted

    monkeypatch.setattr(r.robot, "_assist_motion_current", observe_at_final_check)
    r.robot.stop_admission()
    with r.robot.assist_under_closed_gate(token=assist_token(r)) as send:
        result = send([*START, *EULER, 0.0], release_guard=release_guard())
    assert len(checks) == 2
    assert (result.executed, result.detail) == ("no", "release_pose_not_reached")
    assert not mutating_posts(r.env) and not r.robot.latch_state()


@pytest.mark.parametrize("source", ["run_stop", "robot_stop"])
def test_stop_registered_at_final_admission_blocks_close(monkeypatch, source):
    r = build()
    current = r.robot._assist_motion_current
    calls = []
    stopped = threading.Event()

    def current_with_late_stop():
        calls.append(True)
        if len(calls) == 6:  # close: initial route check, then final admission
            stopped.set()
        return current()

    def probe():
        # A registry probe may consult the gate: its own lock must not invert
        # admission. Check this directly so a failed regression cannot hang.
        assert r.robot._admission_lock.acquire(blocking=False)
        r.robot._admission_lock.release()
        return stopped.is_set()

    guard = release_guard()
    if source == "run_stop":
        guard = replace(guard, stopped=probe)
    else:
        monkeypatch.setattr(r.robot, "stop_probe", probe)
    monkeypatch.setattr(r.robot, "_assist_motion_current", current_with_late_stop)
    r.robot.stop_admission()
    with r.robot.assist_under_closed_gate(token=assist_token(r)) as send:
        result = send([*START, *EULER, 0.0], release_guard=guard)
    assert (result.executed, result.detail) == ("unknown", "operator_stop")
    assert r.robot.held and r.robot.latch_state()
    assert mutating_posts(r.env) == ["clearerr", "pose"]


def test_contradictory_trailing_feedback_cannot_be_overwritten(monkeypatch):
    r = build()
    step = r.env.step

    def trailing_state(action):
        reply = step(action)
        shift_x(r.env)
        r.env._get_state()
        r.env.from_xyz[0] -= 0.04
        r.env.target_xyz[0] -= 0.04
        return reply

    monkeypatch.setattr(r.env, "step", trailing_state)
    r.robot.stop_admission()
    with r.robot.assist_under_closed_gate(token=assist_token(r)) as send:
        result = send([*START, *EULER, 0.0], release_guard=release_guard())
    assert (result.executed, result.detail) == ("unknown", "release_pose_not_reached")
    assert mutating_posts(r.env) == ["clearerr", "pose", "close_gripper"]
    assert r.robot.latch_state()


@pytest.mark.parametrize(
    "interrupt,reason",
    [
        ("stop", "operator_stop"),
        ("revoke", "revoked"),
        ("timeout", "release_alignment_stale"),
        ("latch", "release_guard_fault_locked"),
    ],
)
def test_authority_is_checked_after_the_fresh_read(monkeypatch, interrupt, reason):
    r = build()
    post = r.env._post

    def interrupt_during_read(route, payload=None):
        reply = post(route, payload)
        if route == "getstate" and mutating_posts(r.env) == ["clearerr"]:
            if interrupt == "stop":
                r.robot.stop_event.set()
            elif interrupt == "revoke":
                r.fence.revoke()
            elif interrupt == "timeout":
                r.clock.advance(251_000_000)
            else:
                r.robot.latched = "fake fault"
        return reply

    monkeypatch.setattr(r.env, "_post", interrupt_during_read)
    r.robot.stop_admission()
    with r.robot.assist_under_closed_gate(token=assist_token(r)) as send:
        result = send([*START, *EULER, 0.0], release_guard=release_guard())
    assert result.executed == "unknown" and reason in result.detail
    assert r.robot.latch_state() and r.robot.held
    assert mutating_posts(r.env) == ["clearerr"]


@pytest.mark.parametrize(
    "field, value",
    [("state_fresh", None), ("state_fresh", "false"), ("state_fresh", 0), ("ok", 0)],
)
def test_guarded_read_needs_explicit_boolean_freshness(monkeypatch, field, value):
    transport = AssistEnv._post

    def invalid_flag(env, route, payload=None):
        response = transport(env, route, payload)
        if route == "getstate":
            if value is None:
                response.pop(field)
            else:
                response[field] = value
        return response

    monkeypatch.setattr(AssistEnv, "_post", invalid_flag)
    r = build()
    r.robot.stop_admission()
    with r.robot.assist_under_closed_gate(token=assist_token(r)) as send:
        result = send([*START, *EULER, 0.0], release_guard=release_guard())
    assert (result.executed, result.detail) == ("no", "release_pose_unproven")
    assert not mutating_posts(r.env)


@pytest.mark.parametrize("moved", ["tool", "setpoint"])
def test_hold_stays_at_the_verified_height(moved):
    r = build()
    target = list(START)
    if moved == "tool":
        r.env.from_xyz[2] += 0.04
        r.env.target_xyz[2] += 0.04
    else:
        target[2] -= 0.04
    guard = replace(release_guard(), hold_z_m=START[2])
    r.robot.stop_admission()
    with r.robot.assist_under_closed_gate(token=assist_token(r)) as send:
        result = send([*target, *EULER, 1.0], release_guard=guard)
    assert (result.executed, result.detail) == (
        "no",
        "release_height_not_reached"
        if moved == "tool"
        else "release_setpoint_mismatch",
    )
    assert not mutating_posts(r.env)


def held_policy_rig():
    r = build()
    r.env.last_gripper_cmd = 0.0
    r.env.grip_from = r.env.grip_to = 0.35
    guard = bridge.AssistHoldingGuard(0.35, START[2] - 0.01, 0.02, 0.15, 0.50, 250)
    return r, assist_token(r, kind="policy_steps"), guard


@pytest.mark.parametrize(
    "changed, expected",
    [
        ("height", "handback_lift_lost"),
        ("drift", "handback_opening_mismatch"),
        ("open", "handback_opening_mismatch"),
        ("command", "handback_state_mismatch"),
    ],
)
def test_first_reset_checks_after_pending_gripper_ack(monkeypatch, changed, expected):
    r, token, guard = held_policy_rig()
    r.robot._grip_pending = {
        "target": "close",
        "route": "close_gripper",
        "kind": "in_flight",
        "before": 1.0,
        "reply": "close gripper goal already in flight",
    }
    confirm = r.robot._confirm_gripper

    def settle_then_change():
        before = r.clock.now()
        confirm()
        assert r.clock.now() > before and r.robot._grip_pending is None
        if changed == "height":
            r.env.from_xyz[2] -= 0.04
        elif changed == "command":
            r.env.last_gripper_cmd = 1.0
        else:
            r.env.grip_from = 1.0 if changed == "open" else 0.44

    monkeypatch.setattr(r.robot, "_confirm_gripper", settle_then_change)
    outcome = r.robot.first_reset_step(
        [*START, *EULER, 1.0], token=token, holding_guard=guard
    )
    assert (outcome.executed, outcome.detail) == ("no", expected)
    assert not mutating_posts(r.env) and not r.robot.latch_state() and r.robot.held


@pytest.mark.parametrize("after_clear", ["lost", "different_command", "unchanged"])
def test_first_policy_write_after_clearerr_keeps_its_actual_grasp(
    monkeypatch, after_clear
):
    r, token, guard = held_policy_rig()
    post = r.env._post

    def at_ack(route, payload=None):
        reply = post(route, payload)
        if route == "clearerr":
            if after_clear == "lost":
                r.env.grip_from = 0.1
            elif after_clear == "different_command":
                r.env.last_gripper_cmd = 1.0
        if route == "pose":
            # The policy has now taken over: a legal low placement then
            # opening does not need to maintain the previous lift baseline.
            r.env.from_xyz[2] -= 0.04
        return reply

    monkeypatch.setattr(r.env, "_post", at_ack)
    outcome = r.robot.first_reset_step(
        [*START, *EULER, 1.0], token=token, holding_guard=guard
    )
    if after_clear == "unchanged":
        assert outcome.executed == "yes"
        assert mutating_posts(r.env) == ["clearerr", "pose", "open_gripper"]
        assert r.env.last_gripper_cmd == 1.0
        return
    assert outcome.executed == "no" and outcome.detail.startswith("handback_")
    assert mutating_posts(r.env) == ["clearerr"] and r.robot.held
    assert not r.robot.latch_state() and r.robot.steps == 0


def test_first_policy_step_rejects_a_missing_guard_and_missing_own_read(monkeypatch):
    r, token, guard = held_policy_rig()
    action = [*START, *EULER, 1.0]
    outcome = r.robot.first_reset_step(action, token=token, holding_guard=None)
    assert (outcome.executed, outcome.detail) == ("no", "handback_guard_unavailable")
    stale = r.env.get_observation()
    monkeypatch.setattr(r.env, "get_observation", lambda: stale)
    outcome = r.robot.first_reset_step(action, token=token, holding_guard=guard)
    assert (outcome.executed, outcome.detail) == ("no", "handback_measurement_unproven")
    assert not mutating_posts(r.env)


@pytest.mark.parametrize("invalid", ["stale", "age", "generation", "aperture"])
def test_first_policy_step_needs_one_fresh_coherent_read(monkeypatch, invalid):
    post = AssistEnv._post

    def transport(env, route, payload=None):
        reply = post(env, route, payload)
        if route == "getstate" and invalid == "stale":
            reply.pop("state_fresh")
        return reply

    monkeypatch.setattr(AssistEnv, "_post", transport)
    r, token, guard = held_policy_rig()
    observe = r.env.get_observation

    def split_observation():
        result = observe()
        if invalid == "age":
            r.clock.advance(251_000_000)
        elif invalid == "generation":
            r.env._get_state()
        elif invalid == "aperture":
            result["robot_state"]["gripper_position"] = 0.36
        return result

    monkeypatch.setattr(r.env, "get_observation", split_observation)
    outcome = r.robot.first_reset_step(
        [*START, *EULER, 0.0], token=token, holding_guard=guard
    )
    assert (outcome.executed, outcome.detail) == ("no", "handback_measurement_unproven")
    assert not mutating_posts(r.env)


def test_first_release_policy_fault_after_physical_post_is_unknown():
    r, token, guard = held_policy_rig()
    r.env.fail_route = "pose"
    outcome = r.robot.first_reset_step(
        [*START, *EULER, 1.0], token=token, holding_guard=guard
    )
    assert outcome.executed == "unknown" and r.robot.held and r.robot.latch_state()
    assert mutating_posts(r.env) == ["clearerr", "pose"]
