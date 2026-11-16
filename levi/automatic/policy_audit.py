"""Pure cached-action audits; synthetic facts never describe recorded effects.

Recorded action rows are checked independently against the same saved observation.
Named synthetic sequences test the evidence contract, with no policy/model calls,
executors, new camera observations, closed loop or grasp improvement claim.
Promotes the archived 2026-11-15 replay audit into the maintained report command.
"""

from __future__ import annotations

from dataclasses import asdict, replace

from . import offline_harness as harness
from . import regrasp_gate as gate
from .recorded_evidence import observation_for_sample


def require(condition, message):
    if not condition:
        raise ValueError(message)


def decision_view(decision):
    return dict(decision)


def recorded_audit(record, sample, *, recorded_measurements=False, evidence=None):
    """Each row is independent: a saved future action has no new observation."""
    now = round(sample["recorded_wall_time_s"] * 1000)
    provenance = None
    if recorded_measurements or evidence is not None:
        observation, provenance = observation_for_sample(record, sample, evidence)
    else:
        observation = gate.GateObservation(
            run_id=f"recorded-{record['seed']}",
            sample_id=sample["sample_id"],
            policy_epoch=1,
            seq=sample["frame_index"],
            captured_ms=now,
            empty_verified=None,
            open_measured=sample["measured_gripper_open_fraction"] >= 0.9,
            closed_measured=None,
            approach_verified=None,
            at_grasp_pose=None,
            holding_verified=None,
            source="recorded_measurement",
        )
    decisions = []
    for index, action in enumerate(record["actions"]):
        _, result = gate.advance_regrasp(
            gate.GateState(
                observation.run_id,
                observation.sample_id,
                observation.policy_epoch,
                target_object_id=observation.target_object_id,
                calibration_version=observation.calibration_version,
            ),
            observation,
            action,
            now_ms=now,
        )
        if provenance is None:
            require(
                result["status"] == "unknown"
                and result["reason"] == "empty_not_verified",
                "recorded missing evidence must remain unknown",
            )
        require(
            result["model_proposal_allowed"] is False
            and result["physical_allowed"] is False,
            "recorded raw proposal must not be released",
        )
        decisions.append({"action_row": index, **decision_view(result)})
    audit = {
        "evidence_kind": "recorded_measurement",
        "observation": asdict(observation),
        "scope": "ten_independent_raw_rows_against_same_saved_observation_not_sequential_feedback",
        "clock": "logical_now_equals_saved_timestamp_not_current_sensor_freshness",
        "aperture_diagnostic_threshold": 0.9 if provenance is None else None,
        "closed_measurement_note": "not_inferred_from_not_open_or_command",
        "decisions": decisions,
    }
    if provenance is not None:
        audit["recorded_evidence"] = provenance
        audit["missing_facts"] = [
            name
            for name, value in decisions[0]["evidence"]["fact_resolution"][
                "values"
            ].items()
            if value is None
        ]
    return audit


SCENARIOS = (
    "complete_sequence",
    "premature_close_at_approach",
    "partial_closure",
    "missing_closure",
    "contradictory_closure",
    "stale_observation",
    "cross_identity",
    "reused_observation",
    "retry_limit",
    "handoff_old_proof",
    "handoff_old_chunks",
    "handoff_time_binding",
)


def synthetic_audit(record, scenario):
    if scenario not in SCENARIOS:
        raise ValueError("unknown synthetic audit scenario")
    actions = record["actions"]
    run_id = f"synthetic-{record['sample_id']}-{record['seed']}-{scenario}"
    state = gate.GateState(run_id, record["sample_id"], 1)
    trace = []
    index = 0

    def step(*, action_index=None, expected, now_offset=0, **changes):
        nonlocal state, index
        seq = index + 1
        row_index = index % 10 if action_index is None else action_index
        observation = gate.GateObservation(
            run_id=run_id,
            sample_id=record["sample_id"],
            policy_epoch=1,
            seq=seq,
            captured_ms=1000 + index * 20,
            empty_verified=True,
            open_measured=True,
            closed_measured=False,
            approach_verified=True,
            at_grasp_pose=False,
            holding_verified=None,
            source="synthetic_measurement",
        )
        observation = replace(observation, **changes)
        state, result = gate.advance_regrasp(
            state,
            observation,
            actions[row_index],
            now_ms=observation.captured_ms + now_offset,
        )
        require(
            result["model_proposal_allowed"] is False
            and result["physical_allowed"] is False,
            "synthetic evidence must never authorize a raw model action",
        )
        actual = (result["status"], result["reason"], result["required_skill"])
        require(actual == expected, f"{scenario}: expected {expected}, got {actual}")
        trace.append(
            {
                "action_row": row_index,
                "observation": asdict(observation),
                "decision": decision_view(result),
            }
        )
        index += 1
        return observation

    if scenario == "stale_observation":
        step(expected=("blocked", "observation_stale", None), now_offset=101)
    elif scenario == "cross_identity":
        step(
            expected=("blocked", "observation_identity_mismatch", None),
            run_id=run_id + "-other",
        )
    else:
        first = step(
            expected=(
                "request",
                "verified_empty_requires_open_confirmation",
                "open_gripper",
            ),
            open_measured=False,
            closed_measured=True,
        )
        if scenario == "reused_observation":
            step(
                expected=("blocked", "observation_not_new", None),
                seq=first.seq,
                captured_ms=first.captured_ms,
            )
        else:
            step(
                expected=(
                    "request",
                    "measured_open_allows_verified_approach",
                    "approach",
                )
            )
            if scenario == "premature_close_at_approach":
                close_row = next(
                    (i for i, action in enumerate(actions) if action[6] < 0.5), None
                )
                reason = (
                    "premature_close_not_at_grasp_pose"
                    if close_row is not None
                    else "not_at_grasp_pose"
                )
                step(expected=("waiting", reason, None), action_index=close_row)
                trace[-1]["raw_close_proposal_present"] = close_row is not None
            else:
                step(
                    expected=(
                        "request",
                        "measured_open_and_grasp_pose_verified",
                        "close_gripper",
                    ),
                    at_grasp_pose=True,
                )
                if scenario in {
                    "partial_closure",
                    "missing_closure",
                    "contradictory_closure",
                }:
                    closed = {
                        "partial_closure": False,
                        "missing_closure": None,
                        "contradictory_closure": True,
                    }[scenario]
                    expected = (
                        ("blocked", "fact_evidence_invalid", None)
                        if scenario == "contradictory_closure"
                        else (
                            "unknown" if closed is None else "waiting",
                            "waiting_measured_close",
                            None,
                        )
                    )
                    step(
                        expected=expected,
                        open_measured=scenario == "contradictory_closure",
                        closed_measured=closed,
                        at_grasp_pose=True,
                    )
                    if scenario == "contradictory_closure":
                        require(
                            "contradictory_gripper_evidence"
                            in trace[-1]["decision"]["evidence"]["fact_resolution"][
                                "errors"
                            ],
                            "contradictory closure must invalidate the evidence envelope",
                        )
                    trace[-1]["fixture_measurement"] = {
                        "normalized_measured_aperture": 0.5
                        if scenario == "partial_closure"
                        else (None if scenario == "missing_closure" else 1.0),
                        "fault": "contradictory_open_and_closed_flags"
                        if scenario == "contradictory_closure"
                        else None,
                        "source": "synthetic_fixture_not_raw_gripper_command",
                    }
                else:
                    before_gate = step(
                        expected=(
                            "request",
                            "closure_requires_lift_holding_verification",
                            "lift_and_verify",
                        ),
                        open_measured=False,
                        closed_measured=True,
                        at_grasp_pose=True,
                    )
                    if scenario == "retry_limit":
                        step(
                            expected=(
                                "request",
                                "verified_empty_retry_requires_open",
                                "open_gripper",
                            ),
                            open_measured=False,
                            closed_measured=True,
                            holding_verified=False,
                        )
                        step(
                            expected=(
                                "request",
                                "measured_open_allows_verified_approach",
                                "approach",
                            )
                        )
                        step(
                            expected=(
                                "request",
                                "measured_open_and_grasp_pose_verified",
                                "close_gripper",
                            ),
                            at_grasp_pose=True,
                        )
                        step(
                            expected=(
                                "request",
                                "closure_requires_lift_holding_verification",
                                "lift_and_verify",
                            ),
                            open_measured=False,
                            closed_measured=True,
                            at_grasp_pose=True,
                        )
                        step(
                            expected=("blocked", "regrasp_retry_limit", None),
                            open_measured=False,
                            closed_measured=True,
                            holding_verified=False,
                        )
                    else:
                        # This proof is fixture-only; it never describes the saved recording.
                        before = harness.Observation(
                            run_id,
                            harness.SCENE_ID,
                            1,
                            before_gate.seq,
                            before_gate.captured_ms,
                            (0.3, 0.0, 0.05),
                            (0.3, 0.0, 0.05),
                            0.2,
                        )
                        after = replace(
                            before,
                            seq=5,
                            captured_ms=1080,
                            object_xyz=(0.3, 0.0, 0.09),
                            gripper_xyz=(0.3, 0.0, 0.09),
                        )
                        proof = harness.verify_holding(before, after, now_ms=1080)
                        require(
                            proof["status"] == "pass",
                            "synthetic holding control failed",
                        )
                        step(
                            expected=(
                                "ready",
                                "holding_verified_requires_handoff_check",
                                "validate_handoff",
                            ),
                            empty_verified=False,
                            open_measured=False,
                            closed_measured=True,
                            at_grasp_pose=True,
                            holding_verified=proof["status"] == "pass",
                        )
                        request = harness.HandoffRequest(
                            run_id,
                            harness.POLICY_ID,
                            1,
                            2,
                            after.seq,
                            after.captured_ms,
                        )
                        fresh = replace(after, seq=6, policy_epoch=2, captured_ms=1100)
                        chunks = ()
                        expected_reason = "offline_handoff_verified"
                        if scenario == "handoff_old_proof":
                            fresh = replace(fresh, captured_ms=2000)
                            expected_reason = "holding_evidence_stale"
                        elif scenario == "handoff_old_chunks":
                            chunks = (actions,)
                            expected_reason = "old_policy_chunks_present"
                        elif scenario == "handoff_time_binding":
                            request = replace(request, after_ms=1079)
                            expected_reason = "holding_evidence_binding_mismatch"
                        verdict = harness.validate_handoff(
                            request,
                            fresh,
                            holding=proof,
                            pending_chunks=chunks,
                            now_ms=fresh.captured_ms,
                        )
                        require(
                            verdict["reason"] == expected_reason
                            and verdict["eligible"] is (scenario == "complete_sequence")
                            and verdict["physical_allowed"] is False,
                            "handoff scenario mismatch",
                        )
                        trace.append(
                            {
                                "handoff_request": asdict(request),
                                "observation": asdict(fresh),
                                "synthetic_holding_proof": proof,
                                "pending_chunks": len(chunks),
                                "verdict": verdict,
                            }
                        )
    if scenario == "complete_sequence":
        require(
            [event["decision"]["phase"] for event in trace if "decision" in event]
            == ["open", "approach", "close", "lift_verify", "handoff"],
            "complete phase sequence mismatch",
        )
    return {
        "scenario": scenario,
        "evidence_kind": "synthetic_measurement",
        "independently_verified": False,
        "feedback_from_saved_actions": False,
        "matched": True,
        "trace": trace,
        "raw_pose_executed": False,
    }
