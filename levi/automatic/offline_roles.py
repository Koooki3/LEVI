"""Pinned fake role identities and revocable chunks; no model or device loader.

These references identify software fixtures only. A checkpoint reference is never
opened, and neither role is accepted by the workstation preparation chain.
"""

from __future__ import annotations

import copy
import math
from dataclasses import asdict, dataclass, replace
from typing import Protocol


class RoleObservation(Protocol):
    run_id: str
    policy_epoch: int
    seq: int
    captured_ms: int
    source: str


@dataclass(frozen=True)
class RoleBinding:
    run_id: str
    profile_id: str
    job_id: str
    role: str
    policy_id: str
    checkpoint_ref: str
    instruction: str


@dataclass(frozen=True)
class FakeChunk:
    binding: RoleBinding
    policy_epoch: int
    observation_seq: int
    captured_ms: int
    chunk_id: str
    adapter: str = "fake"
    physical_execution: bool = False


def fake_binding(run_id: str, role: str) -> RoleBinding:
    if role not in {"forward", "reset"}:
        raise ValueError("fake_role_unknown")
    return RoleBinding(
        run_id,
        "synthetic-forward-reset-profile-v1",
        f"fake-job:{run_id}",
        role,
        f"synthetic-{role}-policy-v1",
        f"fake://checkpoints/{role}-v1",
        "Run the synthetic forward task."
        if role == "forward"
        else "Place the synthetic object at the seeded reset target.",
    )


class FakeRoleSession:
    """A single fake job, with forward -> reset -> forward epochs only."""

    def __init__(self, run_id: str):
        self.run_id = run_id
        self.role = "forward"
        self.epoch = 1
        self.phase = 0
        self.stopped = False
        self.observation: RoleObservation | None = None
        self.pending: dict[str, FakeChunk] = {}
        self.receipts: dict[str, dict] = {}
        self._counter = 0

    @property
    def binding(self) -> RoleBinding:
        return fake_binding(self.run_id, self.role)

    @staticmethod
    def _check_now(now_ms: int) -> None:
        if type(now_ms) is not int or now_ms < 0:
            raise ValueError("fake_clock_invalid")

    def _check_observation(
        self, observation: RoleObservation, *, epoch: int, now_ms: int
    ) -> None:
        # Runtime imports share the harness validators without an import cycle.
        from .offline_harness import Observation, observation_problem

        self._check_now(now_ms)
        if not isinstance(observation, Observation):
            raise ValueError("fake_observation_type_invalid")  # noqa: TRY004 - uniform evidence refusal
        issue = observation_problem(
            observation,
            run_id=self.run_id,
            policy_epoch=epoch,
            now_ms=now_ms,
            after_seq=self.observation.seq if self.observation is not None else 0,
            after_ms=self.observation.captured_ms
            if self.observation is not None
            else -1,
        )
        if issue:
            raise ValueError(f"fake_{issue}")

    def observe(self, observation: RoleObservation, *, now_ms: int) -> None:
        if self.stopped:
            raise ValueError("fake_session_stopped")
        self._check_observation(observation, epoch=self.epoch, now_ms=now_ms)
        self.observation = observation

    def propose(self) -> FakeChunk:
        if self.stopped or self.observation is None:
            raise ValueError("fake_role_observation_required")
        self._counter += 1
        observation = self.observation
        chunk = FakeChunk(
            self.binding,
            self.epoch,
            observation.seq,
            observation.captured_ms,
            f"{self.run_id}:fake-chunk-{self._counter}",
        )
        self.pending[chunk.chunk_id] = chunk
        return chunk

    def dispatch(self, chunk: FakeChunk, *, now_ms: int) -> dict:
        from .offline_harness import MAX_OBSERVATION_AGE_MS

        self._check_now(now_ms)
        if self.stopped:
            raise ValueError("fake_session_stopped")
        if not isinstance(chunk, FakeChunk) or chunk.binding != self.binding:
            raise ValueError("fake_role_binding_mismatch")
        if chunk.adapter != "fake" or chunk.physical_execution is not False:
            raise ValueError("fake_chunk_execution_mode_mismatch")
        if type(chunk.policy_epoch) is not int or chunk.policy_epoch != self.epoch:
            raise ValueError("fake_chunk_epoch_mismatch")
        observation = self.observation
        if observation is None or (
            type(chunk.observation_seq) is not int
            or type(chunk.captured_ms) is not int
            or type(chunk.chunk_id) is not str
            or chunk.observation_seq != observation.seq
            or chunk.captured_ms != observation.captured_ms
            or not 0 <= now_ms - chunk.captured_ms <= MAX_OBSERVATION_AGE_MS
        ):
            raise ValueError("fake_chunk_observation_mismatch")
        if self.pending.get(chunk.chunk_id) != chunk:
            raise ValueError("fake_chunk_unknown_or_revoked")
        if chunk.chunk_id not in self.receipts:
            self.receipts[chunk.chunk_id] = {
                **asdict(chunk),
                "execution_mode": "offline",
                "physical_allowed": False,
                "status": "fake_dispatched",
            }
        return copy.deepcopy(self.receipts[chunk.chunk_id])

    def clear_chunks(self) -> int:
        count = len(self.pending)
        self.pending.clear()
        return count

    def _check_prerequisite(
        self, role: str, prerequisite: dict, *, now_ms: int
    ) -> None:
        from .offline_harness import (
            MAX_OBSERVATION_AGE_MS,
            Observation,
            Target,
            verify_final_reset,
            verify_holding,
        )

        latest = self.observation
        proof = prerequisite.get("evidence") if isinstance(prerequisite, dict) else None
        if not isinstance(latest, Observation) or not isinstance(proof, dict):
            raise ValueError("fake_role_prerequisite_unproven")  # noqa: TRY004 - uniform evidence refusal
        identity = {
            "run_id": self.run_id,
            "scene_id": latest.scene_id,
            "object_id": latest.object_id,
            "frame_id": latest.frame_id,
            "source": "synthetic_measurement",
            "policy_epoch": self.epoch,
        }
        if (
            prerequisite.get("status") != "pass"
            or type(proof.get("policy_epoch")) is not int
            or any(proof.get(key) != value for key, value in identity.items())
            or type(proof.get("gripper_measurement")) not in (int, float)
            or not math.isfinite(proof["gripper_measurement"])
            or proof["gripper_measurement"] != latest.gripper_measured
        ):
            raise ValueError("fake_role_prerequisite_binding_mismatch")
        time_keys = (
            ("before_captured_ms", "after_captured_ms")
            if role == "reset"
            else ("release_captured_ms", "captured_ms")
        )
        seq_keys = (
            ("before_seq", "after_seq")
            if role == "reset"
            else ("release_seq", "observation_seq")
        )
        if (
            any(type(proof.get(key)) is not int or proof[key] < 1 for key in seq_keys)
            or any(
                type(proof.get(key)) is not int
                or proof[key] < 0
                or not 0 <= now_ms - proof[key] <= MAX_OBSERVATION_AGE_MS
                for key in time_keys
            )
            or proof[seq_keys[0]] >= proof[seq_keys[1]]
            or proof[time_keys[0]] >= proof[time_keys[1]]
            or proof[seq_keys[1]] != latest.seq
            or proof[time_keys[1]] != latest.captured_ms
        ):
            raise ValueError("fake_role_prerequisite_observation_mismatch")
        if role == "reset":
            deltas = (proof.get("object_delta"), proof.get("gripper_delta"))
            if (
                any(
                    proof.get(key) is not True
                    for key in ("object_follow", "post_lift", "gripper_closed")
                )
                or latest.object_xyz is None
                or latest.gripper_xyz is None
                or any(
                    not isinstance(delta, (list, tuple))
                    or len(delta) != 3
                    or any(
                        type(value) not in (int, float) or not math.isfinite(value)
                        for value in delta
                    )
                    for delta in deltas
                )
            ):
                raise ValueError("fake_role_prerequisite_unproven")
            before = replace(
                latest,
                seq=proof["before_seq"],
                captured_ms=proof["before_captured_ms"],
                object_xyz=tuple(
                    value - delta for value, delta in zip(latest.object_xyz, deltas[0])
                ),
                gripper_xyz=tuple(
                    value - delta for value, delta in zip(latest.gripper_xyz, deltas[1])
                ),
            )
            checked = verify_holding(before, latest, now_ms=now_ms)
        else:
            if (
                proof.get("released") is not True
                or proof.get("object_at_target") is not True
                or latest.object_xyz is None
                or latest.gripper_xyz is None
                or proof.get("measured_object_xyz") != list(latest.object_xyz)
                or proof.get("measured_gripper_xyz") != list(latest.gripper_xyz)
                or not isinstance(proof.get("target_position_xyz"), list)
            ):
                raise ValueError("fake_role_prerequisite_unproven")
            target = Target(
                latest.object_id, "synthetic-tray", tuple(proof["target_position_xyz"])
            )
            checked = verify_final_reset(
                latest,
                target,
                run_id=self.run_id,
                policy_epoch=self.epoch,
                now_ms=now_ms,
                after_seq=proof["release_seq"],
                after_ms=proof["release_captured_ms"],
            )
        if checked["status"] != "pass":
            raise ValueError("fake_role_prerequisite_unproven")

    def switch(
        self,
        role: str,
        observation: RoleObservation,
        *,
        prerequisite: dict,
        now_ms: int,
    ) -> None:
        if self.stopped:
            raise ValueError("fake_session_stopped")
        if (self.phase, role) not in {(0, "reset"), (1, "forward")}:
            raise ValueError("fake_role_transition_invalid")
        if self.pending:
            raise ValueError("fake_old_policy_chunks_present")
        self._check_now(now_ms)
        self._check_prerequisite(role, prerequisite, now_ms=now_ms)
        self._check_observation(observation, epoch=self.epoch + 1, now_ms=now_ms)
        if role == "reset":
            from .offline_harness import POLICY_ID, HandoffRequest, validate_handoff

            latest = self.observation
            request = HandoffRequest(
                self.run_id,
                POLICY_ID,
                self.epoch,
                self.epoch + 1,
                latest.seq,
                latest.captured_ms,
            )
            handoff = validate_handoff(
                request,
                observation,
                holding=prerequisite,
                pending_chunks=(),
                now_ms=now_ms,
            )
            if handoff["eligible"] is not True:
                raise ValueError("fake_role_prerequisite_unproven")
        # Every validation above is pure. Commit the complete transition once.
        self.observation = observation
        self.epoch += 1
        self.role = role
        self.phase += 1

    def stop(self) -> dict:
        self.stopped = True
        self.clear_chunks()
        return self.public()

    def public(self) -> dict:
        return {
            "execution_mode": "offline",
            "adapter": "fake",
            "physical_execution": False,
            "physical_allowed": False,
            "binding": asdict(self.binding),
            "policy_epoch": self.epoch,
            "phase": self.phase,
            "stopped": self.stopped,
            "pending_chunks": len(self.pending),
            "dispatches": copy.deepcopy(list(self.receipts.values())),
        }
