"""Required camera metadata fails before startup motion; fake I/O only."""

from pathlib import Path
from types import SimpleNamespace as NS

import pytest
from test_camera_frame_bus import Env, StaleFrameError, bridge, raw_meta
from test_fr3_bridge import no_network, rig  # noqa: F401

from levi.automatic import fr3_bridge as B
from levi.automatic import fr3_run as R
from levi.automatic import state_machine as sm
from levi.automatic.journal import Journal


def require_frame_age(r):
    """Set the limit; with it LEVI copies it into every camera's own kwargs,
    so the fake openpi must hand out one dict per camera."""
    r.binding["safety"]["max_frame_age_ms"] = 150
    r.modules[0].build_camera_kwargs = lambda args: {
        "side": {"camera_id": args.view_camera_id},
        "wrist": {"camera_id": args.wrist_camera_id},
    }


def actual_robot(r):
    client, health, env_module, *_ = r.modules
    env = env_module.RobotEnv(do_reset=False)
    guard = health.Fr3Guard()
    guard.attach(env)
    robot = B.Robot(
        env,
        guard,
        client,
        NS(**r.binding["safety"]),
        r.clock,
        sm.MotionFence(),
        tolerance_mm=5,
        require_image_meta=True,
    )
    return robot, env


@pytest.mark.parametrize("meta", [None, {}, {"view1": raw_meta()["view1"]}])
def test_required_metadata_refuses_entry_before_warmup_or_recording(
    tmp_path, monkeypatch, meta
):
    r = rig(tmp_path, monkeypatch)
    require_frame_age(r)
    env_class = r.modules[2].RobotEnv
    original = env_class.get_observation

    def observe(self):
        value = original(self)
        value["image_meta"] = meta
        return value

    monkeypatch.setattr(env_class, "get_observation", observe)
    monkeypatch.setattr(
        r.modules[0], "_query_policy", lambda *a: pytest.fail("warmup reached")
    )
    with pytest.raises(ValueError, match="start pose refused.*image_meta"):
        R.execute(r.job, r.binding, load_modules=lambda binding: r.modules)
    assert not any(call[0] == "route" for call in r.calls)
    assert not (Path(r.job["rollout_root"]) / ".aeri/runs/real-test").exists()
    assert r.calls[-1][0] == "closed"


@pytest.mark.parametrize("allow_home", [False, True])
@pytest.mark.parametrize("failure", ["missing", "malformed", "stale"])
def test_bad_required_camera_cannot_be_deferred_to_startup_home(
    tmp_path, monkeypatch, allow_home, failure
):
    r = rig(tmp_path, monkeypatch)
    robot, env = actual_robot(r)
    env.pose[0] += 0.05  # an otherwise deferrable startup-home deviation
    original = env.get_observation

    def observe():
        if failure == "stale":
            raise StaleFrameError("camera frame is stale")
        value = original()
        if failure == "malformed":
            value["image_meta"] = {"view1": raw_meta()["view1"]}
        return value

    env.get_observation = observe
    try:
        with pytest.raises(ValueError, match="start pose refused.*unreadable"):
            R.start_gate(robot, allow_start_home=allow_home)
        assert robot.raw is None
        assert not robot.latch_state()  # a read-only refusal does not unlock or relatch
        assert not any(call[0] == "route" for call in r.calls)
    finally:
        env.close()


@pytest.mark.parametrize("required", [False, True])
def test_optional_old_camera_and_valid_required_camera_still_complete(
    tmp_path, monkeypatch, required
):
    r = rig(tmp_path, monkeypatch)
    if required:
        require_frame_age(r)
        env_class = r.modules[2].RobotEnv
        original = env_class.get_observation

        def observe(self):
            value = original(self)
            value["image_meta"] = raw_meta(self.count, self.count + 1)
            return value

        monkeypatch.setattr(env_class, "get_observation", observe)
    assert (
        R.execute(r.job, r.binding, load_modules=lambda binding: r.modules)
        == "COMPLETED"
    )


def test_rejected_metadata_is_not_published_as_policy_raw():
    env = Env(meta=raw_meta())
    robot = bridge(env, require_image_meta=True)
    first = robot.observe()
    env.meta = {"view1": raw_meta()["view1"]}
    with pytest.raises(TypeError, match="image_meta"):
        robot.observe()
    assert robot.raw is first["raw"]
    env.meta = None
    with pytest.raises(ValueError, match="cannot enforce"):
        robot.observe()
    assert robot.raw is first["raw"]


def test_stale_second_observation_in_step_sends_no_motion_and_fault_locks(
    tmp_path, monkeypatch
):
    r = rig(tmp_path, monkeypatch)
    env_class = r.modules[2].RobotEnv
    original_observe = env_class.get_observation
    original_step = B.Robot.step
    inside_step = []
    outcomes = []

    def observe(self):
        if inside_step:
            raise StaleFrameError("second observation is stale")
        return original_observe(self)

    def step(self, action, *, token):
        # The normal control-loop observe succeeded; _send takes another
        # snapshot before clearerr/pose. Its exception must retain the latch.
        assert self.raw is not None
        inside_step.append(True)
        try:
            result = original_step(self, action, token=token)
            outcomes.append((result, self.latch_state()))
            return result
        finally:
            inside_step.clear()

    monkeypatch.setattr(env_class, "get_observation", observe)
    monkeypatch.setattr(B.Robot, "step", step)
    assert (
        R.execute(r.job, r.binding, load_modules=lambda binding: r.modules)
        == "FAULT_LOCKED"
    )
    assert len(outcomes) == 1
    result, latched = outcomes[0]
    assert result.executed == "no" and "second observation is stale" in result.detail
    assert latched
    assert not any(call[0] == "route" for call in r.calls)
    directory = Path(r.job["rollout_root"]) / ".aeri/runs/real-test"
    events = Journal.read(directory).events
    last = [event for event in events if event.record == "committed"][-1]
    assert last.to_state == "FAULT_LOCKED" and last.reason == "safety_stop"
    assert sm.check_journal(events) == []


def test_required_metadata_is_rechecked_after_successful_warmup(tmp_path, monkeypatch):
    from levi.automatic import fr3_media

    r = rig(tmp_path, monkeypatch)
    require_frame_age(r)
    env_class = r.modules[2].RobotEnv
    original_observe = env_class.get_observation
    original_query = r.modules[0]._query_policy
    warmed = []
    trace = []

    def observe(self):
        value = original_observe(self)
        if not warmed:
            value["image_meta"] = raw_meta(self.count, self.count + 1)
            trace.append("valid_observation")
        else:
            trace.append("missing_metadata")
        return value

    def query(*args):
        assert args[1]["image_meta"]  # warmup itself receives a valid snapshot
        actions = original_query(*args)
        warmed.append(True)
        trace.append("warmup_completed")
        return actions

    def forbidden(*args, **kwargs):
        pytest.fail("second camera gate must refuse before recorder/session/home")

    monkeypatch.setattr(env_class, "get_observation", observe)
    monkeypatch.setattr(r.modules[0], "_query_policy", query)
    monkeypatch.setattr(fr3_media, "Media", forbidden)
    monkeypatch.setattr(fr3_media, "Recorder", forbidden)
    monkeypatch.setattr(R, "SessionFiles", forbidden)
    monkeypatch.setattr(B.Robot, "home", forbidden)
    monkeypatch.setattr(B.Robot, "home_under_closed_gate", forbidden)
    with pytest.raises(ValueError, match="start pose refused.*image_meta"):
        R.execute(r.job, r.binding, load_modules=lambda binding: r.modules)
    assert warmed == [True]
    assert trace[0] == "valid_observation"
    assert trace[-2:] == ["warmup_completed", "missing_metadata"]
    assert not any(call[0] == "route" for call in r.calls)
    assert not (Path(r.job["rollout_root"]) / ".aeri/runs/real-test").exists()
    assert r.calls[-1][0] == "closed"
