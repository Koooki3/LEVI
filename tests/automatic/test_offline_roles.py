"""Fake identity switching, stale chunk rejection and network isolation."""

import copy
import json
import os
import socket
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from levi.automatic import offline_report
from levi.automatic.offline_harness import (
    FakeSkillExecutor,
    Skill,
    SkillProposal,
    Target,
    run_scenario,
    verify_final_reset,
    verify_holding,
)
from levi.automatic.offline_report import isolated_role_matrix, run_role_matrix
from levi.automatic.offline_roles import FakeRoleSession


@pytest.fixture(autouse=True)
def forbid_network(monkeypatch):
    def denied(*_args, **_kwargs):
        pytest.fail("fake role contracts must never create or connect a socket")

    monkeypatch.setattr(socket, "socket", denied)
    monkeypatch.setattr(socket, "create_connection", denied)
    monkeypatch.setattr(socket, "getaddrinfo", denied)


def active_session():
    session = FakeRoleSession("fake-identity-test")
    executor = FakeSkillExecutor(session.run_id)
    session.observe(executor.observe(), now_ms=executor.time_ms)
    chunk = session.propose()
    return session, executor, chunk


def switch_inputs(role="reset"):
    session, executor, _ = active_session()
    target = Target("synthetic-object", "synthetic-tray", (0.4, 0.0, 0.05))
    executor.execute(SkillProposal(Skill.REGRASP, target))
    before = executor.observe()
    executor.execute(SkillProposal(Skill.LIFT, target))
    after = executor.observe()
    proof = verify_holding(before, after, now_ms=executor.time_ms)
    session.observe(after, now_ms=executor.time_ms)
    session.clear_chunks()
    executor.clear_policy_chunks()
    executor.epoch = 2
    observation = executor.observe()
    if role == "forward":
        session.switch(
            "reset", observation, prerequisite=proof, now_ms=executor.time_ms
        )
        executor.execute_policy(
            {"eligible": True, "physical_allowed": False, "policy_epoch": 2}, target
        )
        executor.execute(SkillProposal(Skill.RELEASE, target))
        released = executor.observe()
        final = executor.observe()
        proof = verify_final_reset(
            final,
            target,
            run_id=executor.run_id,
            policy_epoch=2,
            now_ms=executor.time_ms,
            after_seq=released.seq,
            after_ms=released.captured_ms,
        )
        session.observe(final, now_ms=executor.time_ms)
        executor.epoch = 3
        observation = executor.observe()
    return session, executor, observation, proof


@pytest.mark.parametrize(
    "field",
    [
        "run_id",
        "profile_id",
        "job_id",
        "role",
        "policy_id",
        "checkpoint_ref",
        "instruction",
    ],
)
def test_dispatch_rejects_foreign_identity_before_recording_a_call(field):
    session, executor, chunk = active_session()
    forged = replace(chunk, binding=replace(chunk.binding, **{field: "foreign"}))
    with pytest.raises(ValueError, match="fake_role_binding_mismatch"):
        session.dispatch(forged, now_ms=executor.time_ms)
    assert session.public()["dispatches"] == []


@pytest.mark.parametrize(
    "change",
    [
        {"policy_epoch": 2},
        {"policy_epoch": True},
        {"chunk_id": "foreign"},
        {"observation_seq": 999},
        {"captured_ms": 0},
        {"adapter": "real"},
        {"physical_execution": True},
    ],
)
def test_dispatch_rejects_wrong_epoch_chunk_observation_or_execution_mode(change):
    session, executor, chunk = active_session()
    with pytest.raises(ValueError):
        session.dispatch(replace(chunk, **change), now_ms=executor.time_ms)
    assert session.public()["dispatches"] == []


def test_retry_is_idempotent_but_revoked_chunks_never_return_old_receipts():
    session, executor, chunk = active_session()
    receipt = session.dispatch(chunk, now_ms=executor.time_ms)
    assert session.dispatch(chunk, now_ms=executor.time_ms) == receipt
    assert len(session.public()["dispatches"]) == 1
    receipt["binding"]["policy_id"] = "external-mutation"
    assert (
        session.dispatch(chunk, now_ms=executor.time_ms)["binding"]["policy_id"]
        == chunk.binding.policy_id
    )
    assert session.clear_chunks() == 1
    assert session.clear_chunks() == 0
    with pytest.raises(ValueError, match="revoked"):
        session.dispatch(chunk, now_ms=executor.time_ms)


def test_stopped_session_cannot_dispatch_or_switch_and_stop_is_idempotent():
    session, executor, chunk = active_session()
    assert session.stop() == session.stop()
    assert session.public()["pending_chunks"] == 0
    with pytest.raises(ValueError, match="stopped"):
        session.dispatch(chunk, now_ms=executor.time_ms)
    with pytest.raises(ValueError, match="stopped"):
        session.switch(
            "reset", executor.observe(), prerequisite={}, now_ms=executor.time_ms
        )


def test_new_observation_invalidates_the_previous_observation_chunk():
    session, executor, chunk = active_session()
    session.observe(executor.observe(), now_ms=executor.time_ms)
    with pytest.raises(ValueError, match="observation_mismatch"):
        session.dispatch(chunk, now_ms=executor.time_ms)


@pytest.mark.parametrize(
    "mutation",
    [
        "pending",
        "missing_proof",
        "wrong_run",
        "old_epoch",
        "old_observation",
        "foreign_observation",
        "stale_observation",
        "handoff_relation",
    ],
)
def test_role_switch_requires_cleared_chunks_proof_and_new_epoch_observation(mutation):
    session, executor, observation, proof = switch_inputs()
    if mutation == "pending":
        session.propose()
    if mutation == "missing_proof":
        proof = {}
    elif mutation == "wrong_run":
        proof["evidence"]["run_id"] = "foreign"
    elif mutation == "old_epoch":
        observation = replace(observation, policy_epoch=1)
    elif mutation == "old_observation":
        observation = replace(observation, seq=1)
    elif mutation == "foreign_observation":
        observation = replace(observation, run_id="foreign")
    elif mutation == "stale_observation":
        observation = replace(observation, captured_ms=0)
    elif mutation == "handoff_relation":
        observation = replace(observation, object_xyz=(0.7, 0.0, 0.05))
    previous = copy.deepcopy(session.__dict__)
    with pytest.raises(ValueError):
        session.switch(
            "reset", observation, prerequisite=proof, now_ms=executor.time_ms
        )
    assert session.__dict__ == previous


@pytest.mark.parametrize("scenario", ["normal_random", "empty_grasp_retry"])
def test_harness_dispatches_both_roles_and_returns_to_forward_after_release(scenario):
    result = run_scenario(scenario, 42, "fake-role-flow", role_contract=True)
    assert result["status"] == "succeeded"
    roles = result["roles"]
    assert roles["binding"]["role"] == "forward"
    assert roles["phase"] == 2 and roles["policy_epoch"] == 3
    receipts = roles["dispatches"]
    assert [row["binding"]["role"] for row in receipts] == [
        "forward",
        "reset",
        "forward",
    ]
    assert [row["policy_epoch"] for row in receipts] == [1, 2, 3]
    assert len({row["binding"]["job_id"] for row in receipts}) == 1
    assert (
        receipts[0]["observation_seq"]
        < receipts[1]["observation_seq"]
        < receipts[2]["observation_seq"]
    )
    assert (
        receipts[0]["captured_ms"]
        < receipts[1]["captured_ms"]
        < receipts[2]["captured_ms"]
    )
    assert result["final_observation"]["status"] == "pass"
    for row in receipts:
        assert row["adapter"] == "fake" and row["physical_execution"] is False
        assert row["physical_allowed"] is False
        assert row["binding"]["checkpoint_ref"].startswith("fake://")


@pytest.mark.parametrize(
    "stop_stage",
    ["forward_policy", "handoff", "policy", "final_verify", "return_forward"],
)
def test_stop_at_role_boundaries_revokes_all_chunks(stop_stage):
    stopped = False

    def event(snapshot):
        nonlocal stopped
        stopped = stopped or snapshot["stage"] == stop_stage

    result = run_scenario(
        "normal_random",
        42,
        "fake-stop-flow",
        role_contract=True,
        on_event=event,
        should_stop=lambda: stopped,
    )
    assert result["status"] == "stopped"
    assert result["roles"]["stopped"] is True
    assert result["roles"]["pending_chunks"] == 0
    assert result["handoff"]["eligible"] is False


def test_report_exercises_the_role_flow_and_all_identity_refusals():
    report = run_role_matrix(42)
    assert report["passed"] is True
    assert len(report["results"]) == 7
    assert len(report["refusals"]) == 12
    assert all(row["refused"] for row in report["refusals"])
    assert report["adapter"] == "fake" and report["physical_execution"] is False


@pytest.mark.parametrize("role", ["reset", "forward"])
@pytest.mark.parametrize(
    "mutation",
    [
        "bare_pass",
        "missing_time",
        "bool_time",
        "stale_time",
        "future_time",
        "old_seq",
        "bool_seq",
        "wrong_object",
        "wrong_frame",
        "wrong_measurement",
        "false_fact",
        "contradictory_geometry",
        "old_first_capture",
        "bool_epoch",
    ],
)
def test_switch_rejects_unbound_or_contradictory_proof_without_mutating_session(
    role, mutation
):
    session, executor, observation, proof = switch_inputs(role)
    evidence = proof["evidence"]
    time_key = "after_captured_ms" if role == "reset" else "captured_ms"
    seq_key = "after_seq" if role == "reset" else "observation_seq"
    if mutation == "bare_pass":
        proof = {"status": "pass", "evidence": {}}
    elif mutation == "missing_time":
        evidence.pop(time_key)
    elif mutation == "bool_time":
        evidence[time_key] = True
    elif mutation == "stale_time":
        evidence[time_key] = executor.time_ms - 101
    elif mutation == "future_time":
        evidence[time_key] = executor.time_ms + 1
    elif mutation == "old_seq":
        evidence[seq_key] -= 1
    elif mutation == "bool_seq":
        evidence[seq_key] = True
    elif mutation == "wrong_object":
        evidence["object_id"] = "foreign"
    elif mutation == "wrong_frame":
        evidence["frame_id"] = "foreign"
    elif mutation == "wrong_measurement":
        evidence["gripper_measurement"] = float("nan")
    elif mutation == "false_fact":
        evidence["object_follow" if role == "reset" else "released"] = False
    elif mutation == "contradictory_geometry":
        evidence["object_delta" if role == "reset" else "target_position_xyz"] = [
            0.0,
            0.0,
            0.0,
        ]
    elif mutation == "old_first_capture":
        evidence["before_captured_ms" if role == "reset" else "release_captured_ms"] = 0
    elif mutation == "bool_epoch":
        evidence["policy_epoch"] = True
    previous = copy.deepcopy(session.__dict__)
    with pytest.raises(ValueError):
        session.switch(role, observation, prerequisite=proof, now_ms=executor.time_ms)
    assert session.__dict__ == previous


@pytest.mark.parametrize("role", ["reset", "forward"])
def test_a_new_observation_does_not_refresh_a_previous_proof(role):
    session, executor, observation, proof = switch_inputs(role)
    # Advance the latest saved observation inside its old epoch, retaining the
    # otherwise valid proof for the previous observation.
    latest = session.observation
    session.observe(
        replace(latest, seq=observation.seq, captured_ms=observation.captured_ms),
        now_ms=executor.time_ms,
    )
    executor.epoch = session.epoch + 1
    next_observation = executor.observe()
    previous = copy.deepcopy(session.__dict__)
    with pytest.raises(ValueError, match="prerequisite_observation_mismatch"):
        session.switch(
            role, next_observation, prerequisite=proof, now_ms=executor.time_ms
        )
    assert session.__dict__ == previous


@pytest.mark.parametrize(
    "now_ms", [True, False, float("nan"), float("inf"), -1, "1000", 1000.0]
)
@pytest.mark.parametrize("operation", ["observe", "dispatch", "switch"])
def test_invalid_clock_is_rejected_without_any_state_change(operation, now_ms):
    session, executor, chunk = active_session()
    if operation == "switch":
        session, executor, observation, proof = switch_inputs()
    previous = copy.deepcopy(session.__dict__)
    with pytest.raises(ValueError, match="clock_invalid"):
        if operation == "observe":
            session.observe(executor.observe(), now_ms=now_ms)
        elif operation == "dispatch":
            session.dispatch(chunk, now_ms=now_ms)
        else:
            session.switch("reset", observation, prerequisite=proof, now_ms=now_ms)
    assert session.__dict__ == previous


@pytest.mark.parametrize(
    "phase,preparation",
    [
        ("initial", "observe"),
        ("initial", "propose"),
        ("reset", "propose"),
        ("return", "observe"),
        ("return", "switch"),
        ("return", "propose"),
    ],
)
def test_stop_during_role_preparation_prevents_dispatch(
    monkeypatch, phase, preparation
):
    stopped = False
    calls = []
    method = preparation
    original = getattr(FakeRoleSession, method)
    dispatch = FakeRoleSession.dispatch

    def prepare(session, *args, **kwargs):
        nonlocal stopped
        result = original(session, *args, **kwargs)
        expected_role = "reset" if phase == "reset" else "forward"
        if (
            session.role == expected_role
            and session.phase == {"initial": 0, "reset": 1, "return": 2}[phase]
        ):
            stopped = True
        return result

    # Return-to-forward captures its next observation before switch(); inject
    # at the executor for that preparation window.
    if phase == "return" and preparation == "observe":
        observe = FakeSkillExecutor.observe

        def capture(executor, **kwargs):
            nonlocal stopped
            result = observe(executor, **kwargs)
            if executor.epoch == 3:
                stopped = True
            return result

        monkeypatch.setattr(FakeSkillExecutor, "observe", capture)
    else:
        monkeypatch.setattr(FakeRoleSession, method, prepare)

    def track(session, chunk, **kwargs):
        calls.append((session.role, stopped))
        return dispatch(session, chunk, **kwargs)

    monkeypatch.setattr(FakeRoleSession, "dispatch", track)
    result = run_scenario(
        "normal_random",
        42,
        "stop-prepared-forward",
        role_contract=True,
        should_stop=lambda: stopped,
    )
    assert result["status"] == "stopped"
    assert all(not was_stopped for _, was_stopped in calls)
    assert [role for role, _ in calls] == {
        "initial": [],
        "reset": ["forward"],
        "return": ["forward", "reset"],
    }[phase]
    assert result["roles"]["pending_chunks"] == 0


@pytest.mark.parametrize("returncode", [0, 1])
def test_failed_role_check_retains_its_report(monkeypatch, returncode):
    report = run_role_matrix(42)
    report["passed"] = False
    report["results"][0]["matched"] = False
    monkeypatch.setattr(
        offline_report.subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(
            returncode=returncode,
            stdout=json.dumps(report),
            stderr="expected check failure",
        ),
    )
    actual = isolated_role_matrix(42)
    assert actual["passed"] is False
    assert actual["results"] == report["results"]
    assert actual["worker"]["returncode"] == returncode


def test_role_child_runs_this_checkout_with_cuda_hidden(monkeypatch, tmp_path):
    seen = {}

    def capture(argv, **kwargs):
        seen["argv"], seen["kwargs"] = argv, kwargs
        return SimpleNamespace(returncode=2, stdout="", stderr="")

    monkeypatch.setattr(offline_report.subprocess, "run", capture)
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "0")
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    isolated_role_matrix(42)
    root = Path(offline_report.__file__).resolve().parents[2]
    kwargs = seen["kwargs"]
    assert (root / "levi" / "automatic" / "offline_report.py").is_file()
    assert kwargs["cwd"] == root
    assert kwargs["env"]["CUDA_VISIBLE_DEVICES"] == ""
    assert "PYTHONPATH" not in kwargs["env"]
    assert seen["argv"][0] == sys.executable
    assert "-I" in seen["argv"] and str(root) in seen["argv"]


def test_role_child_resolves_levi_from_its_own_checkout(tmp_path):
    # A foreign ``levi`` package in the caller's cwd must not be imported.
    foreign = tmp_path / "levi"
    foreign.mkdir()
    (foreign / "__init__.py").write_text("raise RuntimeError('foreign levi')\n")
    root = Path(offline_report.__file__).resolve().parents[2]
    here = Path.cwd()
    try:
        os.chdir(tmp_path)
        report = isolated_role_matrix(42)
    finally:
        os.chdir(here)
    assert report["passed"] is True, report.get("failure")
    assert report["worker"]["returncode"] == 0
    assert (root / "levi").is_dir()


@pytest.mark.parametrize(
    "returncode,stdout,reason",
    [
        (2, "worker output", "role_worker_exit_error"),
        (1, "not json", "role_worker_invalid_json"),
        (0, '{"schema":"wrong","passed":true}', "role_worker_invalid_report"),
        (0, '{"passed":NaN}', "role_worker_invalid_json"),
        (0, '{"passed":1e999}', "role_worker_invalid_json"),
    ],
)
def test_worker_failures_preserve_output_and_fail_closed(
    monkeypatch, returncode, stdout, reason
):
    monkeypatch.setattr(
        offline_report.subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(
            returncode=returncode, stdout=stdout, stderr="saved stderr"
        ),
    )
    report = isolated_role_matrix(42)
    assert report["passed"] is False and report["failure"] == reason
    assert report["worker"] == {
        "returncode": returncode,
        "stdout": stdout,
        "stderr": "saved stderr",
    }


def test_worker_timeout_retains_partial_output(monkeypatch):
    def timeout(*_args, **_kwargs):
        raise subprocess.TimeoutExpired(
            "fake-worker", 20, output=b"partial", stderr=b"timeout detail"
        )

    monkeypatch.setattr(offline_report.subprocess, "run", timeout)
    report = isolated_role_matrix(42)
    assert report["passed"] is False and report["failure"] == "role_worker_timeout"
    assert report["worker"] == {"stdout": "partial", "stderr": "timeout detail"}


def test_role_failure_is_written_into_final_matrix_report(monkeypatch, tmp_path):
    class FakeManager:
        def __init__(self, _path):
            pass

        def start(self, request_id, scenario, seed):
            return run_scenario(scenario, seed, request_id)

    monkeypatch.setattr(offline_report, "HarnessManager", FakeManager)
    failure = {
        "passed": False,
        "failure": "retained worker failure",
        "physical_execution": False,
    }
    monkeypatch.setattr(offline_report, "isolated_role_matrix", lambda _seed: failure)
    report = offline_report.run_matrix(tmp_path, 42)
    assert report["passed"] is False and report["fake_roles"] == failure
    assert (
        json.loads((tmp_path / "reset-harness-report.json").read_text())["fake_roles"]
        == failure
    )
