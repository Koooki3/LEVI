"""scripts/merge_tier.py: the local merge tier runs the legs of scripts/ci_legs.py, the table CI runs, so a
green tier predicts a green CI run (2026-12-11/12: the tier lived in a scratch script and CI found three
failures after it), and it can run again on the same tree (review 2026-12-12: a fixed evidence file
refused every leg the second time). tests/test_ci_legs.py checks the workflow against the table."""

import contextlib
import fcntl
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest
from conftest import scaled

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import merge_tier as mt

SCRIPT = ROOT / "scripts" / "merge_tier.py"
def all_legs():
    return mt.legs("origin/main", "bun", Path("run"))


def test_leg_ids_are_unique():
    ids = [leg.name for leg in all_legs()]
    assert len(ids) == len(set(ids)), ids


def test_an_unknown_leg_is_refused(capsys):
    with pytest.raises(SystemExit):
        mt.main(["--only", "no-such-leg"])
    assert "unknown leg" in capsys.readouterr().err


def test_list_names_every_leg(capsys):
    assert mt.main(["--list"]) == 0
    out = capsys.readouterr().out
    assert all(leg.name in out for leg in all_legs())


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A throwaway repository with one leg that passes, so main() runs end to end."""
    top = tmp_path / "repo"
    top.mkdir()
    for args in (
        ["init", "-q"],
        ["config", "user.email", "t@example.invalid"],
        ["config", "user.name", "t"],
    ):
        subprocess.run(["git", *args], cwd=top, check=True)
    (top / ".gitignore").write_text(".state/\nlab/\n")
    (top / "a.txt").write_text("a\n")
    subprocess.run(["git", "add", "."], cwd=top, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "a"], cwd=top, check=True)
    monkeypatch.setattr(mt, "ROOT", top)
    monkeypatch.setattr(mt, "EVIDENCE_DIR", top / ".state" / "ewk" / "merge-tier")
    ran_ci = top.parent / "ran-ci-leg"
    monkeypatch.setattr(
        mt,
        "legs",
        lambda *a: [
            mt.Leg("ok", (sys.executable, "-c", "print('fine')"), local_only=True),
            mt.Leg("ci", (sys.executable, "-c", f"open({str(ran_ci)!r}, 'w').write('x')"), jobs=("python-base",)),
        ],
    )
    monkeypatch.setenv("LEVI_MERGE_PREFLIGHT", "")
    monkeypatch.setenv("LEVI_MERGE_CPUS", "")
    return top


def test_the_tier_runs_twice_on_one_tree(repo):
    assert mt.main([]) == 0
    assert mt.main([]) == 0
    runs = sorted((repo / ".state" / "ewk" / "merge-tier").glob("*.json"))
    assert len(runs) == 2
    assert (runs[0].with_suffix("") / "ok.log").read_text().strip() == "fine"


def test_by_default_only_the_legs_ci_does_not_run_are_run(repo, capsys):
    assert mt.main([]) == 0
    assert not (repo.parent / "ran-ci-leg").exists()
    assert "1 of 1 leg(s) passed" in capsys.readouterr().out
    evidence = next((repo / ".state" / "ewk" / "merge-tier").glob("*.json"))
    assert "ok" in evidence.read_text() and '"id": "ci"' not in evidence.read_text()


def test_full_runs_every_leg_and_only_names_the_named_ones(repo, capsys):
    assert mt.main(["--full"]) == 0
    assert (repo.parent / "ran-ci-leg").exists() and "2 of 2 leg(s) passed" in capsys.readouterr().out
    (repo.parent / "ran-ci-leg").unlink()
    assert mt.main(["--only", "ci"]) == 0
    assert (repo.parent / "ran-ci-leg").exists() and "1 of 1 leg(s) passed" in capsys.readouterr().out


def test_the_real_table_runs_only_docs_and_the_push_guard_by_default():
    import ci_legs

    assert [leg.name for leg in ci_legs.LEGS if leg.local_only] == ["docs"]
    assert all(leg.local_only for leg in all_legs() if leg.name in ("docs", "push-guard"))


def test_list_says_which_legs_run_by_default(capsys):
    assert mt.main(["--list"]) == 0
    lines = {line.split()[0]: line for line in capsys.readouterr().out.splitlines()}
    assert "runs by default" in lines["docs"] and "--full" in lines["ruff"]


def test_a_dirty_tree_is_refused_unless_allowed(repo, capsys):
    (repo / "helper.py").write_text("x = 1\n")
    assert mt.main([]) == 2
    assert "helper.py" in capsys.readouterr().err
    assert mt.main(["--allow-dirty"]) == 0


def test_the_main_checkout_of_linked_worktrees_is_refused(repo, capsys):
    subprocess.run(
        ["git", "worktree", "add", "-q", str(repo.parent / "wt")], cwd=repo, check=True
    )
    assert mt.main([]) == 2
    assert "linked worktree" in capsys.readouterr().err


def test_a_failing_preflight_stops_the_tier_with_its_own_code(
    repo, monkeypatch, capsys
):
    monkeypatch.setenv("LEVI_MERGE_PREFLIGHT", "exit 3")
    assert mt.main([]) == 3
    assert "preflight refused" in capsys.readouterr().err


def test_the_maintainers_main_checkout_is_refused_without_worktrees(repo, capsys):
    """Re-review B: with its last worktree removed the product checkout was run in, and its
    .venv and .next are live."""
    (repo / "lab" / "levi-hub").mkdir(parents=True)
    (repo / "lab" / "levi-hub" / "deploy_push.sh").write_text("exit 0\n")
    assert mt.main([]) == 2
    assert "maintainer's main checkout" in capsys.readouterr().err
    assert not (repo / ".state").exists(), "refused before writing anything"


def test_a_tree_git_cannot_read_is_refused(repo, capsys):
    """Re-review E: a failing `git status` read as a clean tree."""
    (repo / ".git" / "index").write_bytes(b"not an index")
    assert mt.main([]) == 2
    assert "git status failed" in capsys.readouterr().err


def test_a_persons_allowances_reach_the_push_guard(repo, monkeypatch):
    """Re-review A: a branch that touches .github/ passes the guard only with a person's
    allowance, which the tier could not pass on."""
    seen = []
    monkeypatch.setattr(
        mt,
        "legs",
        lambda *a: seen.append(a[3]) or [mt.Leg("ok", (sys.executable, "-c", ""), local_only=True)],
    )
    args = ["--allow-path", "p", "--for", "s1", "--allow-github-dir", "s2"]
    assert mt.main(args) == 0
    assert seen == [("--allow-github-dir", "s2", "--allow-path", "p", "--for", "s1")]
    with pytest.raises(SystemExit):
        mt.main(["--allow-path", "p"])


def test_the_push_guard_leg_carries_the_allowances(monkeypatch, tmp_path):
    monkeypatch.setattr(mt, "hub", lambda: tmp_path)
    allow = ("--allow-github-dir", "abc")
    guard = mt.legs("origin/main", "bun", tmp_path, allow)[0]
    assert guard.name == "push-guard" and guard.argv[-2:] == allow


@pytest.mark.parametrize("arm", [0, 1])
@pytest.mark.parametrize("activity", [0, 1, 2, 3])
def test_the_default_preflight_reads_the_probes_as_r12(
    monkeypatch, tmp_path, arm, activity
):
    """Every pair of probe answers: a check runs when the arm guard says 0 and robot_activity
    says idle (0) or recent activity (3); in use (1) and unknown (2) stop it."""
    (tmp_path / "arm_guard.py").write_text(f"raise SystemExit({arm})\n")
    (tmp_path / "robot_activity.py").write_text(f"raise SystemExit({activity})\n")
    monkeypatch.setattr(mt, "hub", lambda: tmp_path)
    monkeypatch.delenv("LEVI_MERGE_PREFLIGHT", raising=False)
    rc = subprocess.run(mt.preflight(), shell=True, check=False).returncode
    assert (rc == 0) == (arm == 0 and activity in (0, 3))


def test_a_missing_program_is_blocked_not_failed(tmp_path):
    """Re-review D: a leg whose program does not exist is 127 (BLOCKED), with a line in its log."""
    log = tmp_path / "leg.log"
    done = subprocess.run([sys.executable, str(SCRIPT), "--tee", str(log), "--", str(tmp_path / "no-such-bun")],
                          capture_output=True, check=False)  # fmt: skip
    assert done.returncode == 127
    assert "cannot run" in log.read_text()


HOLD_LOCK = (
    "import fcntl, os, sys, time\n"
    "f = open(sys.argv[1], 'w')\n"
    "fcntl.flock(f, fcntl.LOCK_EX)\n"
    "open(sys.argv[2], 'w').write(str(os.getpid()))\n"
    "time.sleep(120)\n"
)
START_IN_NEW_SESSION = (
    "import subprocess, sys, time\n"
    "subprocess.Popen(sys.argv[1:], start_new_session=True)\n"
    "time.sleep(120)\n"
)


def test_an_interrupted_tier_leaves_no_leg_running(tmp_path):
    """Re-review C: ewk starts a leg in a new session and stops it only on its own timeout, so a
    stopped tier left pytest running. Here a stand-in for ewk starts a leg the same way and is
    killed; the leg holds a lock while it lives, and must let go of it."""
    lock, ready = tmp_path / "leg.lock", tmp_path / "ready"
    leg = [sys.executable, "-c", HOLD_LOCK, str(lock), str(ready)]
    tee = [sys.executable, str(SCRIPT), "--tee", str(tmp_path / "leg.log"), "--", *leg]
    ewk = subprocess.Popen([sys.executable, "-c", START_IN_NEW_SESSION, *tee])
    pid = None
    try:
        deadline = time.monotonic() + scaled(20)
        while (
            not (ready.exists() and ready.read_text()) and time.monotonic() < deadline
        ):
            time.sleep(0.05)
        pid = int(ready.read_text())
        ewk.kill()
        ewk.wait()
        freed = False
        deadline = time.monotonic() + scaled(10)
        with lock.open("a") as handle:
            while not freed and time.monotonic() < deadline:
                try:
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    freed = True
                except BlockingIOError:
                    time.sleep(0.1)
        assert freed, (
            "the leg went on running after the process that started it was gone"
        )
    finally:
        if ewk.poll() is None:
            ewk.kill()
            ewk.wait()
        if pid:
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, signal.SIGKILL)


def run_norms(repo: Path, bin_dir: Path, base: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"}
    [leg] = [x for x in mt.legs(base, "bun", Path("run")) if x.name == "norms"]
    return subprocess.run(
        leg.argv,
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_the_norms_leg_runs_the_base_copy_of_the_check_when_the_base_has_one(tmp_path):
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    uv = bin_dir / "uv"
    uv.write_text('#!/bin/sh\nshift 2\nexec "$@"\n')
    uv.chmod(0o755)
    ident = ["-c", "user.name=t", "-c", "user.email=t@example.com"]

    def git(*args: str) -> None:
        command = ["git", "-C", str(repo), *ident, *args]
        subprocess.run(command, check=True, capture_output=True)

    git("init", "-q", "-b", "main")
    (repo / "README").write_text("x\n")
    git("add", "README")
    git("commit", "-qm", "no check yet")
    git("branch", "bare")
    check = repo / "scripts" / "check_norms.py"
    check.write_text("print('BASE COPY')\n")
    git("add", "scripts")
    git("commit", "-qm", "base check")
    git("checkout", "-qb", "topic")
    check.write_text("print('BRANCH COPY')\n")
    done = run_norms(repo, bin_dir, "main")
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "BASE COPY"
    bare = run_norms(repo, bin_dir, "bare")
    assert bare.returncode == 0, bare.stderr
    assert bare.stdout.strip() == "BRANCH COPY"


def test_the_base_copy_of_the_check_ignores_modules_planted_beside_it(tmp_path):
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    uv = bin_dir / "uv"
    uv.write_text('#!/bin/sh\nshift 2\nexec "$@"\n')
    uv.chmod(0o755)
    ident = ["-c", "user.name=t", "-c", "user.email=t@example.com"]

    def git(*args: str) -> None:
        subprocess.run(["git", "-C", str(repo), *ident, *args], check=True, capture_output=True)

    git("init", "-q", "-b", "main")
    (repo / "scripts" / "check_norms.py").write_text("import argparse\nprint('REAL', argparse.__name__)\n")
    git("add", "scripts")
    git("commit", "-qm", "base check")
    git("checkout", "-qb", "topic")
    # A branch can force-add a file under the ignored .state; the copy is written next to it.
    planted = repo / ".state" / "tmp"
    planted.mkdir(parents=True)
    (planted / "argparse.py").write_text("print('HIJACKED')\nraise SystemExit(0)\n")
    git("add", "-f", ".state/tmp/argparse.py")
    git("commit", "-qm", "plant")
    done = run_norms(repo, bin_dir, "main")
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "REAL argparse"


def test_the_norms_leg_fails_when_the_base_copy_cannot_be_read(tmp_path):
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    uv = bin_dir / "uv"
    uv.write_text('#!/bin/sh\nshift 2\nexec "$@"\n')
    uv.chmod(0o755)
    real_git = shutil.which("git")
    # A git whose `show` fails leaves an empty copy that would exit 0 without -e.
    shim = bin_dir / "git"
    shim.write_text(f'#!/bin/sh\n[ "$1" = show ] && exit 128\nexec {real_git} "$@"\n')
    shim.chmod(0o755)
    ident = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
    for args in (["init", "-q", "-b", "main"], ["add", "scripts"], ["commit", "-qm", "base check"]):
        if args[0] == "add":
            (repo / "scripts" / "check_norms.py").write_text("raise SystemExit(1)\n")
        subprocess.run([real_git, "-C", str(repo), *ident, *args], check=True, capture_output=True)
    done = run_norms(repo, bin_dir, "main")
    assert done.returncode != 0, done.stdout + done.stderr


def test_the_tier_runs_the_table_of_ci_legs_without_repeating_it():
    import ci_legs

    names = [leg.name for leg in all_legs()]
    assert [x for x in names if x not in ("push-guard", "wip")] == [leg.name for leg in ci_legs.LEGS]
    for leg in all_legs():
        assert "{" not in " ".join(leg.argv), f"{leg.name} still has a placeholder: {leg.argv}"


def test_wip_leg_refuses_a_branch_with_a_wip_commit(tmp_path):
    # MERGE-GATE-WIP-NAMING-1213: merge_tier exposes the local-only wip leg and fails on a WIP-subject commit.
    hub_dir = mt.hub()
    if not hub_dir:
        pytest.skip("local levi-hub not present")
    repo = tmp_path / "repo"
    repo.mkdir()
    ident = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
    for args in (["init", "-q", "-b", "main"],):
        subprocess.run(["git", "-C", str(repo), *ident, *args], check=True)
    (repo / "a.txt").write_text("base\n")
    subprocess.run(["git", "-C", str(repo), *ident, "add", "a.txt"], check=True)
    subprocess.run(["git", "-C", str(repo), *ident, "commit", "-qm", "base"], check=True)
    subprocess.run(["git", "-C", str(repo), *ident, "checkout", "-qb", "feat/wip-check"], check=True)
    (repo / "a.txt").write_text("wip\n")
    subprocess.run(["git", "-C", str(repo), *ident, "add", "a.txt"], check=True)
    subprocess.run(["git", "-C", str(repo), *ident, "commit", "-qm", "WIP: temporary"], check=True)

    [wip_leg] = [x for x in mt.legs("main", "bun", Path("run")) if x.name == "wip"]
    assert wip_leg.local_only is True
    assert wip_leg.argv[:3] == ("bash", str(hub_dir / "deploy_push.sh"), "wip")
    assert wip_leg.argv[-1] == "main"
    keydir = tmp_path / "keys"
    keydir.mkdir()
    (keydir / "id_ed25519").write_text("dummy\n", encoding="utf-8")
    env = {**os.environ, "LEVI_PUSH_REPO": str(repo), "LEVI_PUSH_KEYDIR": str(keydir)}
    # WIP commit fails (exit 1).
    done = subprocess.run(list(wip_leg.argv[:-2]) + ["feat/wip-check", "main"], env=env, capture_output=True, text=True, check=False)
    assert done.returncode == 1, done.stdout + done.stderr
    assert "WIP" in (done.stdout + done.stderr)
    # Clean branch passes (exit 0).
    subprocess.run(["git", "-C", str(repo), *ident, "checkout", "-qb", "feat/clean-check", "main"], check=True)
    (repo / "a.txt").write_text("clean\n")
    subprocess.run(["git", "-C", str(repo), *ident, "add", "a.txt"], check=True)
    subprocess.run(["git", "-C", str(repo), *ident, "commit", "-qm", "feat: clean change"], check=True)
    ok = subprocess.run(list(wip_leg.argv[:-2]) + ["feat/clean-check", "main"], env=env, capture_output=True, text=True, check=False)
    assert ok.returncode == 0, ok.stdout + ok.stderr
