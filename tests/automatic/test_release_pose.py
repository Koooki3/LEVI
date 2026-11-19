"""Where the forward policy let go (``Orchestrator._watch_release``, 2026-11-19): the
automatic grasp of the reverse loop goes back there first. On fakes: only the
observed commanded gripper going from closed to open in a forward episode counts."""

from types import SimpleNamespace

from levi.automatic.orchestrator import Orchestrator


def fake(round_no=1, pick="purple_eggplant_1"):
    sub = SimpleNamespace(round_no=round_no, current=lambda: SimpleNamespace(pick=pick))
    return SimpleNamespace(sub=sub, _release_poses={}, _release_watch=("", None))


def obs(x, grip, rz=0.5):
    return {"pose": [x, 0.1, 0.12, 3.1, 0.0, rz, grip]}


def feed(me, role, frames, episode="ep1"):
    ctx = SimpleNamespace(role=role, episode_id=episode)
    for o in frames:
        Orchestrator._watch_release(me, ctx, o)


def test_the_pose_where_the_gripper_opened_is_kept_per_round_and_object():
    me = fake()
    feed(
        me,
        "forward",
        [obs(0.40, 1.0), obs(0.41, 0.0), obs(0.45, 0.0), obs(0.46, 1.0), obs(0.5, 1.0)],
    )
    assert me._release_poses == {
        (1, "purple_eggplant_1"): {"xyz": [0.46, 0.1, 0.12], "euler": [3.1, 0.0, 0.5]}
    }


def test_the_last_opening_of_the_episode_wins():
    me = fake()
    feed(me, "forward", [obs(0.4, 0.0), obs(0.41, 1.0), obs(0.42, 0.0), obs(0.48, 1.0)])
    assert me._release_poses[(1, "purple_eggplant_1")]["xyz"][0] == 0.48


def test_reset_episodes_and_episode_boundaries_record_nothing():
    me = fake()
    feed(me, "reset", [obs(0.4, 0.0), obs(0.41, 1.0)])
    # A new episode that starts open after one that ended closed is no release.
    feed(me, "forward", [obs(0.4, 0.0)], episode="a")
    feed(me, "forward", [obs(0.4, 1.0)], episode="b")
    assert me._release_poses == {}


def test_a_malformed_pose_is_ignored():
    me = fake()
    feed(me, "forward", [{"pose": [1, 2]}, {"pose": None}, {}, obs(float("nan"), 1.0)])
    assert me._release_poses == {}


def test_outside_the_subtask_loop_nothing_is_recorded():
    me = fake()
    me.sub = None
    feed(me, "forward", [obs(0.4, 0.0), obs(0.41, 1.0)])
    assert me._release_poses == {}
