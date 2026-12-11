"""Opt-in cross-repository seam, using only an extracted immutable openpi blob.

Parent supplies LEVI_TEST_OPENPI_FR3_ENV (under this checkout's .state/tmp)
and LEVI_TEST_OPENPI_FR3_ENV_SHA256. Neither set: explicit skip, not evidence.
Pinned commit: 219a4fc7a59b3c4bb58e2f776f50c7c318f415af,
path: examples/fr3_local/fr3_env.py. Never import the user's openpi checkout.
Real producer/bridge/media/policy adapter/VLM capture, fake SDK/query/encoder;
no SDK, camera, robot, HTTP server or socket is used.
Opt-in execution needs requests and scipy in the private test environment.
"""

import csv
import hashlib
import os
import queue
import socket
import sys
import types
import uuid
from pathlib import Path
from types import SimpleNamespace as NS

import numpy as np
import pytest
from aeri_harness import fake

from levi.automatic import camera_meta as CM
from levi.automatic import fr3_bridge as B
from levi.automatic.fr3_media import Media
from levi.automatic.state_machine import MotionFence
from levi.automatic.subtask_vlm import VllmSubtaskVlm

PINNED_SHA256 = "9c8e2cc09bb1e53d7e18078036f17ccedae121bb65358f8d402f8a0a24676bbe"


@pytest.fixture(autouse=True)
def no_io(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("frame-chain test attempted real network/HTTP")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket.socket, "connect_ex", refuse)
    monkeypatch.setattr(socket.socket, "sendto", refuse)
    monkeypatch.setattr(socket.socket, "send", refuse)
    monkeypatch.setattr(socket.socket, "sendall", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


def pinned_source():
    supplied = os.environ.get("LEVI_TEST_OPENPI_FR3_ENV")
    digest = os.environ.get("LEVI_TEST_OPENPI_FR3_ENV_SHA256")
    if supplied is None and digest is None:
        pytest.skip(
            "explicit pinned openpi source and SHA256 not supplied; seam not exercised"
        )
    assert supplied and digest, "both source and expected SHA256 are required"
    assert digest == PINNED_SHA256, (
        "expected SHA256 does not name the pinned openpi blob"
    )
    root = Path(__file__).absolute().parents[2]
    allowed = root / ".state" / "tmp"
    path = Path(os.path.abspath(supplied))
    assert path.is_relative_to(allowed), (
        "source must be extracted under this checkout's .state/tmp"
    )
    for part in (path, *path.parents):
        assert not part.is_symlink(), "source path must not contain symlinks"
        if part == root:
            break
    assert path.is_file(), "pinned source must be a regular file"
    with path.open("rb") as stream:
        source = stream.read(128 * 1024 + 1)
    assert len(source) <= 128 * 1024, "unexpected source size"
    assert hashlib.sha256(source).hexdigest() == digest, "pinned source SHA256 mismatch"
    return path, source


@pytest.mark.parametrize(
    "source,digest",
    [
        (None, None),
        ("", ""),
        ("", None),
        (None, ""),
        ("", PINNED_SHA256),
        ("not-loaded.py", ""),
        ("not-loaded.py", None),
        (None, PINNED_SHA256),
        ("not-loaded.py", "wrong-digest"),
    ],
)
def test_source_configuration_skips_only_when_unset(monkeypatch, source, digest):
    for key, value in (
        ("LEVI_TEST_OPENPI_FR3_ENV", source),
        ("LEVI_TEST_OPENPI_FR3_ENV_SHA256", digest),
    ):
        if value is None:
            monkeypatch.delenv(key, raising=False)
        else:
            monkeypatch.setenv(key, value)

    def no_read(*args, **kwargs):
        pytest.fail("invalid source configuration must not read a file")

    monkeypatch.setattr(Path, "open", no_read)
    expected = (
        pytest.skip.Exception if source is None and digest is None else AssertionError
    )
    with pytest.raises(expected):
        pinned_source()


class FakeSdk(types.ModuleType):
    """Queues drive the production reader threads; empty waits are bounded."""

    def __init__(self):
        super().__init__("pyrealsense2")
        self.timestamp_domain = NS(global_time=1, system_time=2, hardware_clock=3)
        self.stream, self.format = NS(color="color"), NS(bgr8="bgr8")
        self.pipelines = {}

    class config:
        def enable_device(self, serial):
            self.serial = serial

        def enable_stream(self, *args):
            pass

    def pipeline(self):
        sdk = self

        class Pipeline:
            def __init__(self):
                self.frames = queue.Queue()
                self.stopped = False

            def start(self, config):
                sdk.pipelines[config.serial] = self
                return NS(get_device=lambda: NS(query_sensors=list))

            def wait_for_frames(self):
                try:
                    color = self.frames.get(timeout=0.01)
                except queue.Empty:
                    color = None
                return NS(get_color_frame=lambda: color)

            def stop(self):
                self.stopped = True

        return Pipeline()


@pytest.fixture
def chain(monkeypatch, request):
    path, source = pinned_source()
    try:
        import requests
    except ImportError as exc:
        pytest.fail(
            f"enabled frame-chain test requires private requests dependency: {exc}"
        )

    def refuse_http(*args, **kwargs):
        raise AssertionError("frame-chain test attempted real HTTP")

    monkeypatch.setattr(requests.sessions.Session, "request", refuse_http)
    sdk = FakeSdk()
    monkeypatch.setitem(sys.modules, "pyrealsense2", sdk)
    name = "_openpi_frame_chain_" + uuid.uuid4().hex
    module = types.ModuleType(name)
    module.__file__ = str(path)
    # dataclass resolves its module during exec; no importlib loader/pycache.
    monkeypatch.setitem(sys.modules, name, module)
    exec(compile(source, str(path), "exec"), module.__dict__)  # noqa: S102 - hash-pinned source only
    now = [1_000_000_000]
    module._monotonic_ns = lambda: now[0]
    monkeypatch.setattr(
        module.RobotEnv,
        "_get_state",
        lambda self: {
            "pose": [0.4, 0.0, 0.2, 0.0, 0.0, 0.0, 1.0],
            "q": [0.0] * 7,
            "gripper_pos": 1.0,
        },
    )
    # do_reset=False is essential; any accidental _post is independently refused.
    monkeypatch.setattr(
        module.RobotEnv, "_post", lambda *a, **kw: pytest.fail("robot HTTP attempted")
    )
    env = module.RobotEnv.__new__(module.RobotEnv)
    env._cameras = {}

    def close():
        env.close()
        assert all(not camera._thread.is_alive() for camera in env._cameras.values())
        assert all(pipeline.stopped for pipeline in sdk.pipelines.values())

    # Also closes any readers created before a fixture setup failure.
    request.addfinalizer(close)
    env.__init__(
        do_reset=False,
        camera_kwargs={
            "view1": {"serial_number": "side-fake", "max_frame_age_ms": 100},
            "hand": {"serial_number": "wrist-fake", "max_frame_age_ms": 100},
        },
    )
    clock = fake.FakeClock()
    guard = NS(tripped=None, check=lambda force=False: NS(status="ok", reasons=[]))
    robot = B.Robot(
        env,
        guard,
        NS(),
        NS(),
        clock,
        MotionFence(),
        tolerance_mm=5,
        require_image_meta=True,
    )

    def publish(camera, pixel, capture_ms, expected_seq):
        color = NS(
            get_data=lambda: np.full((4, 4, 3), pixel, dtype=np.uint8),
            get_timestamp=lambda: capture_ms,
            get_frame_timestamp_domain=lambda: sdk.timestamp_domain.global_time,
        )
        serial = "side-fake" if camera == "view1" else "wrist-fake"
        sdk.pipelines[serial].frames.put(color)
        ring = env._cameras[camera].ring
        with ring._cond:
            assert ring._cond.wait_for(
                lambda: ring._next_seq > expected_seq, timeout=2
            ), "reader failed to publish"
        frame = ring.latest()
        assert frame.seq == expected_seq
        assert np.all(frame.image == pixel)
        assert frame.t_capture_ns == round(capture_ms * 1e6)
        assert frame.t_arrival_ns == now[0]
        return frame

    return NS(
        env=env,
        robot=robot,
        module=module,
        sdk=sdk,
        now=now,
        publish=publish,
        clock=clock,
    )


def test_real_producer_frames_reach_policy_csv_and_fresh_vlm_capture(chain, tmp_path):
    c = chain
    # Distinct seq and pixel identities per camera, epoch capture vs monotonic arrival.
    c.publish("view1", 10, 1_700_000_000_000.0, 0)
    side = c.publish("view1", 11, 1_700_000_000_001.0, 1)
    wrist = c.publish("hand", 31, 1_700_000_000_003.0, 0)
    c.now[0] += 5_000_000
    obs = c.robot.observe()  # production RobotEnv.get_observation -> bridge
    for view, frame in (("side", side), ("wrist", wrist)):
        assert obs["images_bgr"][view] is frame.image
        assert not frame.image.flags.writeable
        assert obs["image_meta"][view] == {
            "seq": frame.seq,
            "t_capture_ns": frame.t_capture_ns,
            "t_arrival_ns": frame.t_arrival_ns,
            "age_ms": 5.0,
        }
        assert obs["frames"][view] == hashlib.sha256(frame.image.tobytes()).hexdigest()
    seen = []
    deployment = {"config": "fake", "checkpoint_dir": str(tmp_path / "checkpoint")}
    client = NS(
        _check_server=lambda *a: None,
        _check_prompt=lambda *a: None,
        _query_policy=lambda client, raw, pose, prompt: (
            seen.append(raw) or np.zeros((1, 7))
        ),
    )
    policy = B.Policy(
        {"forward": NS(get_server_metadata=lambda: deployment)},
        {"forward": deployment},
        {"forward": "fake prompt"},
        c.robot,
        client,
        NS(),
        c.clock,
    )
    assert policy.acquire("forward", policy_epoch=1)["role"] == "forward"
    ticket = policy.request(
        {
            "run_id": "frame-chain",
            "request_id": "q",
            "episode_id": "frame-chain.forward.0001",
            "policy_epoch": 1,
            "action_start_index": 0,
            "clock_domain": c.clock.domain,
        }
    )
    try:
        reply = policy.collect(ticket, timeout_ns=2_000_000_000)
        assert reply is not None and reply["kind"] == "chunk_response"
        assert len(seen) == 1 and seen[0] is obs["raw"]
        assert seen[0]["image"]["view1"] is side.image
        assert seen[0]["image"]["hand"] is wrist.image
        assert seen[0]["image_meta"]["view1"]["seq"] == 1
        assert seen[0]["image_meta"]["hand"]["seq"] == 0
    finally:
        assert ticket.done.wait(2), "fake query did not finish"
        assert policy.quiesce(policy_epoch=1)["ok"]

    videos = {}

    class Video:
        def __init__(self, path, *args):
            self.path = Path(path).name
            videos[self.path] = []

        def isOpened(self):
            return True

        def write(self, image):
            videos[self.path].append(image)

        def release(self):
            pass

    media = Media(
        NS(VideoWriter=Video, VideoWriter_fourcc=lambda *a: 1),
        c.module.Rotation,
        None,
        NS(new_buffer=lambda hz: NS(add=lambda *a: None)),
        10,
    )
    folder = tmp_path / "demo_0001"
    folder.mkdir()
    media.open(folder)
    try:
        media.frame(folder, 0, obs)
        media.commit(folder, "frame-chain.forward.0001")
    finally:
        media.finish(folder, 1)
    with (folder / "frames.csv").open() as stream:
        (row,) = csv.DictReader(stream)
    for view, frame in (("side", side), ("wrist", wrist)):
        assert int(row[view + "_seq"]) == frame.seq
        assert int(row[view + "_t_capture_ns"]) == frame.t_capture_ns
        assert float(row[view + "_age_ms"]) == 5.0
        assert videos[view + "_camera.mp4"][0] is frame.image

    # capture observes again: frame B must not be claimed as the old policy frame A.
    new_side = c.publish("view1", 51, 1_700_000_000_011.0, 2)
    new_wrist = c.publish("hand", 71, 1_700_000_000_013.0, 1)
    encoded = []

    def encode(image):
        encoded.append(image)
        return b"fake-jpeg:" + image.tobytes()

    vlm = VllmSubtaskVlm(
        "http://127.0.0.1:8100",
        "fake",
        observe=c.robot.observe,
        encode=encode,
        post=lambda *a, **kw: pytest.fail("capture must not post"),
    )
    frames = vlm.capture("check")
    for item, image, frame in zip(frames, encoded, (new_side, new_wrist), strict=True):
        assert image is frame.image
        assert item["seq"] == frame.seq
        assert item["t_capture_ns"] == frame.t_capture_ns
        assert (
            item["sha256"]
            == hashlib.sha256(b"fake-jpeg:" + frame.image.tobytes()).hexdigest()
        )
    assert encoded[0] is not side.image and encoded[1] is not wrist.image
    assert seen[0]["image"]["view1"] is side.image  # policy retained its snapshot


def test_actual_openpi_stale_exception_is_translated_by_bridge(chain):
    c = chain
    c.publish("view1", 12, 1_700_000_000_000.0, 0)
    c.publish("hand", 34, 1_700_000_000_001.0, 0)
    c.now[0] += 101_000_000
    with pytest.raises(c.module.StaleFrameError) as raw:
        c.env.get_observation()
    assert (raw.value.camera, raw.value.seq, raw.value.age_ms) == ("view1", 0, 101.0)
    with pytest.raises(CM.CameraStale) as translated:
        c.robot.observe()
    assert isinstance(translated.value.__cause__, c.module.StaleFrameError)
    assert str(translated.value) == str(raw.value)
    assert c.robot.raw is None  # a stale snapshot was never published to policy
