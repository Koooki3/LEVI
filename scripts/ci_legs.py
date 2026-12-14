#!/usr/bin/env python3
"""The checks of LEVI's CI, defined once: one table of legs, run by CI and by the merge tier.

    python3 scripts/ci_legs.py run JOB      # run the legs of JOB in order; stop at the first failure
    python3 scripts/ci_legs.py run JOB --fresh-clone   # the same in a fresh clone of HEAD, as a runner sees it
    python3 scripts/ci_legs.py list [JOB]   # the table, or the legs of one job
    python3 scripts/ci_legs.py partition-check   # run in the python-base job's environment

A leg is a name, a command, an environment, the job it belongs to and a timeout. `run` ends by
checking that the legs it ran are exactly the table's legs for that job, so a leg that was skipped
fails the job instead of passing it. .github/workflows/test.yml keeps checkout, setup, caching and
artifact steps and calls `ci_legs.py run JOB` for the checks; scripts/merge_tier.py reads the same
table (legs marked local_only are the checks CI does not run). CI runs origin/main's copy of this
file when main has one (the same rule as check_norms.py), so a branch cannot loosen the checks it is
held to: a new or changed leg takes effect after it is merged. Landing order: a new job or a changed `run`
command line goes into main (with its table) first and the workflow follows, because main's copy rejects a
job name or an option it does not know and the job fails until main has it. --fresh-clone checks what a green run on
this machine can hide: files that exist here and not in git, a HOME with a warm cache, nvidia-smi. Standard library only: it runs with
the runner's system Python, before the venv exists.
"""

from __future__ import annotations

import argparse
import os
import shutil
import signal
import subprocess
import sys
import tempfile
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
LOCAL = ("local",)  # the jobs of a leg that no workflow job runs
CI_BASE = "origin/main"  # what CI compares with (actions/checkout leaves no local main)


@dataclass(frozen=True)
class Leg:
    name: str
    argv: tuple[str, ...]  # {base} {bun} {junit} {basetemp} {root} are filled in by resolve()
    jobs: tuple[str, ...] = LOCAL  # the workflow jobs that run the leg
    env: tuple[tuple[str, str], ...] = PYTHON_ENV
    timeout: int = 900
    local_only: bool = False  # a check CI does not run: merge_tier runs it by default
    extra: str = ""  # a name in extra_args(): arguments computed when the leg runs
    rerun: tuple[str, ...] = ()  # the command that reruns the failed tests (their node ids follow); () for none
    junit: str = ""  # set by resolve(): where the leg's junit file goes


BASE = ("python-base",)
UNIT = ("python-unit",)
SYSTEM = ("python-system",)
BOTH = UNIT + SYSTEM
FRONTEND = ("frontend",)
# Test files that start real subprocesses, PTYs or sockets, read /proc or send signals (tests/system_tests.txt;
# tests/test_system_registry.py keeps the list complete) run in the system job, the others in the unit job.
SYSTEM_REGISTRY = "tests/system_tests.txt"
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
    Leg("base-env", ("uv", "sync", "--locked", "--group", "dev"), BASE, timeout=600),  # the step it replaces had 10 min
    # Compare the AERI schemas with main's (needs the full history).
    Leg("contracts", (*UV, "levi", "dev", "check-contracts", "--base", "{base}"), BASE),
    Leg("ruff", (*UV, "ruff", "check", "."), BASE),
    # Added lines: secrets, machine-local paths, mojibake, protected paths, and no agent
    # instruction file outside the reviewed list in .ewk.json.
    Leg("ewk-guard", ("python3", EWK, "guard", "--base", "{base}"), BASE),
    Leg("norms", ("bash", "-eo", "pipefail", "-c", NORMS), BASE),
    Leg("skills", ("python3", "scripts/check_skills.py"), BASE),
    Leg("no-extras-imports", (*UV, "python", "scripts/no_extras_check.py", "imports"), BASE),
    # Every test module imports, and the unit and system jobs together collect exactly the tests one
    # full collection finds, each once (partition_check below).
    Leg("collect", (*UV, "python", "-I", "{self}", "partition-check"), BASE),
    Leg("no-extras-pytest", BASE_PYTEST, BASE, timeout=1800, extra="no-extras-files", rerun=RERUN),
    # python (unit) and python (system): the whole suite once, split by tests/system_tests.txt, with the
    # agent extra and the research group (RI, pinned in uv.lock, for tests/test_ri_levi.py). One test
    # file per worker at a time (--dist loadfile), so the tests of one file keep their order and their
    # module-level state. The unit job has four workers; the system tests, which start processes and
    # wait on them, get two so they do not compete for the runner's four cpus.
    Leg("venv", ("uv", "sync", "--locked", "--group", "dev", "--group", "research", "--extra", "agent"),
        BOTH, timeout=600),
    # tests/test_ri_levi.py skips itself when ri is missing: fail here if the research group is
    # dropped from the sync above, instead of the tests silently not running.
    Leg("research-import", (*UV, "python", "-c", "import ri"), BOTH),
    Leg("pytest-unit", (*BASE_PYTEST, "-n", "4", "--dist", "loadfile", "--durations=25"), UNIT,
        timeout=3600, extra="unit-ignores", rerun=RERUN),
    Leg("pytest-system", (*BASE_PYTEST, "-n", "2", "--dist", "loadfile", "--durations=25"), SYSTEM,
        timeout=3600, extra="system-files", rerun=RERUN),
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
        seen += [job for job in leg.jobs if not leg.local_only and job not in seen]
    return seen


def legs_in(table: tuple[Leg, ...], job: str) -> list[Leg]:
    return [leg for leg in table if job in leg.jobs and not leg.local_only]


def legs_of(job: str) -> list[Leg]:
    return legs_in(LEGS, job)


def rerun_junit_path(junit: str) -> str:
    path = Path(junit)
    return str(path.with_name(f"{path.stem}-rerun{path.suffix}"))


# tool: the ci_legs.py a leg runs for {self} (CI's copy of main's table, or the clone's own in a fresh clone)
def resolve(leg: Leg, root: Path, base: str, bun: str, junit: str, basetemp: str, tool: Path) -> Leg:
    values = {"{self}": str(tool), "{base}": base, "{bun}": bun, "{junit}": junit, "{rerun_junit}": rerun_junit_path(junit),
              "{basetemp}": basetemp, "{root}": str(root)}  # fmt: skip

    def fill(text: str) -> str:
        for key, value in values.items():
            text = text.replace(key, value)
        return text

    return replace(leg, argv=tuple(fill(x) for x in leg.argv), env=tuple((k, fill(v)) for k, v in leg.env),
                   rerun=tuple(fill(x) for x in leg.rerun), junit=junit)  # fmt: skip


def registry(root: Path) -> list[str]:
    lines = (root / SYSTEM_REGISTRY).read_text(encoding="utf-8").splitlines()
    return [line.strip() for line in lines if line.strip() and not line.strip().startswith("#")]


def extra_args(leg: Leg, root: Path, env: dict[str, str]) -> list[str]:
    if leg.extra == "unit-ignores":
        return [f"--ignore={path}" for path in registry(root)]
    if leg.extra == "system-files":
        files = registry(root)
        if not files:
            raise RuntimeError(f"{SYSTEM_REGISTRY} lists no test file, so the system job would run nothing")
        return files
    if leg.extra == "no-extras-files":
        listed = subprocess.run(["python3", "scripts/no_extras_check.py", "tests"], cwd=root, env=env,
                                capture_output=True, text=True, check=False)  # fmt: skip
        if listed.returncode != 0 or not listed.stdout.split():
            raise RuntimeError(f"no_extras_check.py tests listed nothing (rc {listed.returncode}): "
                               f"{listed.stderr.strip()[-400:]}")  # fmt: skip
        return listed.stdout.split()
    return []


def collect_ids(root: Path, pytest: list[str], args: list[str], env: dict[str, str]) -> set[str]:
    done = subprocess.run([*pytest, "--collect-only", "-q", "-p", "no:cacheprovider", *args], cwd=root, env=env,
                          capture_output=True, text=True, check=False)  # fmt: skip
    if done.returncode != 0:
        raise RuntimeError(f"`pytest --collect-only {' '.join(args)[:200]}` exited {done.returncode}:\n{done.stdout[-1500:]}{done.stderr[-500:]}")  # fmt: skip
    return {line for line in done.stdout.splitlines() if "::" in line}


# The unit and system jobs together must run every test, each once: the node ids their commands
# collect equal the node ids of one full collection (a wrong registry entry moves a file between jobs,
# a broken one drops it).
def partition_check(root: Path, pytest: list[str], env: dict[str, str]) -> int:
    try:
        full = collect_ids(root, pytest, [], env)
        unit = collect_ids(root, pytest, [f"--ignore={path}" for path in registry(root)], env)
        system = collect_ids(root, pytest, registry(root), env)
    except (RuntimeError, OSError) as error:
        print(f"ci_legs: partition check cannot collect: {error}", flush=True)
        return 1
    problems = [
        ("collected by neither job", sorted(full - unit - system)),
        ("collected by a job but not by the full collection", sorted((unit | system) - full)),
        ("collected by both jobs", sorted(unit & system)),
    ]
    for what, ids in problems:
        if ids:
            print(f"ci_legs: {len(ids)} test(s) {what}, for example {ids[:5]}; see {SYSTEM_REGISTRY}", flush=True)
    if any(ids for _, ids in problems):
        return 1
    print(f"ci_legs: {len(full)} tests = {len(unit)} unit + {len(system)} system", flush=True)
    return 0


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


# The scripts that decide what counts as failed or flaky. CI runs main's copies when main has them, so a
# branch cannot loosen them (ci_annotations.py is loaded by ci_junit_summary.py from its own directory).
HELPERS = ("ci_junit_summary.py", "ci_annotations.py")
# GitHub keeps at most 10 annotations of one level per step, so 9 flaky tests are the most that are reported.
MAX_FLAKY = 9


def trusted_tools(root: Path, base: str) -> Path:
    # python -I runs them: a planted module in the copies' directory cannot replace a standard one.
    shown = [subprocess.run(["git", "show", f"{base}:scripts/{name}"], cwd=root, capture_output=True, check=False)
             for name in HELPERS]  # fmt: skip
    # A main that has the helpers but not the options ci_legs.py calls (the state before this table landed)
    # gives no guarantee to keep: the branch's copy runs until main's has them.
    if any(done.returncode != 0 for done in shown) or not all(opt in shown[0].stdout for opt in (b'"--failed"', b'"--flaky"')):
        return root / "scripts"
    target = root / ".state" / "tmp" / "ci-helpers"
    target.mkdir(parents=True, exist_ok=True)
    for name, done in zip(HELPERS, shown):
        (target / name).write_bytes(done.stdout)
    return target


def junit_tool(tools: Path, *args: str) -> subprocess.CompletedProcess:
    # -I: the checkout's own scripts directory is not put on sys.path
    tool = tools / "ci_junit_summary.py"
    return subprocess.run([sys.executable, "-I", str(tool), *args], capture_output=True, text=True, check=False)


def is_nodeid(text: str) -> bool:
    return text.partition("::")[0].endswith(".py")


def failed_test_ids(leg: Leg, first: Path, tools: Path) -> tuple[list[str], str]:
    # (ids, "") or ([], why the failed tests cannot be rerun)
    listed = junit_tool(tools, "--failed", str(first))
    if listed.returncode != 0:
        return [], f"its failed tests cannot be named: {listed.stderr.strip()}"
    ids = [line for line in listed.stdout.split("\n") if line]
    if not ids:
        return [], "the helper named no failed test (a rerun without ids would run the whole suite)"
    if not all(is_nodeid(line) for line in ids):
        return [], f"the helper on origin/main predates ci_legs (no --failed); its output is not a list of test ids: {listed.stdout.strip()[:300]}"
    return ids, ""


def rerun_failed(leg: Leg, root: Path, env: dict[str, str], tools: Path) -> int:
    first, second = root / leg.junit, root / rerun_junit_path(leg.junit)
    second.unlink(missing_ok=True)
    ids, why = failed_test_ids(leg, first, tools)
    if why:
        print(f"ci_legs: {leg.name} failed and is not rerun: {why}", flush=True)
        return 1
    if len(ids) > MAX_FLAKY:
        # Many failures mean a broken environment or a real regression, and a serial rerun of hundreds could
        # run the job into its time limit with no summary; a rerun that passed could not be annotated anyway.
        print(f"ci_legs: {len(ids)} tests of {leg.name} failed, more than {MAX_FLAKY}: not rerun (GitHub shows at most 10 "
              "annotations per step, so FLAKY-ON-RERUN could not report them all). The tests:\n" + "\n".join(ids), flush=True)  # fmt: skip
        return 1
    print(f"ci_legs: rerunning the {len(ids)} failed test(s) of {leg.name} once, serially", flush=True)
    set_output("rerun", "true")
    code = execute(f"{leg.name} rerun", [*leg.rerun, *ids], leg.timeout, root, env)
    if code != 0:
        print(f"ci_legs: {leg.name} failed again on the rerun (exit {code})", flush=True)
        return code
    flaky = junit_tool(tools, "--flaky", str(first), str(second))
    print(flaky.stdout, end="", flush=True)
    if flaky.stdout.count("::warning title=FLAKY-ON-RERUN::") != len(ids):
        print(f"ci_legs: the rerun passed but did not pass all {len(ids)} failed tests", flush=True)
        return 1
    print(f"ci_legs: {leg.name} passed on the rerun: {len(ids)} test(s) are FLAKY-ON-RERUN", flush=True)
    return 0


def run_leg(leg: Leg, root: Path, env: dict[str, str], tools: Path) -> int:
    try:
        argv = [*leg.argv, *extra_args(leg, root, env)]
    except RuntimeError as error:
        print(f"ci_legs: cannot run {leg.name}: {error}", flush=True)
        return 127
    if leg.rerun:  # a junit file of an earlier run must not be read as this run's failures
        (root / leg.junit).unlink(missing_ok=True)
    code = execute(leg.name, argv, leg.timeout, root, env)
    # Only a failed-tests exit (1) is rerun; a crash, a timeout or an interrupt is not a flaky test.
    if code == 1 and leg.rerun:
        return rerun_failed(leg, root, env, tools)
    return code


# The failed tests' names, assertion lines, durations and the runner load go to the run's summary page and
# to annotations (readable without signing in), so a failure is identifiable without the logs.
def report_failure(leg: Leg, root: Path, tools: Path) -> None:
    files = [str(root / leg.junit), str(root / rerun_junit_path(leg.junit))]
    print(junit_tool(tools, *files).stdout, end="", flush=True)


def set_output(name: str, value: str) -> None:
    # A later workflow step reads it (steps.legs.outputs.<name>); outside GitHub Actions there is no file.
    target = os.environ.get("GITHUB_OUTPUT")
    if target:
        with open(target, "a", encoding="utf-8") as handle:
            handle.write(f"{name}={value}\n")


def run_legs(chosen: list[Leg], expected: list[str], root: Path, tools: Path, overrides: dict[str, str]) -> int:
    ran: list[str] = []
    for leg in chosen:
        env = {**os.environ, **dict(leg.env), **overrides}
        print(f"== {leg.name}: {' '.join(leg.argv)}", flush=True)
        started = time.monotonic()
        code = run_leg(leg, root, env, tools)
        seconds = time.monotonic() - started
        if code != 0:
            print(f"ci_legs: leg {leg.name} FAILED (exit {code}, {seconds:.0f} s)", flush=True)
            set_output("failed", leg.name)
            if leg.rerun:
                report_failure(leg, root, tools)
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


def run_job(job: str, base: str, table: tuple[Leg, ...], root: Path, overrides: dict[str, str], tool: Path) -> int:
    chosen = [resolve(leg, root, base, "bun", ".state/tmp/build/junit.xml", ".state/tmp/build/pytest", tool)
              for leg in legs_in(table, job)]  # fmt: skip
    (root / ".state" / "tmp" / "build").mkdir(parents=True, exist_ok=True)
    return run_legs(chosen, [leg.name for leg in legs_in(table, job)], root, trusted_tools(root, base), overrides)


# PATH with the directories that hold nvidia-* tools replaced by symlink copies without them (nothing in
# the real directories changes), so `nvidia-smi` is not found, as on the runner. The copies live in bindir,
# which is outside the clone: inside it, ruff and the norms scan would read them.
def without_nvidia(path: str, bindir: Path) -> str:
    kept: list[str] = []
    for entry in path.split(os.pathsep):
        names = sorted(Path(entry).iterdir()) if Path(entry).is_dir() else []
        if not any(name.name.startswith(("nvidia-", "nvidia_")) for name in names):
            kept.append(entry)
            continue
        mirror = bindir / str(len(kept))
        mirror.mkdir()
        for name in names:
            if not name.name.startswith(("nvidia-", "nvidia_")):
                (mirror / name.name).symlink_to(name)
        kept.append(str(mirror))
    return os.pathsep.join(kept)


def git_out(root: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=False)
    return done.stdout.strip() if done.returncode == 0 else ""


def run_fresh(job: str, base: str, table: tuple[Leg, ...], root: Path, extra_env: dict[str, str], keep: bool) -> int:
    sha = git_out(root, "rev-parse", "HEAD")
    if not sha:
        print(f"ci_legs: {root} has no commit to clone", flush=True)
        return 2
    if git_out(root, "status", "--porcelain"):
        print("ci_legs: uncommitted changes are not in the clone: it holds the commit HEAD only", flush=True)
    scratch = root / ".state" / "tmp"
    scratch.mkdir(parents=True, exist_ok=True)
    clone = Path(tempfile.mkdtemp(prefix=f"fresh-clone-{sha[:8]}-", dir=scratch))
    bindir = Path(tempfile.mkdtemp(prefix="fresh-bin-", dir=scratch))
    try:
        steps = (["git", "clone", "-q", "--no-hardlinks", str(root), str(clone)],
                 ["git", "-C", str(clone), "-c", "advice.detachedHead=false", "checkout", "-q", sha])  # fmt: skip
        if any(subprocess.run(step, check=False).returncode != 0 for step in steps):
            print("ci_legs: cannot clone the commit", flush=True)
            return 2
        home = clone / ".state" / "home"
        home.mkdir(parents=True)
        overrides = {"HOME": str(home), "PATH": without_nvidia(os.environ.get("PATH", ""), bindir),
                     "CI": "true", "GITHUB_ACTIONS": "true", **extra_env}  # fmt: skip
        print(f"ci_legs: fresh clone of {sha[:12]} in {clone}, HOME {home}", flush=True)
        return run_job(job, base, table, clone, overrides, clone / "scripts" / "ci_legs.py")
    finally:
        for path in (() if keep else (clone, bindir)):
            if path.parent == scratch:
                shutil.rmtree(path, ignore_errors=True)


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="run the legs of one job")
    run.add_argument("job", choices=jobs())
    run.add_argument("--base", default=CI_BASE)
    run.add_argument("--fresh-clone", action="store_true", help="run in a fresh clone of HEAD with its own HOME and no nvidia-* on PATH")
    run.add_argument("--keep-clone", action="store_true", help="with --fresh-clone: leave the clone for reading")
    run.add_argument("--env", action="append", default=[], metavar="NAME=VALUE", help="with --fresh-clone: set a variable (a uv cache or Python directory outside the clone)")
    sub.add_parser("partition-check", help="the unit and system jobs collect what one full collection finds")
    show = sub.add_parser("list", help="print the table")
    show.add_argument("job", nargs="?", choices=[*jobs(), *LOCAL])
    a = ap.parse_args(argv)
    if a.command == "list":
        for leg in LEGS:
            if a.job in (None, *leg.jobs):
                print(f"{','.join(leg.jobs):22} {leg.name:18} {' '.join(leg.argv)}")
        return 0
    if a.command == "partition-check":
        return partition_check(repo_root(), ["uv", "run", "--no-sync", "pytest"], dict(os.environ))
    root = repo_root()
    if a.fresh_clone:
        extra = dict(item.split("=", 1) for item in a.env)
        return run_fresh(a.job, a.base, LEGS, root, extra, a.keep_clone)
    return run_job(a.job, a.base, LEGS, root, {}, Path(__file__).resolve())


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
