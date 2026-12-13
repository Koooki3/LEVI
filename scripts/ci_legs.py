#!/usr/bin/env python3
"""The checks of LEVI's CI, defined once: one table of legs, run by CI and by the merge tier.

    python3 scripts/ci_legs.py run JOB      # run the legs of JOB in order; stop at the first failure
    python3 scripts/ci_legs.py list [JOB]   # the table, or the legs of one job

A leg is a name, a command, an environment, the job it belongs to and a timeout. `run` ends by
checking that the legs it ran are exactly the table's legs for that job, so a leg that was skipped
fails the job instead of passing it. .github/workflows/test.yml keeps checkout, setup, caching and
artifact steps and calls `ci_legs.py run JOB` for the checks; scripts/merge_tier.py reads the same
table (legs marked local_only are the checks CI does not run). CI runs origin/main's copy of this
file when main has one (the same rule as check_norms.py), so a branch cannot loosen the checks it is
held to: a new or changed leg takes effect after it is merged. Standard library only: it runs with
the runner's system Python, before the venv exists.
"""

from __future__ import annotations

import argparse
import os
import signal
import subprocess
import sys
import time
from dataclasses import dataclass, replace
from pathlib import Path

UV = ("uv", "run", "--no-sync")
# The environment of the Python jobs, written once. {root} is the checkout.
PYTHON_ENV = (
    ("LEVI_WORKSPACE", "{root}/.state"),
    # LEVI keeps managed caches inside its workspace (levi/paths.py).
    ("UV_CACHE_DIR", "{root}/.state/.cache/uv"),
    ("NEXT_TELEMETRY_DISABLED", "1"),
    # A fresh CI workspace must not download the DROID test sample.
    ("LEVI_DROID_SAMPLE", "off"),
    ("CUDA_VISIBLE_DEVICES", ""),
    # Shared runners are slower than a workstation: the tests' wait helpers get twice their
    # wall-clock budget (tests/conftest.py, scaled()).
    ("LEVI_TEST_TIME_SCALE", "2"),
)
# The frontend tests' wait helper reads LEVI_TEST_TIME_SCALE (src/components/ds/__tests__/dom.ts).
FRONTEND_ENV = (("NEXT_TELEMETRY_DISABLED", "1"), ("LEVI_TEST_TIME_SCALE", "2"))
# The base's copy of the norms check when the base has one: a branch cannot loosen the rules it is
# checked by. python -I keeps the script's directory off sys.path: a committed .state/tmp/argparse.py
# would replace the module.
NORMS = (
    "if git cat-file -e {base}:scripts/check_norms.py; then mkdir -p .state/tmp; "
    "git show {base}:scripts/check_norms.py > .state/tmp/check_norms.py; "
    "uv run --no-sync python -I .state/tmp/check_norms.py --base {base}; "
    "else uv run --no-sync python -I scripts/check_norms.py --base {base}; fi"
)
EWK = ".claude/skills/engineering-workflow/scripts/ewk.py"
LOCAL = "local"
CI_BASE = "origin/main"  # what CI compares with (actions/checkout leaves no local main)


@dataclass(frozen=True)
class Leg:
    name: str
    argv: tuple[str, ...]  # {base} {bun} {junit} {basetemp} {root} are filled in by resolve()
    job: str = LOCAL
    env: tuple[tuple[str, str], ...] = PYTHON_ENV
    timeout: int = 900
    local_only: bool = False  # a check CI does not run: merge_tier runs it by default
    extra: str = ""  # a name in extra_args(): arguments computed when the leg runs
    rerun: tuple[str, ...] = ()  # the command that reruns the failed tests (their node ids follow); () for none
    junit: str = ""  # set by resolve(): where the leg's junit file goes


PYTHON_BASE = "python-base"
PYTHON = "python"
FRONTEND = "frontend"
# xunit1 puts the test file in the junit file, which the rerun needs to name the failed tests.
BASE_PYTEST = (
    *UV, "pytest", "-p", "no:cacheprovider", "--basetemp={basetemp}", "--junitxml={junit}",
    "-o", "junit_family=xunit1", "-rfE",
)  # fmt: skip
# When a pytest leg fails, only its failed tests run once more: serially (no xdist), in a new process
# with the same environment, into a second junit file. Failing again fails the job; passing makes it
# green with a FLAKY-ON-RERUN annotation per test (scripts/ci_junit_summary.py).
RERUN = (
    *UV, "pytest", "-p", "no:xdist", "-p", "no:cacheprovider", "--basetemp={basetemp}-rerun",
    "--junitxml={rerun_junit}", "-o", "junit_family=xunit1", "-rfE",
)  # fmt: skip

# fmt: off
LEGS = (
    # python-base: CI's job without the agent extra
    Leg("base-env", ("uv", "sync", "--locked", "--group", "dev"), PYTHON_BASE, timeout=1200),
    # Compare the AERI schemas with main's (needs the full history).
    Leg("contracts", (*UV, "levi", "dev", "check-contracts", "--base", "{base}"), PYTHON_BASE),
    Leg("ruff", (*UV, "ruff", "check", "."), PYTHON_BASE),
    # Added lines: secrets, machine-local paths, mojibake, protected paths, and no agent
    # instruction file outside the reviewed list in .ewk.json.
    Leg("ewk-guard", ("python3", EWK, "guard", "--base", "{base}"), PYTHON_BASE),
    Leg("norms", ("bash", "-eo", "pipefail", "-c", NORMS), PYTHON_BASE),
    Leg("skills", ("python3", "scripts/check_skills.py"), PYTHON_BASE),
    Leg("no-extras-imports", (*UV, "python", "scripts/no_extras_check.py", "imports"), PYTHON_BASE),
    Leg("collect", (*UV, "pytest", "--collect-only", "-q"), PYTHON_BASE),
    Leg("no-extras-pytest", BASE_PYTEST, PYTHON_BASE, timeout=1800, extra="no-extras-files", rerun=RERUN),
    # python: the whole suite once, with the agent extra and the research group (RI, pinned in
    # uv.lock, for tests/test_ri_levi.py). Four workers, one test file per worker at a time
    # (--dist loadfile), so the tests of one file keep their order and their module-level state.
    Leg("venv", ("uv", "sync", "--locked", "--group", "dev", "--group", "research", "--extra", "agent"),
        PYTHON, timeout=1200),
    # tests/test_ri_levi.py skips itself when ri is missing: fail here if the research group is
    # dropped from the sync above, instead of the tests silently not running.
    Leg("research-import", (*UV, "python", "-c", "import ri"), PYTHON),
    Leg("pytest", (*BASE_PYTEST, "-n", "4", "--dist", "loadfile", "--durations=25"), PYTHON, timeout=3600, rerun=RERUN),
    # Checks only the merge tier runs: the documentation gate (the push guard is added by merge_tier).
    Leg("docs", (*UV, "levi", "docs", "check"), local_only=True),
    Leg("bun-install", ("{bun}", "install", "--frozen-lockfile"), FRONTEND, FRONTEND_ENV),
    Leg("validate", ("{bun}", "run", "validate"), FRONTEND, FRONTEND_ENV, timeout=1800),
    Leg("build", ("{bun}", "run", "build"), FRONTEND, FRONTEND_ENV, timeout=1800),
)
# fmt: on


def jobs() -> list[str]:
    seen: list[str] = []
    for leg in LEGS:
        if not leg.local_only and leg.job not in seen:
            seen.append(leg.job)
    return seen


def legs_of(job: str) -> list[Leg]:
    return [leg for leg in LEGS if leg.job == job and not leg.local_only]


def rerun_junit_path(junit: str) -> str:
    path = Path(junit)
    return str(path.with_name(f"{path.stem}-rerun{path.suffix}"))


def resolve(leg: Leg, root: Path, base: str, bun: str, junit: str, basetemp: str) -> Leg:
    values = {"{base}": base, "{bun}": bun, "{junit}": junit, "{rerun_junit}": rerun_junit_path(junit),
              "{basetemp}": basetemp, "{root}": str(root)}  # fmt: skip

    def fill(text: str) -> str:
        for key, value in values.items():
            text = text.replace(key, value)
        return text

    return replace(leg, argv=tuple(fill(x) for x in leg.argv), env=tuple((k, fill(v)) for k, v in leg.env),
                   rerun=tuple(fill(x) for x in leg.rerun), junit=junit)  # fmt: skip


def extra_args(leg: Leg, root: Path, env: dict[str, str]) -> list[str]:
    if leg.extra == "no-extras-files":
        listed = subprocess.run(["python3", "scripts/no_extras_check.py", "tests"], cwd=root, env=env,
                                capture_output=True, text=True, check=False)  # fmt: skip
        if listed.returncode != 0 or not listed.stdout.split():
            raise RuntimeError(f"no_extras_check.py tests listed nothing (rc {listed.returncode}): "
                               f"{listed.stderr.strip()[-400:]}")  # fmt: skip
        return listed.stdout.split()
    return []


def execute(name: str, argv: list[str], timeout: int, root: Path, env: dict[str, str]) -> int:
    try:
        child = subprocess.Popen(argv, cwd=root, env=env, start_new_session=True)
    except OSError as error:
        print(f"ci_legs: cannot run {name}: {error}", flush=True)
        return 127
    try:
        return child.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        print(f"ci_legs: {name} ran past its timeout of {timeout} s", flush=True)
        return 124
    finally:
        if child.poll() is None:  # timeout or interrupt: end the leg's whole process group
            os.killpg(child.pid, signal.SIGTERM)
            child.wait()


def junit_tool(root: Path, *args: str) -> subprocess.CompletedProcess:
    # -I: the checkout's own scripts directory is not put on sys.path
    tool = root / "scripts" / "ci_junit_summary.py"
    return subprocess.run([sys.executable, "-I", str(tool), *args], capture_output=True, text=True, check=False)


def rerun_failed(leg: Leg, root: Path, env: dict[str, str]) -> int:
    first, second = root / leg.junit, root / rerun_junit_path(leg.junit)
    second.unlink(missing_ok=True)
    listed = junit_tool(root, "--failed", str(first))
    if listed.returncode != 0:
        print(f"ci_legs: {leg.name} failed and its failed tests cannot be named, so no rerun: {listed.stderr.strip()}", flush=True)
        return 1
    ids = [line for line in listed.stdout.split("\n") if line]
    print(f"ci_legs: rerunning the {len(ids)} failed test(s) of {leg.name} once, serially", flush=True)
    set_output("rerun", "true")
    code = execute(f"{leg.name} rerun", [*leg.rerun, *ids], leg.timeout, root, env)
    if code != 0:
        print(f"ci_legs: {leg.name} failed again on the rerun (exit {code})", flush=True)
        return code
    flaky = junit_tool(root, "--flaky", str(first), str(second))
    print(flaky.stdout, end="", flush=True)
    if flaky.stdout.count("::warning title=FLAKY-ON-RERUN::") != len(ids):
        print(f"ci_legs: the rerun passed but did not run all {len(ids)} failed tests", flush=True)
        return 1
    print(f"ci_legs: {leg.name} passed on the rerun: {len(ids)} test(s) are FLAKY-ON-RERUN", flush=True)
    return 0


def run_leg(leg: Leg, root: Path, env: dict[str, str]) -> int:
    try:
        argv = [*leg.argv, *extra_args(leg, root, env)]
    except RuntimeError as error:
        print(f"ci_legs: cannot run {leg.name}: {error}", flush=True)
        return 127
    code = execute(leg.name, argv, leg.timeout, root, env)
    # Only a failed-tests exit (1) is rerun; a crash, a timeout or an interrupt is not a flaky test.
    if code == 1 and leg.rerun:
        return rerun_failed(leg, root, env)
    return code


def set_output(name: str, value: str) -> None:
    # A later workflow step reads it (steps.legs.outputs.<name>); outside GitHub Actions there is no file.
    target = os.environ.get("GITHUB_OUTPUT")
    if target:
        with open(target, "a", encoding="utf-8") as handle:
            handle.write(f"{name}={value}\n")


def run_legs(chosen: list[Leg], expected: list[str], root: Path) -> int:
    ran: list[str] = []
    for leg in chosen:
        env = {**os.environ, **dict(leg.env)}
        print(f"== {leg.name}: {' '.join(leg.argv)}", flush=True)
        started = time.monotonic()
        code = run_leg(leg, root, env)
        seconds = time.monotonic() - started
        if code != 0:
            print(f"ci_legs: leg {leg.name} FAILED (exit {code}, {seconds:.0f} s)", flush=True)
            set_output("failed", leg.name)
            return 1
        print(f"-- {leg.name}: passed in {seconds:.0f} s", flush=True)
        ran.append(leg.name)
    if ran != expected:
        missing = [x for x in expected if x not in ran]
        print(f"ci_legs: the legs that ran differ from the table: skipped {missing}, ran {ran}", flush=True)
        return 1
    print(f"ci_legs: all {len(ran)} legs ran and passed: {', '.join(ran)}", flush=True)
    return 0


def repo_root() -> Path:
    top = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True, check=False)
    return Path(top.stdout.strip() if top.returncode == 0 else os.getcwd())


def run_job(job: str, base: str) -> int:
    root = repo_root()
    chosen = [resolve(leg, root, base, "bun", ".state/tmp/build/junit.xml", ".state/tmp/build/pytest")
              for leg in legs_of(job)]  # fmt: skip
    (root / ".state" / "tmp" / "build").mkdir(parents=True, exist_ok=True)
    return run_legs(chosen, [leg.name for leg in legs_of(job)], root)


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="run the legs of one job")
    run.add_argument("job", choices=jobs())
    run.add_argument("--base", default=CI_BASE)
    show = sub.add_parser("list", help="print the table")
    show.add_argument("job", nargs="?", choices=[*jobs(), LOCAL])
    a = ap.parse_args(argv)
    if a.command == "list":
        for leg in LEGS:
            if a.job in (None, leg.job):
                print(f"{leg.job:12} {leg.name:18} {' '.join(leg.argv)}")
        return 0
    return run_job(a.job, a.base)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
