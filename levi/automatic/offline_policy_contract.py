"""Offline admission over the actual FR3 policy and orchestrator contracts.

No production I/O defaults are available here. Service I/O is the filesystem
fixture from ``offline_contract_io``; observations/actions remain synthetic.
The prelude in the runner is offline-only, not a deployed orchestrator hook.
"""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

from . import fr3_bridge as bridge
from . import fr3_policy_swap as swap
from . import state_machine as sm
from .offline_contract_io import HOME, Proc, Smi, Time, Units

SCHEMA = "levi.reset_policy.offline_contract.v1"
SCENARIOS = (
    "normal",
    "holding_unknown",
    "stale_holding",
    "stop_after_prepare",
    "wrong_epoch",
    "service_lost",
)


def _digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


class OfflineAdmissionRevoked(RuntimeError):
    """A revoked in-flight handoff is fatal, never a retryable query failure.

    The actual Orchestrator's existing _guarded/_contain path revokes its fence,
    holds and records FAULT_LOCKED. The offline runner catches this exception
    only after that containment has run, so it can retain a diagnostic report.
    """


class OfflinePolicyAdmission:
    """Thin one-handoff gate; role/epoch execution stays in production objects.

    ``expected_epoch`` is supplied from Orchestrator.policy_epoch + 1, never
    allocated here. Each reset request needs a still-fresh handoff proof.
    This adapter can only wrap the explicitly synthetic service I/O fixtures.
    """

    def __init__(self, policy, *, run_id, context, fence, now_ms, stopped):
        if not isinstance(policy, swap.SwitchingPolicy):
            raise TypeError("a real SwitchingPolicy is required")
        switcher = policy.switcher
        if not isinstance(switcher.systemd, Units) or not isinstance(
            switcher.gpu.runner, Smi
        ):
            raise TypeError(
                "offline fixture I/O required; production fallback forbidden"
            )
        if switcher.robot is None or switcher.robot.fence is not fence:
            raise ValueError("offline policy must use the supplied bound fence")
        if switcher.run_id != run_id or not isinstance(context, dict):
            raise ValueError("offline run/context mismatch")
        required = {
            "profile_id",
            "job_id",
            "job_sha256",
            "binding_sha256",
            "deployments",
            "instructions",
        }
        if (
            set(context) != required
            or set(context["deployments"]) != {"forward", "reset"}
            or set(context["instructions"]) != {"forward", "reset"}
        ):
            raise ValueError("complete pinned offline job/binding context required")
        for key in ("profile_id", "job_id", "job_sha256", "binding_sha256"):
            if not isinstance(context[key], str) or not context[key]:
                raise ValueError("invalid offline context identity")
        for key in ("job_sha256", "binding_sha256"):
            if len(context[key]) != 64 or any(
                c not in "0123456789abcdef" for c in context[key]
            ):
                raise ValueError("invalid offline context digest")
        self.policy, self.run_id, self.fence = policy, run_id, fence
        self.context = copy.deepcopy(context)
        self.context_sha256 = _digest(context)
        self.now_ms, self.stopped = now_ms, stopped
        self.prepared = None
        self.admission = None
        self.revoked_reason = None
        # A receipt of the delegated acquisition, not a second epoch allocator.
        self.acquired = None
        self.events = []
        self.requests = []
        self.responses = []
        self.collected_responses = []

    @staticmethod
    def _refuse(code, *, fault=False):
        return {"kind": "unavailable", "code": code, "fault": fault}

    def _context_ok(self):
        return (
            self.policy.deployments == self.context["deployments"]
            and self.policy.prompts == self.context["instructions"]
            and _digest(self.context) == self.context_sha256
        )

    def _owns_acquisition(self):
        return self.acquired is not None and self.acquired == (
            self.policy.role,
            self.policy.epoch,
        )

    def _ready(self):
        return (
            not self.revoked_reason
            and not self.stopped()
            and self._context_ok()
            and (
                self.prepared is None
                or (
                    self.prepared["service_transaction"]
                    == self.policy.switcher.transactions
                    and self.prepared["context_sha256"] == self.context_sha256
                )
            )
            and self.policy.switcher.active == "reset"
            and self.policy.switcher.warm
            and not self.policy.switcher.latched
        )

    def prepare_reset(self):
        self.prepared = self.admission = None
        if (
            self.revoked_reason
            or self.stopped()
            or not self._context_ok()
            or self.fence.current is not None
            or self.policy.role is not None
            or self.acquired is not None
        ):
            return self._refuse("offline_prepare_not_quiescent")
        result = self.policy.ensure_role("reset")
        if (
            result.get("kind") != "ready"
            or result.get("role") != "reset"
            or not self._ready()
        ):
            return (
                result
                if result.get("kind") == "unavailable"
                else self._refuse("offline_prepare_unproven", fault=True)
            )
        self.prepared = {
            "run_id": self.run_id,
            "context_sha256": self.context_sha256,
            "role": "reset",
            "prepared_ms": self.now_ms(),
            "service_transaction": self.policy.switcher.transactions,
        }
        self.events.append({"event": "reset_prepared", **self.prepared})
        return {"kind": "ready", **copy.deepcopy(self.prepared)}

    def admit_reset(self, *, holding, before, after, observation, expected_epoch):
        from .offline_harness import observation_problem, verify_holding

        self.admission = None
        if (
            not self.prepared
            or not self._ready()
            or self.fence.current is not None
            or self.policy.role is not None
        ):
            return self._refuse("offline_reset_not_prepared")
        if type(expected_epoch) is not int or expected_epoch < 2:
            return self._refuse("offline_epoch_invalid")
        now = self.now_ms()
        verified = verify_holding(before, after, now_ms=now)
        if (
            before.run_id != self.run_id
            or before.policy_epoch != expected_epoch - 1
            or verified["status"] != "pass"
            or verified != holding
        ):
            return self._refuse("offline_holding_unproven")
        problem = observation_problem(
            observation,
            run_id=self.run_id,
            policy_epoch=expected_epoch,
            now_ms=now,
            after_seq=after.seq,
            after_ms=after.captured_ms,
        )
        if problem:
            return self._refuse("offline_" + problem)
        if (
            observation.object_id != after.object_id
            or observation.object_xyz != after.object_xyz
            or observation.gripper_xyz != after.gripper_xyz
            or observation.gripper_measured != after.gripper_measured
        ):
            return self._refuse("offline_handoff_changed")
        self.admission = {
            "epoch": expected_epoch,
            "before": before,
            "after": after,
            "observation": observation,
            "holding": copy.deepcopy(verified),
            "context_sha256": self.context_sha256,
        }
        self.events.append(
            {
                "event": "holding_admitted",
                "policy_epoch": expected_epoch,
                "observation_seq": observation.seq,
                "captured_ms": observation.captured_ms,
                "source": observation.source,
                "physical_allowed": False,
            }
        )
        return {
            "kind": "ready",
            "role": "reset",
            "policy_epoch": expected_epoch,
            "physical_allowed": False,
        }

    def _admitted(self, epoch):
        from .offline_harness import observation_problem, verify_holding

        grant = self.admission
        if (
            not grant
            or type(epoch) is not int
            or grant["epoch"] != epoch
            or not self._ready()
        ):
            return False
        now = self.now_ms()
        return (
            grant["context_sha256"] == self.context_sha256
            and verify_holding(grant["before"], grant["after"], now_ms=now)
            == grant["holding"]
            and grant["holding"]["status"] == "pass"
            and observation_problem(
                grant["observation"], run_id=self.run_id, policy_epoch=epoch, now_ms=now
            )
            is None
        )

    def _revoke(self, reason, *, event, request=None):
        """Invalidate the handoff once and enter the real fault-containment path."""
        self.admission = None
        self.revoked_reason = self.revoked_reason or reason
        self.fence.revoke()
        self.events.append(
            {
                "event": event,
                "reason": reason,
                "request_id": request.get("request_id") if request else None,
            }
        )
        raise OfflineAdmissionRevoked(self.revoked_reason)

    def acquire(self, role, *, policy_epoch, prompt=None):
        if self.revoked_reason:
            return self._refuse(self.revoked_reason, fault=True)
        if self.acquired is not None and not self._owns_acquisition():
            self._revoke("offline_acquired_role_revoked", event="acquisition_refused")
        if self.stopped() or not self._context_ok():
            return self._refuse("offline_stopped_or_context_changed")
        if role == "reset" and (
            not self._admitted(policy_epoch) or self.fence.current is not None
        ):
            return self._refuse("offline_holding_admission_required")
        result = self.policy.acquire(role, policy_epoch=policy_epoch, prompt=prompt)
        self.events.append(
            {
                "event": "acquire",
                "role": role,
                "policy_epoch": policy_epoch,
                "result": copy.deepcopy(result),
            }
        )
        # Service/metadata waits cannot refresh the proof or grant a token
        # after admission changed. The caller has not issued a token yet.
        if result.get("kind") != "unavailable" and (
            self.stopped()
            or not self._context_ok()
            or self.policy.role != role
            or self.policy.epoch != policy_epoch
            or (role == "reset" and not self._admitted(policy_epoch))
        ):
            self._revoke(
                "offline_admission_changed_during_acquire",
                event="acquisition_refused",
            )
        if result.get("kind") != "unavailable":
            self.acquired = (role, policy_epoch)
        return result

    def request(self, request):
        reason = None
        if self.revoked_reason:
            reason = self.revoked_reason
        elif (
            self.stopped()
            or not self._context_ok()
            or request.get("run_id") != self.run_id
        ):
            reason = "offline_request_identity_or_stop"
        elif not self._owns_acquisition():
            reason = "offline_acquired_role_revoked"
        elif request.get("policy_epoch") != self.acquired[1]:
            reason = "offline_request_epoch_revoked"
        elif self.policy.role == "reset" and not self._admitted(
            request.get("policy_epoch")
        ):
            reason = "offline_holding_admission_required"
        if reason is not None:
            # This facade is used by active Orchestrator episodes. Missing or
            # externally quiesced ownership must never become a retryable query.
            self._revoke(reason, event="request_refused", request=request)
        self.requests.append(copy.deepcopy(request))
        return self.policy.request(request)

    def collect(self, ticket, *, timeout_ns):
        result = self.policy.collect(ticket, timeout_ns=timeout_ns)
        if isinstance(result, dict):
            # Retain raw arrivals even when admission was revoked while waiting.
            self.collected_responses.append(copy.deepcopy(result))
        request = getattr(ticket, "request", {})
        reason = None
        if self.stopped():
            reason = "offline_stopped_after_query"
        elif not self._context_ok():
            reason = "offline_context_changed_after_query"
        elif (
            not self._owns_acquisition()
            or request.get("policy_epoch") != self.acquired[1]
        ):
            reason = "offline_epoch_revoked_after_query"
        elif self.policy.role == "reset" and not self._admitted(
            request.get("policy_epoch")
        ):
            reason = "offline_holding_expired_after_query"
        if reason is not None:
            self._revoke(reason, event="collection_refused", request=request)
        if isinstance(result, dict):
            self.responses.append(copy.deepcopy(result))
        return result

    def quiesce(self, *, policy_epoch):
        # Invalidate the receipt and cached-action authority before delegating.
        # A later stale request faults; a new episode must acquire a fresh role.
        self.admission = self.prepared = self.acquired = None
        self.fence.revoke()
        result = self.policy.quiesce(policy_epoch=policy_epoch)
        self.events.append(
            {
                "event": "quiesce",
                "policy_epoch": policy_epoch,
                "result": copy.deepcopy(result),
            }
        )
        return result


def source_hashes():
    root = Path(__file__).resolve().parents[2]
    names = (
        "levi/automatic/offline_policy_contract.py",
        "levi/automatic/offline_contract_io.py",
        "levi/automatic/fr3_policy_swap.py",
        "levi/automatic/fr3_bridge.py",
        "levi/automatic/orchestrator.py",
        "levi/automatic/offline_harness.py",
        "levi/automatic/regrasp_gate.py",
        "levi/automatic/journal.py",
        "levi/automatic/cli.py",
        "levi/domain/aeri.py",
        "integrations/fr3_automatic/fake.py",
    )
    return {
        name: hashlib.sha256((root / name).read_bytes()).hexdigest() for name in names
    }


def run_contract_scenario(workspace, *, scenario="normal"):
    """Run real policy/orchestrator code on explicit synthetic I/O, in a NEW folder.

    The wrapper of ``_start`` below models the unimplemented production prelude.
    It must never be installed on a production Orchestrator.
    """
    from . import cli
    from .adapters import events as ev
    from .offline_harness import (
        FakeSkillExecutor,
        Observation,
        Skill,
        SkillProposal,
        Target,
        verify_holding,
    )
    from .orchestrator import Orchestrator, RunConfig
    from .termination import TerminationConfig

    if scenario not in SCENARIOS:
        raise ValueError("unknown offline contract scenario")
    workspace = Path(workspace).absolute()
    workspace.mkdir(parents=True, exist_ok=False)
    run_id = "offline-contract-" + scenario.replace("_", "-")
    fake = cli.load_fakes()
    clock = fake.FakeClock()
    fence = sm.MotionFence()
    stopped = {"value": False}
    trace, queries, warmups, violations = [], [], [], []
    io_clock = Time()
    proc = Proc(workspace / "proc")
    gpu_io = Smi()

    def check_service_io(argv):
        listeners = list(proc.sockets.values())
        if len(listeners) > 1:
            violations.append("multiple_policy_listeners")
        mutation = argv[0] == "systemd-run" or (len(argv) > 2 and argv[2] == "stop")
        if mutation and fence.current is not None:
            violations.append("service_mutation_with_motion_token")
        if argv[0] == "systemd-run" and robot.pose[:6] != list(HOME):
            violations.append("service_mutation_away_from_home")

    # The closure is first called below, after Robot has been constructed.
    units = Units(proc, gpu_io, hook=check_service_io)
    io_clock.tick = units.tick
    deployments = {
        role: {
            "config": "offline_contract_" + role,
            "checkpoint_dir": "/offline-contract-fixtures/" + role,
        }
        for role in ("forward", "reset")
    }
    prompts = {
        "forward": "Run the offline synthetic forward task.",
        "reset": "Place the offline synthetic object at the seeded target.",
    }
    endpoints = {
        role: {"host": "127.0.0.1", "port": port}
        for role, port in (("forward", 18000), ("reset", 18001))
    }
    import sys

    block = {
        "schema": swap.SCHEMA,
        "services": {
            role: {
                "unit": "levi-aeri-policy-offline-" + role,
                "argv": [
                    sys.executable,
                    "offline-fixture-only.py",
                    "--port",
                    str(endpoints[role]["port"]),
                    "--policy.config",
                    deployments[role]["config"],
                    "--policy.dir",
                    deployments[role]["checkpoint_dir"],
                ],
                "working_directory": str(workspace),
                "mem_fraction": 0.22,
            }
            for role in deployments
        },
        "vision_mem_fraction": 0.72,
        "max_total_fraction": 0.96,
        "gpu_margin_mib": 512,
        "stop_timeout_s": 20,
        "start_timeout_s": 60,
        "handshake_timeout_s": 10,
        "warmup_timeout_s": 10,
        "start_retries": 0,
        "still_window_ms": 50,
        "still_tolerance_mm": 1.0,
        "still_tolerance_rad": 0.01,
    }
    cfg = swap.parse(
        block,
        policies=endpoints,
        deployments=deployments,
        safety={"home_pose": HOME, "home_tolerance_mm": 5},
    )

    class Rows(list):
        def tolist(self):
            return list(self)

    class Robot(fake.FakeRobot):
        def __init__(self):
            super().__init__(clock, fence.check)
            self.raw = None
            self.pose = list(HOME)

        def observe(self):
            result = super().observe()
            self.raw = {"robot_state": {"cartesian_position": list(self.pose[:6])}}
            return result

        def _home_motion(self, token, faults):
            result = super()._home_motion(token, faults)
            if result.executed == "yes":
                self.pose = list(HOME)
            return result

    robot = Robot()

    class Client:
        def __init__(self, role):
            self.role = role

        def get_server_metadata(self):
            return copy.deepcopy(deployments[self.role])

    def handshake(role):
        client = Client(role)
        bridge.check_identity(deployments[role], client.get_server_metadata())
        return client

    log = swap.SwapLog.create(workspace / "switch.jsonl", run_id=run_id, units={})
    switcher = swap.PolicySwitcher(
        cfg,
        log=log,
        handshake=handshake,
        run_id=run_id,
        systemd=units,
        proc_root=proc.root,
        cgroup_root=proc.cgroup_root,
        gpu=swap.Gpu(gpu_io),
        clock=io_clock.clock,
        sleep=io_clock.sleep,
        poll_s=0.01,
        emit=lambda text: trace.append({"event": "service_log", "text": text}),
    )
    clients = {"forward": switcher.startup("forward")}

    def warmup(role, client):
        warmups.append(
            {
                "role": role,
                "pose": list(robot.pose),
                "token_present": fence.current is not None,
            }
        )
        return Rows([[0.4, 0.0, 0.2, 3.1, 0.0, 0.0, 0.2]] * 8)

    switcher.bind_robot(
        swap.RobotSide(
            pose=lambda: list(robot.pose[:6]),
            home_pose=list(HOME),
            home_tolerance_mm=5,
            fence=fence,
            hold=robot.hold,
            motion_count=lambda: robot.step_calls,
            warmup=warmup,
            cancelled=lambda: stopped["value"],
        )
    )
    switcher.ensure("forward")

    def check_server(metadata, args):
        if metadata not in deployments.values():
            raise ValueError("unknown offline deployment")

    def check_prompt(text, args, metadata):
        role = next(role for role in deployments if deployments[role] == metadata)
        if text != prompts[role]:
            raise ValueError("wrong offline role instruction")

    def query(client, raw, pose, prompt):
        check_prompt(prompt, None, client.get_server_metadata())
        queries.append(
            {
                "role": client.role,
                "prompt": prompt,
                "pose": list(pose),
                "policy_epoch": policy.epoch,
                "source": "synthetic_action_fixture",
                "service_starts": len(
                    [call for call in units.calls if call[0] == "systemd-run"]
                ),
                "warmup_count": len(warmups),
            }
        )
        return Rows([[0.35, 0.0, 0.15, 3.1, 0.0, 0.0, 0.2]] * 8)

    module = SimpleNamespace(
        _check_server=check_server, _check_prompt=check_prompt, _query_policy=query
    )
    policy = swap.SwitchingPolicy(
        switcher, clients, deployments, prompts, robot, module, SimpleNamespace(), clock
    )
    from dataclasses import replace

    from .journal import plan_digest, read_plan

    run_cfg = RunConfig(
        run_id=run_id,
        plan_sha256="0" * 64,
        episodes=2,
        forward_max_steps=4,
        reset_max_steps=4,
        control_period_ns=10_000_000,
        termination=TerminationConfig(min_steps=1, settle_steps=0, cooldown_steps=1),
        initial_state=ev.FAKE_INITIAL_STATE,
    )
    plan = {
        "schema_version": cli.JOB_SCHEMA,
        "fixture": "offline-production-contract-not-hosted-profile",
        "run": cli._plain(run_cfg),
        "mode": "shadow",
        "contract": ev.FAKE_INITIAL_STATE.describe(),
        "deployments": deployments,
        "texts": prompts,
    }
    # Freeze JSON's tuple/list representation before retaining/comparing the plan.
    plan = json.loads(json.dumps(plan, sort_keys=True, default=str))
    # The same normalized plan digest and Journal persistence used by cli.load_job.
    job_sha256 = plan_digest(plan)
    run_cfg = replace(run_cfg, plan_sha256=job_sha256)
    binding_fixture = {
        "schema": "levi.reset_policy.offline_binding_fixture.v1",
        "policies": endpoints,
        "policy_swap": block,
        "safety": {"home_pose": HOME, "home_tolerance_mm": 5},
        "hardware_adapter": None,
    }
    binding_bytes = (json.dumps(binding_fixture, indent=2) + "\n").encode()
    binding_sha256 = hashlib.sha256(binding_bytes).hexdigest()
    job_bytes = (
        json.dumps({"plan_sha256": job_sha256, "plan": plan}, indent=2) + "\n"
    ).encode()
    (workspace / "job-fixture.json").write_bytes(job_bytes)
    (workspace / "binding-fixture.json").write_bytes(binding_bytes)
    context = {
        "profile_id": "offline-fixture-not-hosted-profile",
        "job_id": run_id,
        "job_sha256": job_sha256,
        "binding_sha256": binding_sha256,
        "deployments": deployments,
        "instructions": prompts,
    }
    admission = OfflinePolicyAdmission(
        policy,
        run_id=run_id,
        context=context,
        fence=fence,
        now_ms=lambda: clock.now() // 1_000_000,
        stopped=lambda: stopped["value"],
    )
    recorder = fake.FakeRecorder()
    scene = ev.FakeSceneAssessor(
        [{"decision": "ready"}, {"decision": "reset_required"}, {"decision": "ready"}],
        clock,
        run_id,
    )
    events = ev.FakeEventStream(
        {
            "forward": [{"step": 1, "event_type": "object_settled"}],
            "reset": [{"step": 1, "event_type": "object_settled"}],
        },
        clock,
        run_id,
    )
    verifier = ev.FakeGoalVerifier(
        [], clock, run_id, default={"decision": "confirmed", "delay_ns": 0}
    )
    orch = Orchestrator.create(
        workspace / "orchestrator",
        run_cfg,
        plan=plan,
        robot=robot,
        policy=admission,
        recorder=recorder,
        scene=scene,
        events=events,
        verifier=verifier,
        clock=clock,
        fence=fence,
    )
    original_start = orch._start
    prelude = {
        "holding": None,
        "non_home": False,
        "prepared_without_acquire": False,
        "switch_calls_before_acquire": None,
        "warmups_before_acquire": None,
    }

    def start_with_offline_prelude(role, reason, **kwargs):
        if role == "reset":
            trace.append({"event": "prepare_at_home", "pose": list(robot.pose[:6])})
            prepared = admission.prepare_reset()
            prelude["prepared_without_acquire"] = (
                policy.role is None and fence.current is None
            )
            if scenario == "stop_after_prepare":
                stopped["value"] = True
                trace.append(
                    {"event": "stop_after_prepare", "independent_skills_started": False}
                )
            if prepared.get("kind") == "ready" and not stopped["value"]:
                executor = FakeSkillExecutor(run_id)
                executor.epoch = orch.policy_epoch
                executor.gripper_xyz = tuple(robot.pose[:3])
                executor.time_ms = clock.now() // 1_000_000
                target = Target("synthetic-object", "synthetic-tray", (0.35, 0.0, 0.05))
                # Existing evidence gate requests each independent synthetic skill.
                # It never admits a raw policy coordinate or a model action.
                from .regrasp_gate import GateObservation, GateState, advance_regrasp

                gate = GateState(run_id, run_id + ":regrasp", executor.epoch)

                def decision(observation, *, held=None):
                    nonlocal gate
                    measured = observation.gripper_measured
                    gate, result = advance_regrasp(
                        gate,
                        GateObservation(
                            run_id,
                            gate.sample_id,
                            executor.epoch,
                            observation.seq,
                            observation.captured_ms,
                            empty_verified=(not executor.held)
                            if gate.phase in {"verify_empty", "open", "approach"}
                            else None,
                            open_measured=None if measured is None else measured >= 0.9,
                            closed_measured=None
                            if measured is None
                            else measured <= 0.3,
                            approach_verified=True,  # explicit synthetic geometry only
                            at_grasp_pose=observation.object_xyz
                            == observation.gripper_xyz,
                            holding_verified=held,
                            source="synthetic_measurement",
                        ),
                        [*executor.gripper_xyz, 0.0, 0.0, 0.0, 0.0],
                        now_ms=executor.time_ms,
                    )
                    trace.append({"event": "regrasp_gate", "decision": result})
                    return result

                for required, skill in (
                    ("open_gripper", Skill.OPEN),
                    ("approach", Skill.APPROACH),
                    ("close_gripper", Skill.REGRASP),
                ):
                    result = decision(executor.observe())
                    if result["required_skill"] != required:
                        raise ValueError(
                            "synthetic regrasp gate refused: " + result["reason"]
                        )
                    executor.execute(SkillProposal(skill, target))
                before = executor.observe()
                if decision(before)["required_skill"] != "lift_and_verify":
                    raise ValueError("synthetic lift gate refused")
                executor.execute(SkillProposal(Skill.LIFT, target))
                after = executor.observe(missing=scenario == "holding_unknown")
                clock.advance(max(0, executor.time_ms * 1_000_000 - clock.now()))
                holding = verify_holding(before, after, now_ms=executor.time_ms)
                decision(after, held=True if holding["status"] == "pass" else None)
                cleared = executor.clear_policy_chunks()
                trace.append(
                    {
                        "event": "old_chunks_cleared",
                        "count": cleared,
                        "remaining": len(executor.pending_chunks),
                    }
                )
                observation = executor.observe()
                observation = Observation(
                    **{**vars(observation), "policy_epoch": orch.policy_epoch + 1}
                )
                clock.advance(max(0, executor.time_ms * 1_000_000 - clock.now()))
                robot.pose = [*executor.gripper_xyz, *HOME[3:6]]
                robot.observe()
                prelude["holding"] = holding
                prelude["non_home"] = robot.pose[:6] != list(HOME)
                trace.append(
                    {
                        "event": "regrasp_complete",
                        "pose": list(robot.pose),
                        "holding": copy.deepcopy(holding),
                    }
                )
                if scenario == "stale_holding":
                    clock.advance(101_000_000)
                expected_epoch = orch.policy_epoch + (
                    2 if scenario == "wrong_epoch" else 1
                )
                result = admission.admit_reset(
                    holding=holding,
                    before=before,
                    after=after,
                    observation=observation,
                    expected_epoch=expected_epoch,
                )
                trace.append({"event": "admission", "result": result})
                prelude["switch_calls_before_acquire"] = len(
                    [call for call in units.calls if call[0] == "systemd-run"]
                )
                prelude["warmups_before_acquire"] = len(warmups)
                if scenario == "service_lost":
                    pid = units.units.pop(cfg.services["reset"].unit)
                    proc.kill(pid)
                    gpu_io.exited(pid)
            else:
                trace.append({"event": "prepare_refused", "result": prepared})
        return original_start(role, reason, **kwargs)

    orch._start = start_with_offline_prelude
    execution_error = None
    try:
        try:
            state = orch.run()
        except OfflineAdmissionRevoked as exc:
            # _guarded already held/revoked and locked the real orchestrator.
            state = orch.state
            execution_error = {"type": type(exc).__name__, "reason": str(exc)}
        journal = [event.model_dump(mode="json") for event in orch.journal.events]
        journal_problems = sm.check_journal(orch.journal.events)
    finally:
        orch.close()
        recorder.close()
        fence.revoke()
        switcher.shutdown()
    reset_queries = [item for item in queries if item["role"] == "reset"]
    reset_results = [
        event.get("episode_result")
        for event in journal
        if event.get("episode_role") == "reset" and event.get("episode_result")
    ]
    expected_success = scenario == "normal"
    expected_state = (
        "COMPLETED"
        if expected_success
        else ("FAULT_LOCKED" if scenario == "service_lost" else "WAIT_HUMAN")
    )
    no_switch_after_regrasp = all(
        item["service_starts"] == prelude["switch_calls_before_acquire"]
        and item["warmup_count"] == prelude["warmups_before_acquire"]
        for item in reset_queries
    )
    saved_plan = read_plan(workspace / "orchestrator")
    checks = [
        {
            "name": "full_fixture_job_plan_bound",
            "passed": saved_plan is not None
            and saved_plan["plan_sha256"] == job_sha256
            and saved_plan["plan"] == plan,
        },
        {
            "name": "production_journal_transitions_valid",
            "passed": not journal_problems,
        },
        {"name": "expected_outcome", "passed": state == expected_state},
        {
            "name": "reset_service_prepared_without_acquire",
            "passed": prelude["prepared_without_acquire"],
        },
        {
            "name": "regrasp_finished_away_from_home",
            "passed": prelude["non_home"] or scenario == "stop_after_prepare",
        },
        {
            "name": "reset_query_requires_holding",
            "passed": bool(reset_queries) == expected_success,
        },
        {
            "name": "no_service_switch_or_warmup_after_regrasp",
            "passed": no_switch_after_regrasp,
        },
        {
            "name": "warmups_at_home_without_token",
            "passed": all(
                item["pose"][:6] == list(HOME) and not item["token_present"]
                for item in warmups
            ),
        },
        {
            "name": "one_service_at_a_time_and_no_real_io",
            "passed": not violations and not proc.sockets and not units.units,
        },
        {
            "name": "normal_reset_consumed_real_chunk",
            "passed": not expected_success
            or bool(reset_results)
            and any(
                item.get("kind") == "chunk_response"
                and ".reset." in item.get("episode_id", "")
                for item in admission.responses
            ),
        },
    ]
    report = {
        "schema": SCHEMA,
        "scenario": scenario,
        "execution_mode": "offline",
        "physical_execution": False,
        "physical_allowed": False,
        "production_contract_used": [
            "PolicySwitcher",
            "SwitchingPolicy",
            "fr3_bridge.Policy",
            "Orchestrator",
            "AERI runtime chunk_response",
        ],
        "holding_evidence_source": "synthetic_measurement",
        "action_source": "synthetic_action_fixture",
        "profile_status": "synthetic_fixture_not_hosted_profile",
        "context": context,
        "artifacts": {
            "job_fixture": {
                "path": "job-fixture.json",
                "sha256": hashlib.sha256(job_bytes).hexdigest(),
            },
            "binding_fixture": {
                "path": "binding-fixture.json",
                "sha256": binding_sha256,
            },
        },
        "checks": checks,
        "passed": all(item["passed"] for item in checks),
        "results": {
            "state": state,
            "expected_success": expected_success,
            "expected": {
                "state": expected_state,
                "completed": expected_success,
                "reset_query": expected_success,
            },
            "actual": {
                "state": state,
                "completed": state == "COMPLETED",
                "reset_query": bool(reset_queries),
            },
            "holding": prelude["holding"],
            "queries": queries,
            "warmups": warmups,
            "admission_events": admission.events,
            "requests": admission.requests,
            "responses": admission.responses,
            "collected_responses": admission.collected_responses,
            "motion_calls": robot.motions,
            "execution_error": execution_error,
            "journal_problems": journal_problems,
            "trace": trace,
            "service_calls": units.calls,
            "switch_log": log.records,
            "journal": journal,
        },
        "source_hashes": source_hashes(),
        "unknown_limits": [
            "No physical grasp, holding, reachability, collision or reset success is established.",
            "No model inference: actions and observations are synthetic fixtures.",
            "The offline _start prelude is not connected to the production Orchestrator.",
            "This is not a hosted AERI profile or reset_policy=true integration.",
            "Handoff admission does not establish continuous physical holding.",
        ],
    }
    # The API return and saved artifact must have exactly the same JSON types.
    report = json.loads(json.dumps(report))
    (workspace / "report.json").write_text(json.dumps(report, indent=2) + "\n")
    return report
