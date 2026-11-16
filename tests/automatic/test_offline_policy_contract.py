"""Production policy/Orchestrator contracts with explicit offline I/O only."""

import json
import socket
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from levi.automatic import fr3_policy_swap as swap
from levi.automatic.offline_policy_contract import SCENARIOS, run_contract_scenario


@pytest.fixture(autouse=True)
def no_external_io(monkeypatch):
    def denied(*args, **kwargs):
        pytest.fail("offline policy contract opened a real socket")

    for name in ("socket", "create_connection", "getaddrinfo"):
        monkeypatch.setattr(socket, name, denied)
    original = subprocess.Popen.__init__

    def no_device_tools(process, args, *rest, **kwargs):
        argv = [args] if isinstance(args, str) else list(args)
        if argv and Path(str(argv[0])).name in {
            "systemctl",
            "systemd-run",
            "nvidia-smi",
            "ros2",
        }:
            pytest.fail(f"offline runner executed a real device tool: {argv}")
        return original(process, args, *rest, **kwargs)

    monkeypatch.setattr(subprocess.Popen, "__init__", no_device_tools)


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_real_contract_scenario_matches_its_expected_outcome(tmp_path, scenario):
    report = run_contract_scenario(tmp_path / scenario, scenario=scenario)
    assert report["passed"], report["checks"]
    assert all(item["passed"] for item in report["checks"])
    assert report["results"]["expected"] == report["results"]["actual"]
    assert report["execution_mode"] == "offline"
    assert report["physical_execution"] is False
    assert report["physical_allowed"] is False
    assert report["holding_evidence_source"] == "synthetic_measurement"
    assert report["action_source"] == "synthetic_action_fixture"
    assert "Orchestrator" in report["production_contract_used"]
    assert report["unknown_limits"]
    assert all(len(value) == 64 for value in report["source_hashes"].values())
    saved = json.loads((tmp_path / scenario / "report.json").read_text())
    assert saved == report


def test_holding_away_from_home_uses_the_prepared_reset_service(tmp_path):
    report = run_contract_scenario(tmp_path / "normal")
    result = report["results"]
    assert [item["role"] for item in result["queries"]] == [
        "forward",
        "reset",
        "forward",
    ]
    reset = next(item for item in result["queries"] if item["role"] == "reset")
    prepared = next(
        item for item in result["trace"] if item["event"] == "prepare_at_home"
    )
    regrasp = next(
        item for item in result["trace"] if item["event"] == "regrasp_complete"
    )
    assert reset["pose"] != prepared["pose"]
    assert reset["pose"] == regrasp["pose"][:6]
    assert reset["policy_epoch"] == 2
    assert result["holding"]["status"] == "pass"
    assert any(item["event"] == "quiesce" for item in result["admission_events"])
    responses = result["responses"]
    assert responses and all(item["kind"] == "chunk_response" for item in responses)
    assert {item["policy_epoch"] for item in responses} == {1, 2, 3}
    assert all(item["action_contract"] == "fr3-robotiq@1" for item in responses)
    decisions = [
        item["decision"] for item in result["trace"] if item["event"] == "regrasp_gate"
    ]
    assert [item["required_skill"] for item in decisions] == [
        "open_gripper",
        "approach",
        "close_gripper",
        "lift_and_verify",
        "validate_handoff",
    ]
    assert all(item["model_proposal_allowed"] is False for item in decisions)


def test_the_runner_refuses_to_overwrite_existing_evidence(tmp_path):
    with pytest.raises(FileExistsError):
        run_contract_scenario(tmp_path)


def test_ensure_role_is_the_reviewed_home_preparation_primitive(tmp_path):
    # Reuse the existing switch test rig; these imports never enter runtime code.
    from test_fr3_policy_swap import DEPLOYMENTS, World

    world = World(tmp_path)
    world.switcher.startup("forward")
    world.bind()

    class Client:
        def __init__(self, role):
            self.role = role

        def get_server_metadata(self):
            return DEPLOYMENTS[self.role]

    world.switcher.handshake = Client
    module = SimpleNamespace(
        _check_server=lambda *args: None, _check_prompt=lambda *args: None
    )
    policy = swap.SwitchingPolicy(
        world.switcher,
        {},
        DEPLOYMENTS,
        {"forward": "forward", "reset": "reset"},
        SimpleNamespace(raw=None),
        module,
        SimpleNamespace(),
        None,
    )
    assert policy.ensure_role("reset") == {
        "kind": "ready",
        "role": "reset",
        "switched": True,
    }
    assert policy.role is None and world.fence.current is None
    starts = len(world.starts())
    warmups = len(world.warmups)
    world.pose[0] += 0.1
    assert policy.acquire("reset", policy_epoch=2)["role"] == "reset"
    assert len(world.starts()) == starts and len(world.warmups) == warmups
    policy.quiesce(policy_epoch=2)
    result = policy.ensure_role("forward")
    assert result["kind"] == "unavailable"
    assert result["fault"] is True
    assert "arm_not_home" in result["detail"]


@pytest.mark.parametrize(
    "revocation", ("stale", "context", "epoch", "role", "facade_quiesce", "stop")
)
def test_collection_rechecks_the_admission_after_waiting(
    tmp_path, monkeypatch, revocation
):
    from levi.automatic.offline_policy_contract import OfflinePolicyAdmission

    original = OfflinePolicyAdmission.collect

    def revoke_while_collecting(self, ticket, *, timeout_ns):
        if self.policy.role == "reset":
            if revocation == "stale":
                self.policy.clock.advance(101_000_000)
            elif revocation == "context":
                self.context["instructions"]["reset"] = "changed after inference"
            elif revocation == "epoch":
                self.policy.epoch += 1
            elif revocation == "role":
                self.policy.quiesce(policy_epoch=self.policy.epoch)
            elif revocation == "facade_quiesce":
                self.quiesce(policy_epoch=self.policy.epoch)
                assert self.fence.current is None and self.acquired is None
            else:
                self.stopped = lambda: True
        return original(self, ticket, timeout_ns=timeout_ns)

    monkeypatch.setattr(OfflinePolicyAdmission, "collect", revoke_while_collecting)
    report = run_contract_scenario(tmp_path / revocation)
    result = report["results"]
    assert report["passed"] is False  # The declared normal outcome was withheld.
    assert result["state"] == "FAULT_LOCKED"
    assert result["execution_error"]["type"] == "OfflineAdmissionRevoked"
    assert not any(
        ".reset." in call[1] and call[0] == "policy_steps"
        for call in result["motion_calls"]
    )
    assert any(item["policy_epoch"] == 2 for item in result["collected_responses"])
    assert not any(item.get("policy_epoch") == 2 for item in result["responses"])
    assert any(
        item["event"] == "collection_refused" for item in result["admission_events"]
    )


def test_fixture_plan_and_binding_are_saved_and_bound(tmp_path):
    import hashlib

    from levi.automatic.journal import plan_digest, read_plan

    folder = tmp_path / "complete-plan"
    report = run_contract_scenario(folder)
    job = json.loads((folder / "job-fixture.json").read_text())
    assert plan_digest(job["plan"]) == report["context"]["job_sha256"]
    assert job["plan"]["run"]["control_period_ns"] == 10_000_000
    assert job["plan"]["run"]["termination"]["min_steps"] == 1
    assert read_plan(folder / "orchestrator") == job
    binding = (folder / "binding-fixture.json").read_bytes()
    assert hashlib.sha256(binding).hexdigest() == report["context"]["binding_sha256"]
    assert report["results"]["journal_problems"] == []


@pytest.mark.parametrize(
    "revocation", ("stale", "context", "epoch", "role", "facade_quiesce", "stop")
)
def test_request_cannot_retry_a_revoked_acquired_role(
    tmp_path, monkeypatch, revocation
):
    from levi.automatic.offline_policy_contract import OfflinePolicyAdmission

    original = OfflinePolicyAdmission.request

    def revoke_before_request(self, request):
        if self.policy.role == "reset":
            if revocation == "stale":
                self.policy.clock.advance(101_000_000)
            elif revocation == "context":
                self.context["instructions"]["reset"] = "changed before request"
            elif revocation == "epoch":
                self.policy.epoch += 1
            elif revocation == "role":
                self.policy.quiesce(policy_epoch=self.policy.epoch)
            elif revocation == "facade_quiesce":
                self.quiesce(policy_epoch=self.policy.epoch)
                assert self.fence.current is None and self.acquired is None
            else:
                self.stopped = lambda: True
        return original(self, request)

    monkeypatch.setattr(OfflinePolicyAdmission, "request", revoke_before_request)
    report = run_contract_scenario(tmp_path / revocation)
    result = report["results"]
    assert report["passed"] is False
    assert result["state"] == "FAULT_LOCKED"
    assert result["execution_error"]["type"] == "OfflineAdmissionRevoked"
    assert not any(item["role"] == "reset" for item in result["queries"])
    assert not any(
        ".reset." in call[1] and call[0] == "policy_steps"
        for call in result["motion_calls"]
    )
    assert any(
        item["event"] == "request_refused" for item in result["admission_events"]
    )


def test_acquire_rechecks_holding_after_metadata_waits(tmp_path, monkeypatch):
    original = swap.SwitchingPolicy.acquire

    def delayed_acquire(self, role, **kwargs):
        result = original(self, role, **kwargs)
        if role == "reset":
            self.clock.advance(101_000_000)
        return result

    monkeypatch.setattr(swap.SwitchingPolicy, "acquire", delayed_acquire)
    report = run_contract_scenario(tmp_path / "acquire-delay")
    result = report["results"]
    assert report["passed"] is False
    assert result["state"] == "FAULT_LOCKED"
    assert not any(item["role"] == "reset" for item in result["queries"])
    assert not any(
        ".reset." in call[1] and call[0] == "policy_steps"
        for call in result["motion_calls"]
    )
    assert any(
        item["event"] == "acquisition_refused" for item in result["admission_events"]
    )


def test_preparation_receipt_cannot_survive_another_service_transaction(
    tmp_path, monkeypatch
):
    from levi.automatic.offline_policy_contract import OfflinePolicyAdmission

    original = OfflinePolicyAdmission.admit_reset

    def changed_service(self, **kwargs):
        self.policy.switcher.transactions += 1
        return original(self, **kwargs)

    monkeypatch.setattr(OfflinePolicyAdmission, "admit_reset", changed_service)
    report = run_contract_scenario(tmp_path / "changed-service")
    assert report["passed"] is False
    assert report["results"]["state"] == "WAIT_HUMAN"
    assert not any(item["role"] == "reset" for item in report["results"]["queries"])


def test_synthetic_proc_alive_only_checks_owned_pids(tmp_path):
    from levi.automatic.offline_contract_io import Proc

    proc = Proc(tmp_path / "proc")
    owned = proc.spawn(["offline-fixture"], "0::/offline-owned")
    foreign = proc.root / str(owned + 1000)
    foreign.mkdir()
    (foreign / "cmdline").write_bytes(b"foreign-fixture\0")
    (foreign / "cgroup").write_text("0::/offline-foreign\n")
    assert proc.alive() == [owned]
    # A stale ownership entry with missing process evidence is also not alive.
    (proc.root / str(owned) / "cmdline").unlink()
    assert proc.alive() == []
