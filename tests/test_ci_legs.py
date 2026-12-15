# scripts/ci_legs.py: the checks of CI are one table, run by the workflow's jobs and by the merge tier.
# The workflow keeps checkout, setup and artifact steps; every job calls `ci_legs.py run <job>`, and a
# job whose legs were not all run fails (a leg that silently did not run reported green).

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import ci_legs

WORKFLOW = ROOT / ".github" / "workflows" / "test.yml"
SCRIPT = ROOT / "scripts" / "ci_legs.py"


def workflow_jobs() -> dict:
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]


def legs_step(job: dict) -> dict:
    [step] = [s for s in job["steps"] if s.get("id") == "legs"]
    return step


def py(code: str) -> tuple[str, ...]:
    return (sys.executable, "-c", code)


def test_the_workflow_has_a_job_for_every_job_of_the_table_and_calls_run_for_it():
    jobs = workflow_jobs()
    assert set(jobs) == set(ci_legs.jobs()), (
        f"{WORKFLOW.name} jobs {sorted(jobs)} differ from the jobs of scripts/ci_legs.py {ci_legs.jobs()}: "
        "a job needs its legs in the table, and a table job needs a workflow job that runs them"
    )
    for name, job in jobs.items():
        call = f"ci_legs.py run {name}\n"
        assert call in legs_step(job)["run"] + "\n", (
            f"job {name} must run its checks with `python3 -I scripts/ci_legs.py run {name}` in a step with id: legs"
        )


def test_no_workflow_step_runs_a_check_the_table_does_not_have():
    # Steps that prepare the runner; everything else belongs in the table.
    allowed = ("scripts/ci_install_ffmpeg.sh",)
    for name, job in workflow_jobs().items():
        for step in job["steps"]:
            run = step.get("run", "")
            if step is legs_step(job) or not run:
                continue
            assert run.startswith(allowed), (
                f"job {name} runs `{run}` outside scripts/ci_legs.py: add it as a leg of the table, or to `allowed` "
                "here if it only prepares or reports on the runner"
            )


def test_the_job_environment_lives_in_the_table_once():
    table = {key for leg in ci_legs.LEGS for key, _ in leg.env}
    for name, job in workflow_jobs().items():
        repeated = table & set(job.get("env", {}))
        assert not repeated, f"job {name} sets {sorted(repeated)} that scripts/ci_legs.py already sets for every leg"


def test_the_uv_cache_the_workflow_saves_is_the_one_the_table_sets():
    cache = dict(ci_legs.PYTHON_ENV)["UV_CACHE_DIR"].replace("{root}", "${{ github.workspace }}")
    for name, job in workflow_jobs().items():
        for step in job["steps"]:
            if step.get("uses", "").startswith("astral-sh/setup-uv"):
                assert step["with"]["cache-local-path"] == cache, (
                    f"job {name}: setup-uv caches another directory than the one uv writes to"
                )


def origin_main_copy_runs(tmp_path: Path, main_has_table: bool) -> subprocess.CompletedProcess:
    # The workflow's own legs step, run in a repository whose origin/main holds one table and whose
    # branch holds another.
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    ident = ["-c", "user.name=t", "-c", "user.email=t@example.com"]

    def git(*args: str) -> str:
        done = subprocess.run(["git", "-C", str(repo), *ident, *args], check=True, capture_output=True, text=True)
        return done.stdout.strip()

    git("init", "-q", "-b", "topic")
    table = repo / "scripts" / "ci_legs.py"
    if main_has_table:
        table.write_text("import sys\nprint('MAIN COPY', sys.argv[1:])\n")
    else:
        (repo / "README").write_text("x\n")
    git("add", "-A")
    git("commit", "-qm", "main")
    git("update-ref", "refs/remotes/origin/main", "HEAD")
    table.write_text("import sys\nprint('BRANCH COPY', sys.argv[1:])\n")
    git("add", "-A")
    git("commit", "-qm", "branch")
    step = legs_step(workflow_jobs()["python-base"])["run"]
    return subprocess.run(["bash", "-e", "-c", step], cwd=repo, capture_output=True, text=True, check=False)


def test_ci_runs_the_copy_of_the_table_on_origin_main_when_main_has_one(tmp_path):
    done = origin_main_copy_runs(tmp_path, main_has_table=True)
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "MAIN COPY ['run', 'python-base']"


def test_ci_runs_the_branch_table_when_main_has_none(tmp_path):
    done = origin_main_copy_runs(tmp_path, main_has_table=False)
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "BRANCH COPY ['run', 'python-base']"


def test_ci_fails_when_there_is_no_origin_main_to_read_the_table_from(tmp_path):
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    (repo / "scripts" / "ci_legs.py").write_text("print('BRANCH COPY')\n")
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    step = legs_step(workflow_jobs()["python-unit"])["run"]
    done = subprocess.run(["bash", "-e", "-c", step], cwd=repo, capture_output=True, text=True, check=False)
    assert done.returncode != 0 and "BRANCH COPY" not in done.stdout


def test_leg_names_are_unique_and_every_job_has_legs():
    names = [leg.name for leg in ci_legs.LEGS]
    assert len(names) == len(set(names)), names
    assert all(ci_legs.legs_of(job) for job in ci_legs.jobs())


def test_the_python_legs_share_one_environment_and_the_frontend_has_its_own():
    for leg in ci_legs.LEGS:
        assert leg.env == (ci_legs.FRONTEND_ENV if leg.jobs == ci_legs.FRONTEND else ci_legs.PYTHON_ENV), leg.name


def run_legs(legs: list, expected: list[str], tmp_path: Path, extra_env: dict):
    # ci_legs.run_legs in its own process, as CI runs it.
    code = (
        "import sys, pathlib, ci_legs\n"
        "legs = eval(sys.argv[1], vars(ci_legs))\n"
        "sys.exit(ci_legs.run_legs(legs, eval(sys.argv[2]), pathlib.Path(sys.argv[3]), pathlib.Path(sys.argv[4]), {}))\n"
    )
    env = {**os.environ, "PYTHONPATH": str(ROOT / "scripts"), **extra_env}
    return subprocess.run([sys.executable, "-c", code, repr(legs), repr(expected), str(tmp_path), str(ROOT / "scripts")],
                          capture_output=True, text=True, env=env, check=False)  # fmt: skip


def leg(name: str, script: str, timeout: int) -> ci_legs.Leg:
    return ci_legs.Leg(name, py(script), env=(), timeout=timeout)


def test_every_leg_runs_in_order_and_the_job_passes(tmp_path):
    log = tmp_path / "order"
    legs = [leg(n, f"open({str(log)!r}, 'a').write({n!r} + ' ')", 60) for n in ("one", "two", "three")]
    done = run_legs(legs, ["one", "two", "three"], tmp_path, {})
    assert done.returncode == 0, done.stdout + done.stderr
    assert log.read_text() == "one two three "


def test_the_first_failing_leg_stops_the_job_and_is_named(tmp_path):
    log = tmp_path / "order"
    legs = [
        leg("one", f"open({str(log)!r}, 'a').write('one ')", 60),
        leg("two", "raise SystemExit(5)", 60),
        leg("three", f"open({str(log)!r}, 'a').write('three ')", 60),
    ]
    done = run_legs(legs, ["one", "two", "three"], tmp_path, {})
    assert done.returncode == 1
    assert "leg two FAILED (exit 5" in done.stdout
    assert log.read_text() == "one ", "the leg after the failure must not run"


def test_a_leg_of_the_table_that_did_not_run_fails_the_job(tmp_path):
    legs = [leg("one", "pass", 60), leg("three", "pass", 60)]
    done = run_legs(legs, ["one", "two", "three"], tmp_path, {})
    assert done.returncode == 1
    assert "skipped ['two']" in done.stdout


def test_a_leg_past_its_timeout_fails_and_its_processes_end(tmp_path):
    pid_file = tmp_path / "pid"
    script = f"import os, time; open({str(pid_file)!r}, 'w').write(str(os.getpid())); time.sleep(120)"
    started = time.monotonic()
    done = run_legs([leg("slow", script, 2)], ["slow"], tmp_path, {})
    assert time.monotonic() - started < 60, "the job waited for the leg to end by itself"
    assert done.returncode == 1
    assert "slow ran past its timeout of 2 s" in done.stdout and "leg slow FAILED (exit 124" in done.stdout
    with pytest.raises(ProcessLookupError):
        os.kill(int(pid_file.read_text()), 0)


def test_a_missing_program_fails_the_leg(tmp_path):
    bad = ci_legs.Leg("nope", (str(tmp_path / "no-such-program"),), env=())
    done = run_legs([bad], ["nope"], tmp_path, {})
    assert done.returncode == 1 and "cannot run nope" in done.stdout


def test_a_leg_runs_with_its_environment(tmp_path):
    out = tmp_path / "seen"
    script = f"import os; open({str(out)!r}, 'w').write(os.environ['LEG_VALUE'])"
    legs = [ci_legs.Leg("env", py(script), env=(("LEG_VALUE", "from the table"),))]
    assert run_legs(legs, ["env"], tmp_path, {}).returncode == 0
    assert out.read_text() == "from the table"


def test_the_failed_leg_is_written_to_the_step_output(tmp_path):
    out = tmp_path / "github_output"
    done = run_legs([leg("pytest", "raise SystemExit(1)", 60)], ["pytest"], tmp_path, {"GITHUB_OUTPUT": str(out)})
    assert done.returncode == 1
    assert out.read_text() == "failed=pytest\n"


def test_resolve_fills_every_placeholder_of_every_leg():
    for item in ci_legs.LEGS:
        done = ci_legs.resolve(item, ROOT, "origin/main", "bun", "j.xml", "bt", SCRIPT)
        text = " ".join(done.argv) + " ".join(v for _, v in done.env)
        assert "{" not in text.replace("${{", ""), (item.name, text)


def test_list_prints_the_table(tmp_path):
    done = subprocess.run([sys.executable, "-I", str(SCRIPT), "list", "frontend"], capture_output=True, text=True, check=False)
    assert done.returncode == 0 and "validate" in done.stdout and "ruff" not in done.stdout


# The throwaway project below is real pytest in a temporary directory; a marker file under it makes a
# test fail on its first run only.
FLAKY_TESTS = """
import os
from pathlib import Path
import pytest

MARKS = Path({marks!r})


def first_run_fails(name):
    marker = MARKS / name
    if marker.exists():
        return
    marker.write_text("seen")
    raise AssertionError(name + " fails on its first run")


def test_stable():
    assert True


def test_flaky_function():
    first_run_fails("function")


class TestGroup:
    def test_flaky_method(self):
        first_run_fails("method")


@pytest.mark.parametrize("label", ["a b", "c"])
def test_flaky_param(label):
    first_run_fails("param-" + label.replace(" ", "_"))


@pytest.mark.skipif(True, reason="junit writes it as <skipped>, like an xfail")
def test_skipped():
    pass


@pytest.mark.xfail(strict=True, reason="a known failure")
@pytest.mark.parametrize("n", [1, 2])
def test_known_failure(n):
    assert n == 0
"""
ALWAYS_FAILS = "def test_stable():\n    pass\n\n\ndef test_broken():\n    assert 1 == 2\n"
SERIAL_ONLY = "import os\n\n\ndef test_needs_no_worker():\n    assert 'PYTEST_XDIST_WORKER' not in os.environ\n"


def project(tmp_path: Path, test_source: str) -> Path:
    root = tmp_path / "project"
    (root / "scripts").mkdir(parents=True)
    (root / "marks").mkdir()
    for name in ("ci_junit_summary.py", "ci_annotations.py"):
        (root / "scripts" / name).write_text((ROOT / "scripts" / name).read_text(encoding="utf-8"))
    (root / "test_sample.py").write_text(test_source.replace("{marks!r}", repr(str(root / "marks"))))
    # its own rootdir: CI's --basetemp sits inside the checkout, where pytest would take LEVI's pyproject.toml
    (root / "pytest.ini").write_text("[pytest]\n")
    return root


def pytest_leg(root: Path) -> ci_legs.Leg:
    # ci_legs' own pytest flags with the project's interpreter in place of `uv run --no-sync`
    run = (sys.executable, "-m", "pytest")
    flags = ("-n", "2", "--dist", "loadfile")
    first = ci_legs.BASE_PYTEST[len(ci_legs.UV) + 1 :] + flags
    again = ci_legs.RERUN[len(ci_legs.UV) + 1 :]
    leg = ci_legs.Leg("pytest", (*run, *first), env=(), rerun=(*run, *again))
    return ci_legs.resolve(leg, root, "main", "bun", "junit.xml", "tmp-pytest", SCRIPT)


def run_rerun_with(root: Path, extra_env: dict, tools: Path) -> tuple[subprocess.CompletedProcess, str]:
    out = root / "github_output"
    leg = pytest_leg(root)
    # the outer pytest-xdist worker's variables would make every inner run look like a worker
    outer = {k: v for k, v in os.environ.items() if not k.startswith(("PYTEST_XDIST", "PYTEST_CURRENT"))}
    env = {**outer, "GITHUB_OUTPUT": str(out), "PYTHONPATH": str(ROOT / "scripts"),
           "LEVI_TEST_TIME_SCALE": "1", **extra_env}  # fmt: skip
    code = "import sys, pathlib, ci_legs\nsys.exit(ci_legs.run_legs([eval(sys.argv[1], vars(ci_legs))], ['pytest'], pathlib.Path(sys.argv[2]), pathlib.Path(sys.argv[3]), {}))\n"
    done = subprocess.run([sys.executable, "-c", code, repr(leg), str(root), str(tools)], cwd=root, env=env,
                          capture_output=True, text=True, check=False, timeout=240)  # fmt: skip
    return done, out.read_text() if out.exists() else ""


def run_rerun(root: Path, extra_env: dict) -> tuple[subprocess.CompletedProcess, str]:
    return run_rerun_with(root, extra_env, root / "scripts")


def test_failed_tests_pass_on_the_serial_rerun_and_the_job_is_green_with_one_warning_each(tmp_path):
    root = project(tmp_path, FLAKY_TESTS)
    done, output = run_rerun(root, {})
    assert done.returncode == 0, done.stdout + done.stderr
    warnings = [x for x in done.stdout.splitlines() if x.startswith("::warning")]
    assert warnings == [
        "::warning title=FLAKY-ON-RERUN::FLAKY-ON-RERUN test_sample.py::TestGroup::test_flaky_method",
        "::warning title=FLAKY-ON-RERUN::FLAKY-ON-RERUN test_sample.py::test_flaky_function",
        "::warning title=FLAKY-ON-RERUN::FLAKY-ON-RERUN test_sample.py::test_flaky_param[a b]",
        "::warning title=FLAKY-ON-RERUN::FLAKY-ON-RERUN test_sample.py::test_flaky_param[c]",
    ]
    assert output == "rerun=true\n"
    first, second = (root / "junit.xml").read_text(), (root / "junit-rerun.xml").read_text()
    assert 'tests="8"' in first and 'skipped="3"' in first and "<failure" in first  # re-review N1: skips are no failures
    assert 'tests="4"' in second and "<failure" not in second, "only the failed tests run again"


def test_a_test_that_fails_twice_leaves_the_job_red_and_no_warning(tmp_path):
    root = project(tmp_path, ALWAYS_FAILS)
    done, output = run_rerun(root, {})
    assert done.returncode == 1, done.stdout
    assert "::warning" not in done.stdout and "failed again on the rerun" in done.stdout
    assert output == "rerun=true\nfailed=pytest\n"
    assert 'tests="1"' in (root / "junit-rerun.xml").read_text()


def test_the_rerun_is_serial(tmp_path):
    root = project(tmp_path, SERIAL_ONLY)
    done, _ = run_rerun(root, {})
    assert done.returncode == 0, done.stdout
    assert "::warning title=FLAKY-ON-RERUN::FLAKY-ON-RERUN test_sample.py::test_needs_no_worker" in done.stdout


def test_a_run_that_fails_to_collect_is_not_rerun(tmp_path):
    root = project(tmp_path, "def test_a(:\n")
    done, output = run_rerun(root, {})
    assert done.returncode == 1
    assert "rerunning" not in done.stdout and output == "failed=pytest\n"


def test_a_passing_run_makes_no_rerun_file_and_no_output(tmp_path):
    root = project(tmp_path, "def test_a():\n    pass\n")
    done, output = run_rerun(root, {})
    assert done.returncode == 0 and output == ""
    assert not (root / "junit-rerun.xml").exists()


def test_the_workflow_uploads_both_junit_files_and_runs_no_summary_step_of_its_own():
    for name, job in workflow_jobs().items():
        steps = {s["name"]: s for s in job["steps"] if "name" in s}
        if "Upload pytest results" not in steps:
            continue
        upload = steps["Upload pytest results"]
        assert "junit-rerun.xml" in upload["with"]["path"], name
        assert "outputs.rerun" in upload["if"], f"{name}: a green rerun must upload the junit files too"
        assert "Failed tests summary" not in steps, f"{name}: ci_legs.py reports the failed tests with main's copy of the helpers"


def split_project(tmp_path: Path, registry: str) -> Path:
    root = tmp_path / "split"
    (root / "tests").mkdir(parents=True)
    (root / "tests" / "test_fast.py").write_text("def test_one():\n    pass\n\n\ndef test_two():\n    pass\n")
    (root / "tests" / "test_proc.py").write_text("class TestGroup:\n    def test_a(self):\n        pass\n\n\ndef test_b():\n    pass\n")
    (root / ci_legs.SYSTEM_REGISTRY).write_text(registry)
    return root


def partition(root: Path) -> subprocess.CompletedProcess:
    code = (
        "import sys, pathlib, ci_legs\n"
        "sys.exit(ci_legs.partition_check(pathlib.Path(sys.argv[1]), [sys.executable, '-m', 'pytest'], {}))\n"
    )
    return subprocess.run([sys.executable, "-c", code, str(root)], cwd=root, capture_output=True, text=True, check=False,
                          env={**os.environ, "PYTHONPATH": str(ROOT / "scripts")}, timeout=120)  # fmt: skip


def test_the_unit_and_system_commands_get_the_registry_files(tmp_path):
    root = split_project(tmp_path, "# a comment\n\ntests/test_proc.py\n")
    unit, system = (ci_legs.extra_args(ci_legs.Leg("x", (), extra=name), root, {}) for name in ("unit-ignores", "system-files"))
    assert unit == ["--ignore=tests/test_proc.py"] and system == ["tests/test_proc.py"]
    with pytest.raises(RuntimeError, match="would run nothing"):
        ci_legs.extra_args(ci_legs.Leg("x", (), extra="system-files"), split_project(tmp_path / "empty", "# none\n"), {})


def test_the_two_jobs_together_collect_exactly_what_one_full_collection_finds(tmp_path):
    done = partition(split_project(tmp_path, "tests/test_proc.py\n"))
    assert done.returncode == 0, done.stdout + done.stderr
    assert "4 tests = 2 unit + 2 system" in done.stdout


def test_a_registry_entry_that_splits_a_file_makes_both_jobs_collect_its_tests(tmp_path):
    done = partition(split_project(tmp_path, "tests/test_proc.py::TestGroup\n"))
    assert done.returncode == 1
    assert "collected by both jobs" in done.stdout and "tests/test_proc.py::TestGroup::test_a" in done.stdout


def test_a_registry_entry_for_a_file_that_is_gone_fails_the_check(tmp_path):
    done = partition(split_project(tmp_path, "tests/test_renamed.py\n"))
    assert done.returncode == 1 and "cannot collect" in done.stdout


def test_the_python_jobs_run_the_unit_and_the_system_tests_with_two_and_four_workers():
    unit, system = ci_legs.legs_of("python-unit")[-1], ci_legs.legs_of("python-system")[-1]
    assert (unit.name, unit.extra, "4" == unit.argv[unit.argv.index("-n") + 1]) == ("pytest-unit", "unit-ignores", True)
    assert (system.name, system.extra, "2" == system.argv[system.argv.index("-n") + 1]) == ("pytest-system", "system-files", True)
    shared = [leg.name for leg in ci_legs.LEGS if len(leg.jobs) == 2]
    assert shared == ["venv", "research-import"], "both python jobs set up the same environment"


MANY_FLAKY = """
from pathlib import Path
import pytest

MARKS = Path({marks!r})


@pytest.mark.parametrize("n", range(COUNT))
def test_flaky(n):
    marker = MARKS / str(n)
    if not marker.exists():
        marker.write_text("seen")
        raise AssertionError("fails on its first run")
"""


def test_nine_failed_tests_are_rerun_and_annotated_and_ten_fail_the_job_at_once_with_their_count(tmp_path):
    root = project(tmp_path / "nine", MANY_FLAKY.replace("COUNT", str(ci_legs.MAX_FLAKY)))
    done, _ = run_rerun(root, {})
    assert done.returncode == 0, done.stdout
    assert done.stdout.count("::warning title=FLAKY-ON-RERUN::") == ci_legs.MAX_FLAKY
    root = project(tmp_path / "ten", MANY_FLAKY.replace("COUNT", str(ci_legs.MAX_FLAKY + 1)))
    done, output = run_rerun(root, {})
    assert done.returncode == 1
    assert "::warning" not in done.stdout and "10 tests of pytest failed, more than 9: not rerun" in done.stdout
    assert "rerunning" not in done.stdout and not (root / "junit-rerun.xml").exists(), "failed at once, no rerun"
    assert "test_sample.py::test_flaky[9]" in done.stdout, "the job log still names every test"
    assert output == "failed=pytest\n"


def test_a_leg_that_fails_after_the_rerun_reports_what_still_fails_with_annotations(tmp_path):
    root = project(tmp_path, ALWAYS_FAILS)
    out = tmp_path / "step_summary.md"
    done, _ = run_rerun(root, {"GITHUB_ACTIONS": "true", "GITHUB_STEP_SUMMARY": str(out)})
    assert done.returncode == 1
    assert done.stdout.count("::error") == 1 and "test_broken" in done.stdout
    assert "1 test(s) failed on the first run" in out.read_text()


def git_repo(root: Path) -> list[str]:
    ident = ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run([*ident, "init", "-q", "-b", "topic"], check=True)
    return ident


def test_ci_runs_the_copies_of_the_helpers_on_origin_main_when_main_has_both(tmp_path):
    root = tmp_path / "repo"
    (root / "scripts").mkdir(parents=True)
    ident = git_repo(root)
    for name in ci_legs.HELPERS:
        (root / "scripts" / name).write_text(f'# main {name} "--failed" "--flaky"\n')
    subprocess.run([*ident, "add", "-A"], check=True)
    subprocess.run([*ident, "commit", "-qm", "main"], check=True)
    subprocess.run([*ident, "update-ref", "refs/remotes/origin/main", "HEAD"], check=True)
    for name in ci_legs.HELPERS:
        (root / "scripts" / name).write_text(f"# branch {name}, looser\n")
    tools = ci_legs.trusted_tools(root, "origin/main")
    assert tools != root / "scripts"
    assert [(tools / name).read_text() for name in ci_legs.HELPERS] == [f'# main {name} "--failed" "--flaky"\n' for name in ci_legs.HELPERS]


def test_ci_runs_the_branch_helpers_when_main_lacks_one_of_them(tmp_path):
    root = tmp_path / "repo"
    (root / "scripts").mkdir(parents=True)
    ident = git_repo(root)
    (root / "scripts" / "ci_junit_summary.py").write_text("# main summary\n")
    subprocess.run([*ident, "add", "-A"], check=True)
    subprocess.run([*ident, "commit", "-qm", "main"], check=True)
    subprocess.run([*ident, "update-ref", "refs/remotes/origin/main", "HEAD"], check=True)
    assert ci_legs.trusted_tools(root, "origin/main") == root / "scripts"
    assert ci_legs.trusted_tools(root, "origin/nowhere") == root / "scripts"


FACTS = """
import json, os, shutil, subprocess, sys
from pathlib import Path

facts = {
    "cwd": os.getcwd(),
    "home": os.environ["HOME"],
    "nvidia": shutil.which("nvidia-smi"),
    "hello": shutil.which("hello"),
    "head": subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip(),
    "tracked": Path("tracked.txt").exists(),
    "untracked": Path("untracked.txt").exists(),
    "ci": os.environ.get("CI"),
    "bindirs": [p for p in os.environ["PATH"].split(os.pathsep) if "fresh-bin-" in p],
}
Path(sys.argv[1]).write_text(json.dumps(facts))
"""
NEEDS_IGNORED = "from pathlib import Path\nraise SystemExit(0 if Path('.state/only-here.txt').exists() else 1)\n"


def source_repo(tmp_path: Path) -> tuple[Path, str]:
    source = tmp_path / "source"
    source.mkdir()
    ident = git_repo(source)
    (source / ".gitignore").write_text(".state/\n")
    (source / "tracked.txt").write_text("in git\n")
    subprocess.run([*ident, "add", "-A"], check=True)
    subprocess.run([*ident, "commit", "-qm", "one"], check=True)
    (source / "untracked.txt").write_text("not in git\n")
    (source / ".state").mkdir()
    (source / ".state" / "only-here.txt").write_text("a file this machine has and git does not\n")
    return source, subprocess.run([*ident, "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()


def run_fresh(source: Path, tmp_path: Path, legs: list, keep: bool) -> subprocess.CompletedProcess:
    fakebin = tmp_path / "fakebin"
    fakebin.mkdir(exist_ok=True)
    for name in ("nvidia-smi", "hello"):
        (fakebin / name).write_text("#!/bin/sh\necho hi\n")
        (fakebin / name).chmod(0o755)
    code = (
        "import sys, pathlib, ci_legs\n"
        "table = tuple(eval(sys.argv[2], vars(ci_legs)))\n"
        "sys.exit(ci_legs.run_fresh('local', 'main', table, pathlib.Path(sys.argv[1]), {}, sys.argv[3] == 'keep'))\n"
    )
    env = {**os.environ, "PYTHONPATH": str(ROOT / "scripts"), "PATH": f"{fakebin}{os.pathsep}{os.environ['PATH']}"}
    return subprocess.run([sys.executable, "-c", code, str(source), repr(legs), "keep" if keep else "drop"], cwd=source,
                          capture_output=True, text=True, env=env, check=False, timeout=120)  # fmt: skip


def table_of(facts_file: Path, extra: list) -> list:
    return [ci_legs.Leg("facts", py(FACTS) + (str(facts_file),), jobs=("local",), env=()), *extra]


def test_a_fresh_clone_holds_the_commit_only_with_its_own_home_and_no_nvidia_tools(tmp_path):
    source, sha = source_repo(tmp_path)
    facts_file = tmp_path / "facts.json"
    done = run_fresh(source, tmp_path, table_of(facts_file, []), keep=False)
    assert done.returncode == 0, done.stdout + done.stderr
    facts = __import__("json").loads(facts_file.read_text())
    assert facts["head"] == sha and facts["tracked"] and not facts["untracked"]
    assert facts["cwd"] != str(source) and facts["cwd"].startswith(str(source / ".state" / "tmp"))
    assert facts["home"] == facts["cwd"] + "/.state/home", "HOME is inside the clone, in its ignored .state"
    assert facts["nvidia"] is None and facts["hello"] is not None, "nvidia-* is gone from PATH, other tools stay"
    assert facts["ci"] == "true" and facts["bindirs"], "the PATH copy of a directory holds the other tools"
    assert not any(facts["cwd"].startswith(d) for d in facts["bindirs"]) and not any(d.startswith(facts["cwd"]) for d in facts["bindirs"]), "the helper bin directory is outside the clone"
    assert "uncommitted changes are not in the clone" in done.stdout
    assert list((source / ".state" / "tmp").iterdir()) == [], "the clone and the helper directory are removed"
    assert (source / "untracked.txt").exists(), "the source is untouched"


def test_a_check_that_passes_only_because_of_a_file_git_does_not_have_fails_in_the_fresh_clone(tmp_path):
    source, _ = source_repo(tmp_path)
    needs = ci_legs.Leg("needs-ignored-file", py(NEEDS_IGNORED), jobs=("local",), env=())
    here = subprocess.run([sys.executable, "-c", NEEDS_IGNORED], cwd=source, check=False)
    assert here.returncode == 0, "it passes in the working tree"
    done = run_fresh(source, tmp_path, [needs], keep=False)
    assert done.returncode == 1 and "leg needs-ignored-file FAILED" in done.stdout


def test_keep_clone_leaves_the_clone_for_reading(tmp_path):
    source, _ = source_repo(tmp_path)
    done = run_fresh(source, tmp_path, table_of(tmp_path / "facts.json", []), keep=True)
    assert done.returncode == 0
    assert len(list((source / ".state" / "tmp").glob("fresh-clone-*"))) == 1


# What main's ci_junit_summary.py was before ci_legs.py: no --failed, and any argument is a junit file whose
# problems it reports as an ::error line with exit status 0.
OLD_HELPER = """
import sys
print("::error title=pytest%3A no usable junit.xml::file missing")
"""


def old_helper_dir(tmp_path: Path) -> Path:
    tools = tmp_path / "oldtools"
    tools.mkdir()
    (tools / "ci_junit_summary.py").write_text(OLD_HELPER)
    return tools


def test_the_old_helper_on_main_is_not_taken_for_a_list_of_test_ids(tmp_path):
    root = project(tmp_path, ALWAYS_FAILS)
    done, _ = run_rerun_with(root, {}, old_helper_dir(tmp_path))
    assert done.returncode == 1
    assert "predates ci_legs (no --failed)" in done.stdout and "rerunning" not in done.stdout
    assert not (root / "junit-rerun.xml").exists(), "no pytest ran with the helper's line as a test id"


def test_ci_uses_the_branch_helpers_while_main_has_the_old_ones(tmp_path):
    root = tmp_path / "repo"
    (root / "scripts").mkdir(parents=True)
    ident = git_repo(root)
    for name in ci_legs.HELPERS:
        (root / "scripts" / name).write_text(OLD_HELPER if name == "ci_junit_summary.py" else "# old annotations\n")
    subprocess.run([*ident, "add", "-A"], check=True)
    subprocess.run([*ident, "commit", "-qm", "main"], check=True)
    subprocess.run([*ident, "update-ref", "refs/remotes/origin/main", "HEAD"], check=True)
    assert ci_legs.trusted_tools(root, "origin/main") == root / "scripts"


def test_a_helper_that_names_no_failed_test_never_leads_to_a_rerun_of_everything(tmp_path):
    root = project(tmp_path, ALWAYS_FAILS)
    tools = tmp_path / "emptytools"
    tools.mkdir()
    (tools / "ci_junit_summary.py").write_text("")  # exit 0, no output
    done, output = run_rerun_with(root, {}, tools)
    assert done.returncode == 1
    assert "helper named no failed test" in done.stdout
    assert not (root / "junit-rerun.xml").exists() and output == "failed=pytest\n"


STALE_JUNIT = """<?xml version="1.0" encoding="utf-8"?>
<testsuites><testsuite name="pytest" tests="1" failures="1" errors="0" skipped="0">
<testcase classname="test_old" name="test_from_an_earlier_run" file="test_old.py"><failure message="old">x</failure></testcase>
</testsuite></testsuites>"""


def test_a_junit_file_of_an_earlier_run_is_not_read_as_this_runs_failures(tmp_path):
    # A pytest run that exits 1 without writing its junit file (killed before the write) must not
    # make the leg rerun the failures of the previous run.
    (tmp_path / "junit.xml").write_text(STALE_JUNIT)
    (tmp_path / "junit-rerun.xml").write_text(STALE_JUNIT)
    again = py(f"open({str(tmp_path / 'rerun-ran')!r}, 'w')")
    item = ci_legs.Leg("pytest", py("raise SystemExit(1)"), env=(), rerun=again, junit="junit.xml")
    done = run_legs([item], ["pytest"], tmp_path, {})
    assert done.returncode == 1
    assert "not rerun" in done.stdout and "cannot be named" in done.stdout
    assert not (tmp_path / "rerun-ran").exists(), "the stale failure list was used for a rerun"


def test_in_a_fresh_clone_the_collect_leg_runs_the_clones_own_ci_legs(tmp_path):
    source, _ = source_repo(tmp_path)
    (source / "scripts").mkdir()
    (source / "scripts" / "ci_legs.py").write_text("# the committed copy\n")
    ident = git_repo_at(source)
    subprocess.run([*ident, "add", "-A"], check=True)
    subprocess.run([*ident, "commit", "-qm", "two"], check=True)
    seen = tmp_path / "seen"
    item = ci_legs.Leg("tool", (sys.executable, "-c", f"import sys; open({str(seen)!r}, 'w').write(sys.argv[1])", "{self}"), jobs=("local",), env=())
    done = run_fresh(source, tmp_path, [item], keep=True)
    assert done.returncode == 0, done.stdout
    clone = next((source / ".state" / "tmp").glob("fresh-clone-*"))
    assert seen.read_text() == str(clone / "scripts" / "ci_legs.py")


def git_repo_at(root: Path) -> list[str]:
    return ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.com"]


def test_the_uv_sync_legs_time_out_after_the_ten_minutes_the_workflow_step_had():
    syncs = [leg for leg in ci_legs.LEGS if leg.argv[:2] == ("uv", "sync")]
    assert [leg.name for leg in syncs] == ["base-env", "venv"]
    assert all(leg.timeout == 600 for leg in syncs)


def test_a_failure_that_becomes_a_skip_on_rerun_fails_with_did_not_pass_all(tmp_path):
    # CI-LEGS-RERUN-MESSAGE-1213: a test that fails first and skips on rerun must fail the leg with 'did not pass all'.
    marker = tmp_path / "skip_on_rerun"
    body = (
        "from pathlib import Path\n"
        "import pytest\n"
        "def test_turns_into_skip():\n"
        f"    m = Path({str(marker)!r})\n"
        "    if m.exists():\n"
        "        pytest.skip('skipped on rerun')\n"
        "    m.write_text('1')\n"
        "    assert False, 'first run fails'\n"
    )
    root = project(tmp_path, body)
    done, _ = run_rerun_with(root, {}, ROOT / "scripts")
    assert done.returncode == 1, done.stdout + done.stderr
    assert "did not pass all 1 failed tests" in done.stdout, done.stdout


def test_eslint_cache_uses_content_strategy_for_ci_checkout_resilience():
    pkg = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))
    lint_cmd = pkg["scripts"]["lint"]
    if "--cache" in lint_cmd:
        assert "--cache-strategy content" in lint_cmd, (
            "eslint --cache without --cache-strategy content has 0% hit rate after actions/checkout resets mtimes"
        )


def test_frontend_ci_cache_hashes_lock_and_all_build_configs():
    fe_steps = workflow_jobs()["frontend"]["steps"]
    cache_steps = [
        s for s in fe_steps if str(s.get("uses", "")).startswith("actions/cache@")
    ]
    assert cache_steps, "frontend job must cache .next/cache and .eslintcache"
    key = cache_steps[0]["with"]["key"]
    for cfg in (
        "bun.lock",
        "package.json",
        "eslint.config.mjs",
        "next.config.ts",
        "tsconfig.json",
        "tsconfig.test.json",
    ):
        assert cfg in key, f"frontend cache key missing {cfg}"


def test_test_isolated_respects_cpu_affinity_under_taskset():
    import shutil

    if not shutil.which("taskset") or not shutil.which("bun"):
        pytest.skip("requires taskset and bun")
    if hasattr(os, "sched_getaffinity") and len(os.sched_getaffinity(0)) < 4:
        pytest.skip("requires at least 4 available CPUs")
    env = {k: v for k, v in os.environ.items() if k != "LEVI_TEST_JOBS"}
    r = subprocess.run(
        ["taskset", "-c", "0-3", "bun", "run", "scripts/test-isolated.ts", "voice-run.test.ts"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert r.returncode == 0, r.stdout + r.stderr
    assert "3 at a time" in r.stdout, r.stdout
