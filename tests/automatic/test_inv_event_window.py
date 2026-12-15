# INV-25: Event Ledger byte-budget, pinned-start conservation, and failure atomicity proof.
import itertools
from types import SimpleNamespace as NS

import cv2
import numpy as np
import pytest

from levi.automatic import event_window as W
from levi.events.stream import StreamConfig


def _make_rig(tmp_path, max_history):
    clock = NS(domain="host-mono:inv25", stamp=1_000_000_000)
    clock.now = lambda: clock.stamp
    ctx = NS(
        stream="epoch-1",
        episode_id="inv25.forward.0000",
        role="forward",
        last_step=0,
        rollout=NS(path=tmp_path),
    )
    pixels = np.zeros((16, 16, 3), dtype=np.uint8)

    def observe():
        pixels.fill(((ctx.last_step + 1) * 17) % 250)
        return {
            "observed_ns": clock.stamp,
            "images_bgr": {"side": pixels, "wrist": pixels},
            "pose": [0.0] * 7,
            "robot_state": {"gripper_position": 1.0},
            "state_fresh": True,
        }

    observer = W.EventObserver(
        NS(observe=observe), clock, step_of=lambda: ctx.last_step
    )
    observer.begin(ctx.stream)
    ledger = W.Ledger(
        observer, lambda: ctx, StreamConfig(max_history=max_history), "inv25", cv2
    )
    return NS(
        clock=clock,
        ctx=ctx,
        pixels=pixels,
        observer=observer,
        ledger=ledger,
        folder=tmp_path,
    )


def _snapshot(ledger):
    return (ledger.identity, ledger.first, tuple(ledger.rows), ledger.retained_bytes)


def _run_op(rig, op, step_idx):
    rig.ctx.last_step = step_idx
    rig.clock.stamp += 100_000_000
    obs = rig.observer.observe()
    if op == "ok":
        rig.ledger.stage(rig.folder, obs)
        return True
    before = _snapshot(rig.ledger)
    saved_role = rig.ctx.role
    saved_domain = rig.clock.domain
    saved_budget = rig.ledger.max_frame_bytes
    if op == "bad_role":
        rig.ctx.role = "reset"
    elif op == "bad_clock":
        rig.clock.domain = "host-mono:new-boot"
    elif op == "tampered_image":
        rig.pixels.fill(251)
    else:
        rig.ledger.max_frame_bytes = 16
    with pytest.raises(ValueError):
        rig.ledger.stage(rig.folder, obs)
    rig.ctx.role = saved_role
    rig.clock.domain = saved_domain
    rig.ledger.max_frame_bytes = saved_budget
    assert _snapshot(rig.ledger) == before
    return False


def test_inv25_ledger_budget_pinned_start_and_atomicity_across_all_sequences(tmp_path):
    ops = ("ok", "bad_role", "bad_clock", "tampered_image", "oversize")
    tested = 0
    for seq_idx, seq in enumerate(itertools.product(ops, repeat=3)):
        rig = _make_rig(tmp_path / f"s{seq_idx}", max_history=2)
        rig.ctx.last_step = 0
        rig.clock.stamp += 100_000_000
        first_obs = rig.observer.observe()
        rig.ledger.stage(rig.folder, first_obs)
        unit_bytes = rig.ledger.retained_bytes
        pinned = rig.ledger.first
        rig.ledger.max_frame_bytes = unit_bytes * 2
        for step_idx, op in enumerate(seq, 1):
            _run_op(rig, op, step_idx)
            assert rig.ledger.first is pinned
            assert rig.ledger.retained_bytes <= rig.ledger._frame_byte_budget()
        tested += 1
    assert tested == 125
