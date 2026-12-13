# scripts/ci_legs.py: the checks of CI are one table, run by the workflow's jobs and by the merge tier.
# The workflow keeps checkout, setup and artifact steps; every job calls `ci_legs.py run <job>`, and a
# job whose legs were not all run fails (a leg that silently did not run reported green).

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
    # Steps that prepare the runner or report on it; everything else belongs in the table.
    allowed = ("scripts/ci_install_ffmpeg.sh", "python3 scripts/ci_junit_summary.py ")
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
    step = legs_step(workflow_jobs()["python"])["run"]
    done = subprocess.run(["bash", "-e", "-c", step], cwd=repo, capture_output=True, text=True, check=False)
    assert done.returncode != 0 and "BRANCH COPY" not in done.stdout


def test_leg_names_are_unique_and_every_job_has_legs():
    names = [leg.name for leg in ci_legs.LEGS]
    assert len(names) == len(set(names)), names
    assert all(ci_legs.legs_of(job) for job in ci_legs.jobs())


def test_the_python_legs_share_one_environment_and_the_frontend_has_its_own():
    for leg in ci_legs.LEGS:
        assert leg.env == (ci_legs.FRONTEND_ENV if leg.job == ci_legs.FRONTEND else ci_legs.PYTHON_ENV), leg.name


def run_legs(legs: list, expected: list[str], tmp_path: Path, extra_env: dict):
    # ci_legs.run_legs in its own process, as CI runs it.
    code = (
        "import sys, pathlib, ci_legs\n"
        "legs = eval(sys.argv[1], vars(ci_legs))\n"
        "sys.exit(ci_legs.run_legs(legs, eval(sys.argv[2]), pathlib.Path(sys.argv[3])))\n"
    )
    env = {**os.environ, "PYTHONPATH": str(ROOT / "scripts"), **extra_env}
    return subprocess.run([sys.executable, "-c", code, repr(legs), repr(expected), str(tmp_path)],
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
        done = ci_legs.resolve(item, ROOT, "origin/main", "bun", "j.xml", "bt")
        text = " ".join(done.argv) + " ".join(v for _, v in done.env)
        assert "{" not in text.replace("${{", ""), (item.name, text)


def test_list_prints_the_table(tmp_path):
    done = subprocess.run([sys.executable, "-I", str(SCRIPT), "list", "frontend"], capture_output=True, text=True, check=False)
    assert done.returncode == 0 and "validate" in done.stdout and "ruff" not in done.stdout
