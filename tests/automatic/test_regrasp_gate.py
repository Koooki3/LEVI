"""Re-grasp decisions never treat closure, an acknowledgement or width as holding."""

import json
from dataclasses import replace

import pytest

from levi.automatic.regrasp_gate import (
    FactEvidence,
    GateObservation,
    GateState,
    advance_regrasp,
    resolve_gate_evidence,
)

CLOSE = (0.3, 0.0, 0.05, 3.14, 0.0, 0.0, 0.0)
OPEN = (*CLOSE[:6], 1.0)


def initial():
    return GateState("run", "object", 1)


def measured(sample_seq, **changes):
    fields = {
        "run_id": "run",
        "sample_id": "object",
        "policy_epoch": 1,
        "seq": sample_seq,
        "captured_ms": 1000 + 10 * sample_seq,
        "source": "synthetic_measurement",
        "empty_verified": True,
        "open_measured": False,
        "approach_verified": True,
        "at_grasp_pose": False,
        "holding_verified": False,
    }
    fields.update(changes)
    # The default synthetic fixture uses fully open/closed endpoints only.
    fields.setdefault(
        "closed_measured",
        None if fields["open_measured"] is None else not fields["open_measured"],
    )
    return GateObservation(**fields)


def step(state, obs, action=CLOSE, **limits):
    return advance_regrasp(state, obs, action, now_ms=obs.captured_ms, **limits)


def at_close_request():
    state, _ = step(initial(), measured(1))
    state, _ = step(state, measured(2, open_measured=True))
    return step(state, measured(3, open_measured=True, at_grasp_pose=True))


def test_closed_empty_starts_with_open_not_raw_policy_close():
    state, decision = step(initial(), measured(1))
    assert state.phase == "open"
    assert decision["required_skill"] == "open_gripper"
    assert decision["model_proposal_allowed"] is False
    assert decision["physical_allowed"] is False
    assert decision["evidence"]["raw_proposes_close"] is True


def test_commanded_open_without_measured_open_does_not_approach():
    state, _ = step(initial(), measured(1))
    state, answer = step(state, measured(2), OPEN)
    assert state.phase == "open"
    assert answer["status"] == "waiting"
    assert answer["reason"] == "waiting_measured_open"
    assert answer["required_skill"] is None


def test_new_closure_field_preserves_original_positional_observation_arguments():
    observation = GateObservation(
        "run",
        "object",
        1,
        1,
        1000,
        True,
        False,
        True,
        False,
        False,
        "synthetic_measurement",
    )
    assert observation.source == "synthetic_measurement"
    assert observation.closed_measured is None


@pytest.mark.parametrize("closed_measured", [None, False])
@pytest.mark.parametrize("action", [CLOSE, OPEN])
def test_not_open_is_not_closed_and_raw_command_cannot_allow_lift(
    closed_measured, action
):
    state, _ = at_close_request()
    updated, answer = step(
        state,
        measured(
            4,
            at_grasp_pose=True,
            empty_verified=None,
            holding_verified=None,
            open_measured=False,
            closed_measured=closed_measured,
        ),
        action,
    )
    assert updated.phase == "close"
    assert answer["status"] == ("unknown" if closed_measured is None else "waiting")
    assert answer["reason"] == "waiting_measured_close"
    assert answer["required_skill"] is None
    assert answer["model_proposal_allowed"] is False
    assert answer["physical_allowed"] is False


def test_measured_closure_allows_lift_even_with_open_raw_proposal():
    state, _ = at_close_request()
    _, answer = step(
        state,
        measured(4, at_grasp_pose=True, closed_measured=True),
        OPEN,
    )
    assert answer["required_skill"] == "lift_and_verify"
    assert answer["model_proposal_allowed"] is False
    assert answer["physical_allowed"] is False


def test_verified_sequence_requests_independent_skills_then_handoff():
    state = initial()
    inputs = [
        measured(1),
        measured(2, open_measured=True),
        measured(3, open_measured=True, at_grasp_pose=True),
        measured(4, at_grasp_pose=True, empty_verified=None, holding_verified=None),
        measured(5, empty_verified=False, holding_verified=True),
    ]
    decisions = []
    for obs in inputs:
        state, decision = step(state, obs)
        decisions.append(decision)
    assert [x["required_skill"] for x in decisions] == [
        "open_gripper",
        "approach",
        "close_gripper",
        "lift_and_verify",
        "validate_handoff",
    ]
    assert state.phase == "handoff" and state.attempts == 1
    assert all(
        not x["model_proposal_allowed"] and not x["physical_allowed"] for x in decisions
    )
    assert json.loads(json.dumps(decisions, allow_nan=False)) == decisions


def test_close_before_grasp_pose_is_waiting_and_not_counted_as_attempt():
    state, _ = step(initial(), measured(1))
    state, _ = step(state, measured(2, open_measured=True))
    state, answer = step(state, measured(3, open_measured=True))
    assert answer["reason"] == "premature_close_not_at_grasp_pose"
    assert answer["required_skill"] is None
    assert state.attempts == 0


def test_gripper_closed_while_approaching_requires_reopen_only_when_verified_empty():
    state, _ = step(initial(), measured(1))
    state, _ = step(state, measured(2, open_measured=True))
    updated, answer = step(state, measured(3))
    assert updated.phase == "open" and answer["required_skill"] == "open_gripper"
    _, unknown = step(state, measured(3, empty_verified=None))
    assert unknown["status"] == "unknown" and unknown["required_skill"] is None


@pytest.mark.parametrize("open_measured", [False, True, None])
def test_recorded_gripper_measurement_without_independent_empty_evidence_blocks(
    open_measured,
):
    observation = GateObservation(
        "run", "object", 1, 1, 1000, open_measured=open_measured
    )
    _, decision = step(initial(), observation)
    assert decision["status"] == "unknown"
    assert decision["reason"] == "empty_not_verified"
    assert decision["required_skill"] is None


@pytest.mark.parametrize(
    "field,value",
    [
        ("run_id", "other"),
        ("sample_id", "other"),
        ("policy_epoch", 2),
        ("seq", 1),
        ("captured_ms", 1010),
    ],
)
def test_foreign_or_old_measurements_never_advance(field, value):
    state, _ = step(initial(), measured(1))
    obs = replace(measured(2, open_measured=True), **{field: value})
    updated, answer = step(state, obs)
    assert answer["status"] == "blocked" and answer["required_skill"] is None
    assert updated == state


@pytest.mark.parametrize("now_ms", [900, 1200])
def test_stale_or_future_measurement_blocks(now_ms):
    state = initial()
    updated, answer = advance_regrasp(state, measured(1), CLOSE, now_ms=now_ms)
    assert answer["reason"] == "observation_stale" and updated == state


def test_verified_holding_never_requests_open_even_for_an_open_model_action():
    _, answer = step(
        initial(), measured(1, empty_verified=False, holding_verified=True), OPEN
    )
    assert answer["required_skill"] == "validate_handoff"
    assert answer["model_proposal_allowed"] is False


def test_unknown_holding_after_lift_blocks_without_auto_retry():
    state, _ = at_close_request()
    state, _ = step(state, measured(4, at_grasp_pose=True))
    state, answer = step(state, measured(5, empty_verified=None, holding_verified=None))
    assert state.phase == "lift_verify"
    assert answer["status"] == "unknown" and answer["required_skill"] is None


def test_retry_requires_verified_empty_and_never_exceeds_two_close_requests():
    state, _ = at_close_request()
    state, _ = step(state, measured(4, at_grasp_pose=True))
    state, answer = step(state, measured(5))
    assert answer["required_skill"] == "open_gripper"
    state, _ = step(state, measured(6, open_measured=True))
    state, _ = step(state, measured(7, open_measured=True, at_grasp_pose=True))
    assert state.attempts == 2
    state, _ = step(state, measured(8, at_grasp_pose=True))
    _, answer = step(state, measured(9))
    assert answer["reason"] == "regrasp_retry_limit"
    assert answer["required_skill"] is None


def test_waiting_has_bounded_phase_timeout():
    state, _ = step(initial(), measured(1))
    _, answer = step(state, measured(300))
    assert answer["status"] == "blocked" and answer["reason"] == "regrasp_phase_timeout"


@pytest.mark.parametrize(
    "changes",
    [
        {"empty_verified": True, "holding_verified": True},
        {"open_measured": True, "empty_verified": False, "holding_verified": True},
        {"at_grasp_pose": True, "approach_verified": False},
        {"open_measured": True, "closed_measured": True},
    ],
)
def test_contradictory_evidence_never_issues_a_skill(changes):
    _, answer = step(initial(), measured(1, **changes))
    assert answer["status"] == "blocked" and answer["required_skill"] is None


@pytest.mark.parametrize("bad", [True, float("nan"), float("inf"), "0"])
def test_bad_action_values_fail_closed(bad):
    with pytest.raises(ValueError):
        step(initial(), measured(1), (*CLOSE[:6], bad))


@pytest.mark.parametrize(
    "field",
    [
        "empty_verified",
        "open_measured",
        "closed_measured",
        "approach_verified",
        "at_grasp_pose",
        "holding_verified",
    ],
)
def test_truthy_integer_is_not_verified_evidence(field):
    with pytest.raises(ValueError):
        measured(1, **{field: 1})


@pytest.mark.parametrize(
    "changes",
    [
        {"seq": True},
        {"policy_epoch": False},
        {"captured_ms": float("nan")},
        {"source": "model_guess"},
    ],
)
def test_invalid_observation_identity_clock_or_source(changes):
    with pytest.raises(ValueError):
        measured(1, **changes)


def recorded_contract_fixture(seq=1, **values):
    """Simulate an external evidence envelope; no actual verifier is exercised."""
    methods = {
        "empty_verified": "scene_empty_verifier",
        "open_measured": "gripper_measurement",
        "closed_measured": "gripper_measurement",
        "approach_verified": "calibrated_geometry_verifier",
        "at_grasp_pose": "calibrated_geometry_verifier",
        "holding_verified": "object_following_verifier",
    }
    captured_ms = 1000 + seq * 10
    frame = f"fixture-frame-{seq}"
    return GateObservation(
        "run",
        "object",
        1,
        seq,
        captured_ms,
        observation_id=frame,
        target_object_id="target-object",
        calibration_version="fixture-calibration-v1",
        facts=tuple(
            FactEvidence(
                fact=name,
                value=value,
                target_object_id="target-object",
                observation_id=frame,
                captured_ms=captured_ms,
                source="recorded_measurement",
                provenance=f"fixture://simulated-verifier/{frame}/{name}",
                calibration_version="fixture-calibration-v1",
                policy_epoch=1,
                method=methods[name],
            )
            for name, value in values.items()
        ),
    )


def recorded_context(**changes):
    return replace(
        initial(),
        target_object_id="target-object",
        calibration_version="fixture-calibration-v1",
        **changes,
    )


def test_a_verified_measurement_keeps_its_bare_booleans_for_the_gate():
    # holding.HoldingFact.gate_observation() is the production producer: bare
    # booleans, source verified_measurement, no per-fact envelope. Main's gate
    # used them; only recorded sources need provenance-bound facts.
    observation = replace(measured(1), source="verified_measurement")
    _, answer = step(initial(), observation)
    assert answer["required_skill"] == "open_gripper"
    resolution = answer["evidence"]["fact_resolution"]
    assert resolution["values"]["empty_verified"] is True
    assert resolution["evidence_kind"] == "verified_measurement_booleans"
    assert resolution["independently_verified"] is False
    assert answer["evidence"]["evidence_kind"] == "recorded_or_verified"


def test_a_bad_supplied_fact_still_invalidates_a_verified_measurement():
    observation = recorded_contract_fixture(empty_verified=True)
    bad = replace(observation.facts[0], provenance=None, source="verified_measurement")
    observation = replace(
        observation,
        source="verified_measurement",
        empty_verified=True,
        facts=(bad,),
    )
    _, answer = step(recorded_context(), observation)
    resolution = answer["evidence"]["fact_resolution"]
    assert resolution["errors"] and answer["required_skill"] is None
    assert resolution["values"]["empty_verified"] is None


@pytest.mark.parametrize("source", ["recorded_measurement"])
def test_source_label_and_bare_positive_claims_cannot_unlock_skills(source):
    observation = replace(measured(1), source=source)
    updated, answer = step(initial(), observation)
    assert updated.phase == "verify_empty"
    assert answer["reason"] == "empty_not_verified"
    assert answer["required_skill"] is None
    resolution = answer["evidence"]["fact_resolution"]
    assert resolution["values"]["empty_verified"] is None
    assert resolution["legacy_claims"]["empty_verified"] is True
    assert resolution["independently_verified"] is False


def test_legacy_synthetic_facts_are_reported_as_synthetic_not_independently_verified():
    _, answer = step(initial(), measured(1))
    resolution = answer["evidence"]["fact_resolution"]
    assert resolution["evidence_kind"] == "synthetic"
    assert resolution["independently_verified"] is False
    assert answer["required_skill"] == "open_gripper"


def test_provenance_bound_contract_can_request_full_offline_skill_sequence():
    state = recorded_context()
    claims = [
        {"empty_verified": True},
        {"empty_verified": True, "open_measured": True, "approach_verified": True},
        {
            "empty_verified": True,
            "open_measured": True,
            "approach_verified": True,
            "at_grasp_pose": True,
        },
        {"closed_measured": True, "approach_verified": True, "at_grasp_pose": True},
        {"holding_verified": True, "empty_verified": False},
    ]
    skills = []
    for seq, values in enumerate(claims, 1):
        state, answer = step(state, recorded_contract_fixture(seq, **values))
        skills.append(answer["required_skill"])
        assert answer["evidence"]["fact_resolution"]["errors"] == []
        assert answer["model_proposal_allowed"] is False
        assert answer["physical_allowed"] is False
        assert json.loads(json.dumps(answer, allow_nan=False)) == answer
    assert skills == [
        "open_gripper",
        "approach",
        "close_gripper",
        "lift_and_verify",
        "validate_handoff",
    ]


@pytest.mark.parametrize(
    "changes,error",
    [
        ({"target_object_id": "another-object"}, "target_object_mismatch"),
        ({"observation_id": "previous-frame"}, "observation_id_mismatch"),
        ({"captured_ms": 900}, "capture_time_mismatch_or_stale"),
        ({"captured_ms": None}, "capture_time_mismatch_or_stale"),
        ({"policy_epoch": 2}, "policy_epoch_mismatch"),
        ({"source": "synthetic_measurement"}, "source_mismatch"),
        ({"provenance": None}, "provenance_missing"),
        ({"method": "model_command"}, "verification_method_missing_or_wrong"),
    ],
)
def test_fresh_envelope_cannot_refresh_or_rebind_an_invalid_fact(changes, error):
    state = recorded_context()
    observation = recorded_contract_fixture(empty_verified=True)
    observation = replace(
        observation, facts=(replace(observation.facts[0], **changes),)
    )
    updated, answer = step(state, observation)
    assert updated == state
    assert answer["status"] == "blocked"
    assert answer["required_skill"] is None
    assert f"empty_verified:{error}" in answer["evidence"]["fact_resolution"]["errors"]


def test_valid_empty_fact_does_not_hide_stale_negative_holding_claim():
    state = recorded_context()
    observation = recorded_contract_fixture(empty_verified=True, holding_verified=False)
    observation = replace(
        observation,
        facts=(observation.facts[0], replace(observation.facts[1], captured_ms=100)),
    )
    _, answer = step(state, observation)
    assert answer["status"] == "blocked"
    assert answer["required_skill"] is None


@pytest.mark.parametrize("duplicate_value", [True, False, None])
def test_duplicate_facts_even_from_different_producers_never_choose_a_winner(
    duplicate_value,
):
    observation = recorded_contract_fixture(empty_verified=True)
    first = observation.facts[0]
    second = replace(
        first, value=duplicate_value, provenance="fixture://other-verifier"
    )
    observation = replace(observation, facts=(first, second))
    _, answer = step(recorded_context(), observation)
    assert answer["status"] == "blocked"
    assert answer["required_skill"] is None


@pytest.mark.parametrize(
    "claims",
    [
        {"empty_verified": True, "holding_verified": True},
        {"open_measured": True, "closed_measured": True},
        {"holding_verified": True, "open_measured": True},
        {"at_grasp_pose": True, "approach_verified": False},
    ],
)
def test_bound_but_logically_contradictory_facts_are_visible_in_report_and_blocked(
    claims,
):
    observation = recorded_contract_fixture(**claims)
    resolved = resolve_gate_evidence(
        observation, now_ms=observation.captured_ms, state=recorded_context()
    )
    assert any(error.startswith("contradictory_") for error in resolved["errors"])
    assert all(value is None for value in resolved["values"].values())
    _, answer = step(recorded_context(), observation)
    assert answer["required_skill"] is None


def test_bound_fact_cannot_silently_override_opposite_legacy_claim():
    observation = replace(
        recorded_contract_fixture(empty_verified=True), empty_verified=False
    )
    _, answer = step(recorded_context(), observation)
    assert answer["status"] == "blocked"
    assert (
        "empty_verified:contradictory_legacy_claim"
        in (answer["evidence"]["fact_resolution"]["errors"])
    )


@pytest.mark.parametrize("invalid_calibration", [None, "retired-calibration"])
@pytest.mark.parametrize("changed_context", ["state", "observation", "fact"])
def test_geometry_requires_fact_observation_and_current_state_calibration(
    invalid_calibration, changed_context
):
    state = recorded_context(phase="open")
    observation = recorded_contract_fixture(
        empty_verified=True, open_measured=True, approach_verified=True
    )
    if changed_context == "state":
        state = replace(state, calibration_version=invalid_calibration)
    elif changed_context == "observation":
        observation = replace(observation, calibration_version=invalid_calibration)
    else:
        observation = replace(
            observation,
            facts=tuple(
                replace(fact, calibration_version=invalid_calibration)
                if fact.fact == "approach_verified"
                else fact
                for fact in observation.facts
            ),
        )
    updated, answer = step(state, observation)
    assert updated == state
    assert answer["status"] == "blocked"
    assert answer["required_skill"] is None


@pytest.mark.parametrize("method", ["gripper_measurement", "model_command", None])
def test_holding_proof_cannot_be_an_aperture_or_command_measurement(method):
    observation = recorded_contract_fixture(holding_verified=True)
    observation = replace(
        observation, facts=(replace(observation.facts[0], method=method),)
    )
    _, answer = step(recorded_context(), observation)
    assert answer["status"] == "blocked"
    assert answer["required_skill"] is None


def test_fact_captured_before_gate_barrier_is_rejected_even_in_new_envelope():
    state = recorded_context(after_seq=1, after_ms=1010)
    observation = recorded_contract_fixture(2, empty_verified=True)
    observation = replace(
        observation, facts=(replace(observation.facts[0], captured_ms=1010),)
    )
    updated, answer = step(state, observation)
    assert updated == state
    assert answer["status"] == "blocked"
    assert answer["required_skill"] is None
