"""Run the fixed offline scenario matrix without a web server or devices.

    python -m levi.automatic.offline_report --workspace /path/to/isolated/state --seed 42

This executes child workers and preserves their evidence. It neither calls an
LLM nor evaluates a physical grasp. A repeat request in the same workspace
returns the existing run; use a new workspace to evaluate another code version.
"""

import argparse
import json
import subprocess
import sys
import time
from dataclasses import replace
from pathlib import Path

from levi.automatic.offline_worker import atomic_json
from levi.marvel0.reset_harness import TERMINAL, HarnessError, HarnessManager

EXPECTED = {
    "normal_random": "succeeded",
    "empty_grasp_retry": "succeeded",
    "held_unknown": "blocked",
    "stale_obs": "blocked",
    "handoff_mismatch": "blocked",
    "unreachable": "blocked",
    "stop": "stopped",
}


def run_role_matrix(seed: int) -> dict:
    """Additional fake role evidence, without extending the web scenario catalog."""
    from levi.automatic.offline_harness import FakeSkillExecutor, run_scenario
    from levi.automatic.offline_roles import FakeRoleSession

    results = []
    for scenario, expected in EXPECTED.items():
        run = run_scenario(
            scenario, seed, f"roles_{scenario}_{seed}", role_contract=True
        )
        matched = run["status"] == expected
        if expected == "succeeded":
            roles = run.get("roles", {})
            matched = (
                matched and roles.get("phase") == 2 and roles.get("policy_epoch") == 3
            )
            matched = matched and [
                row["binding"]["role"] for row in roles.get("dispatches", [])
            ] == ["forward", "reset", "forward"]
        results.append(
            {
                "scenario_id": scenario,
                "expected_status": expected,
                "matched": matched,
                "run": run,
            }
        )

    refusals = []
    for mutation in (
        "role",
        "profile",
        "job",
        "policy",
        "checkpoint",
        "instruction",
        "epoch",
        "chunk",
        "observation",
        "stale",
        "revoked",
        "stop",
    ):
        session = FakeRoleSession(f"refuse-{mutation}")
        executor = FakeSkillExecutor(session.run_id)
        session.observe(executor.observe(), now_ms=executor.time_ms)
        chunk = session.propose()
        fields = {
            "role": "reset",
            "profile": "profile_id",
            "job": "job_id",
            "policy": "policy_id",
            "checkpoint": "checkpoint_ref",
            "instruction": "instruction",
        }
        if mutation in fields:
            field = "role" if mutation == "role" else fields[mutation]
            chunk = replace(chunk, binding=replace(chunk.binding, **{field: "foreign"}))
        elif mutation == "epoch":
            chunk = replace(chunk, policy_epoch=2)
        elif mutation == "chunk":
            chunk = replace(chunk, chunk_id="foreign-chunk")
        elif mutation == "observation":
            chunk = replace(chunk, observation_seq=chunk.observation_seq + 1)
        elif mutation == "revoked":
            session.clear_chunks()
        elif mutation == "stop":
            session.stop()
        now_ms = executor.time_ms + (101 if mutation == "stale" else 0)
        try:
            session.dispatch(chunk, now_ms=now_ms)
        except ValueError as error:
            refusals.append(
                {"mutation": mutation, "refused": True, "reason": str(error)}
            )
        else:
            refusals.append({"mutation": mutation, "refused": False})
    return {
        "schema": "levi.reset_harness.fake_roles.v1",
        "execution_mode": "offline",
        "adapter": "fake",
        "physical_execution": False,
        "physical_allowed": False,
        "seed": seed,
        "results": results,
        "refusals": refusals,
        "passed": all(row["matched"] for row in results)
        and all(row["refused"] for row in refusals),
    }


def isolated_role_matrix(seed: int) -> dict:
    def failed(reason: str, **worker) -> dict:
        return {
            "schema": "levi.reset_harness.fake_roles.v1",
            "execution_mode": "offline",
            "adapter": "fake",
            "physical_execution": False,
            "physical_allowed": False,
            "seed": seed,
            "passed": False,
            "results": [],
            "refusals": [],
            "failure": reason,
            "worker": worker,
        }

    def output_text(value) -> str:
        return (
            value.decode("utf-8", errors="replace")
            if isinstance(value, bytes)
            else value or ""
        )

    # The child must run this checkout's code (not whatever ``levi`` the caller's
    # working directory or PYTHONPATH holds) with CUDA hidden, like the harness
    # worker: isolated mode, this repository root first on sys.path, own cwd.
    source = Path(__file__).resolve().parents[2]
    bootstrap = (
        "import runpy, sys; sys.path.insert(0, sys.argv.pop(1)); "
        "runpy.run_module('levi.automatic.offline_report', run_name='__main__')"
    )
    try:
        completed = subprocess.run(
            [
                sys.executable,
                "-I",
                "-B",
                "-c",
                bootstrap,
                str(source),
                "--roles-only",
                "--seed",
                str(seed),
            ],
            cwd=source,
            env={
                "LANG": "C.UTF-8",
                "CUDA_VISIBLE_DEVICES": "",
                "OMP_NUM_THREADS": "1",
                "OPENBLAS_NUM_THREADS": "1",
            },
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
        )
    except subprocess.TimeoutExpired as error:
        return failed(
            "role_worker_timeout",
            stdout=output_text(error.stdout),
            stderr=output_text(error.stderr),
        )
    except OSError as error:
        return failed("role_worker_start_failed", error_type=type(error).__name__)
    worker = {
        "returncode": completed.returncode,
        "stdout": completed.stdout,
        "stderr": completed.stderr,
    }
    if completed.returncode not in (0, 1):
        return failed("role_worker_exit_error", **worker)

    def reject_nonfinite(_value):
        raise ValueError("nonfinite JSON value")

    try:
        report = json.loads(completed.stdout, parse_constant=reject_nonfinite)
        # JSON exponents such as 1e999 also decode to nonfinite Python floats.
        json.dumps(report, allow_nan=False)
    except (ValueError, TypeError, RecursionError, OverflowError):
        return failed("role_worker_invalid_json", **worker)
    if (
        not isinstance(report, dict)
        or report.get("schema") != "levi.reset_harness.fake_roles.v1"
        or report.get("execution_mode") != "offline"
        or report.get("adapter") != "fake"
        or report.get("physical_execution") is not False
        or report.get("physical_allowed") is not False
        or type(report.get("passed")) is not bool
        or type(report.get("seed")) is not int
        or report.get("seed") != seed
        or not isinstance(report.get("results"), list)
        or not isinstance(report.get("refusals"), list)
    ):
        return failed("role_worker_invalid_report", **worker)
    if report["passed"] and (
        completed.returncode != 0
        or len(report["results"]) != len(EXPECTED)
        or len(report["refusals"]) != 12
        or any(
            not isinstance(row, dict) or row.get("matched") is not True
            for row in report["results"]
        )
        or any(
            not isinstance(row, dict) or row.get("refused") is not True
            for row in report["refusals"]
        )
    ):
        return failed("role_worker_inconsistent_pass", **worker)
    # Exit 1 is an expected failed check, whose detailed evidence must survive.
    report["worker"] = {"returncode": completed.returncode, "stderr": completed.stderr}
    return report


def run_matrix(workspace: Path, seed: int) -> dict:
    manager = HarnessManager(workspace / "offline-reset-harness")
    results = []
    began = time.monotonic()
    for scenario, expected in EXPECTED.items():
        deadline = time.monotonic() + 35
        while True:
            try:
                run = manager.start(f"matrix_{scenario}_{seed}", scenario, seed)
                break
            except HarnessError as error:
                if error.code != "run_active" or time.monotonic() > deadline:
                    raise
                time.sleep(0.01)
        while run["status"] not in TERMINAL:
            if time.monotonic() > deadline:
                raise TimeoutError("offline matrix worker timed out")
            time.sleep(0.01)
            run = manager.get(run["run_id"])
        results.append(
            {
                "scenario_id": scenario,
                "expected_status": expected,
                "matched": run["status"] == expected,
                "run": run,
            }
        )
    roles = isolated_role_matrix(seed)
    report = {
        "schema": "levi.reset_harness.matrix.v1",
        "execution_mode": "offline",
        "physical_execution": False,
        "adapter": "fake",
        "provider": "scripted",
        "seed": seed,
        "passed": all(row["matched"] for row in results) and roles["passed"],
        "results": results,
        "fake_roles": roles,
        "wall_ms": round((time.monotonic() - began) * 1000),
        "llm_calls": 0,
        "input_tokens": None,
        "output_tokens": None,
    }
    atomic_json(workspace / "reset-harness-report.json", report)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--roles-only", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.roles_only:
        from levi.automatic.offline_worker import disable_network

        disable_network()
        report = run_role_matrix(args.seed)
        print(json.dumps(report, allow_nan=False))
        return 0 if report["passed"] else 1
    if args.workspace is None:
        parser.error("--workspace is required")
    report = run_matrix(args.workspace, args.seed)
    for row in report["results"]:
        print(
            f"{row['scenario_id']}: {row['run']['status']} (expected {row['expected_status']})"
        )
    print(f"offline matrix matched: {report['passed']}; wall_ms: {report['wall_ms']}")
    print(args.workspace / "reset-harness-report.json")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
