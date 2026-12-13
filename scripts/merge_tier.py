#!/usr/bin/env python3
"""The merge tier: every command CI runs plus the local-only checks, each one recorded as EI evidence.

    python3 scripts/merge_tier.py                  # every leg, then `ewk check --require` all of them
    python3 scripts/merge_tier.py --only ruff,docs # some legs (the check still names only these)
    python3 scripts/merge_tier.py --list           # the legs and the CI command each one mirrors

It runs on a clean worktree (nothing modified or untracked; `--allow-dirty` runs anyway, and that
run proves nothing about HEAD) and never in the main checkout of the maintainer's workspace or of
linked worktrees (the product checkout: its .state, .venv, node_modules and .next are live). Each run writes a new evidence file,
.state/ewk/merge-tier/<UTC time>-<commit>.json, with each leg's full output next to it in
<same name>/<leg>.log. Each leg runs through the vendored EI `ewk.py run`, which binds the result to
the commit and the working tree, and `ewk.py check` then requires every leg PASS and not stale.

The legs follow CI's three jobs (.github/workflows/test.yml): python-base runs in .venv-base (synced
without extras), python in .venv (synced with the agent extra), frontend with the project's Bun.
CI's job settings apply (LEVI_TEST_TIME_SCALE=2, no GPU, LEVI_DROID_SAMPLE=off,
NEXT_TELEMETRY_DISABLED=1) plus a workspace and TMPDIR under .state. Legs run under `nice -n 19`, on
the CPUs in LEVI_MERGE_CPUS (default 0-3) when taskset exists. tests/test_merge_tier.py checks that
every CI command is named, word for word, by a leg's `ci` text (the pytest legs' own --basetemp and
--junitxml paths differ from CI's). A leg stops with the tier: interrupted, it ends its process
group. Not mirrored: the runner's own machine (a fresh
clone, its PATH without nvidia-smi, Ubuntu's packages); the maintainer's lab/levi-hub/ci_mirror.sh
runs CI's Python legs that way when a difference of machine is suspected.

In the maintainer's workspace (a lab/levi-hub next to the main checkout) the tier also runs the push
guard on this branch (`deploy_push.sh guard`, the same check a push makes; it reads the remote main,
so it needs the network and the deploy key), passing on a person's --allow-github-dir SHA and
--allow-path P --for SHA; before every leg it runs the passive probes lab/levi-hub/arm_guard.py and
robot_activity.py, read as lab/AGENTS.md R12 does (robot_activity exit 3, recent activity, does not
stop a check; LEVI_MERGE_PREFLIGHT replaces the command, empty skips it; a refusal ends the tier with
exit code 3); and it keeps uv and Bun caches in lab/cache unless UV_CACHE_DIR / BUN_INSTALL_CACHE_DIR
are set, with uv's Python downloads off (UV_PYTHON_DOWNLOADS=never). Standard library only.
"""

from __future__ import annotations

import argparse
import os
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EWK = ROOT / ".claude" / "skills" / "engineering-workflow" / "scripts" / "ewk.py"
EVIDENCE_DIR = ROOT / ".state" / "ewk" / "merge-tier"
UV = ("uv", "run", "--no-sync")
CI_ENV = {
    "LEVI_TEST_TIME_SCALE": "2",
    "CUDA_VISIBLE_DEVICES": "",
    "LEVI_DROID_SAMPLE": "off",
    "NEXT_TELEMETRY_DISABLED": "1",
}


# The base's copy of the norms check when the base has one: a branch cannot loosen the rules it is checked by.
NORMS = (
    "if git cat-file -e {base}:scripts/check_norms.py; then mkdir -p .state/tmp; "
    "git show {base}:scripts/check_norms.py > .state/tmp/check_norms.py; "
    "uv run --no-sync python -I .state/tmp/check_norms.py --base {base}; "
    "else uv run --no-sync python -I scripts/check_norms.py --base {base}; fi"
)


@dataclass(frozen=True)
class Leg:
    id: str
    argv: tuple[str, ...]
    ci: tuple[
        str, ...
    ] = ()  # the CI commands this leg runs, word for word; () if local only
    base_env: bool = (
        False  # UV_PROJECT_ENVIRONMENT=.venv-base (CI's job without extras)
    )
    timeout: int = 900
    no_extras_tests: bool = (
        False  # append the test files `no_extras_check.py tests` lists
    )


def git(*args: str) -> str:
    out = subprocess.run(
        ["git", "-C", str(ROOT), *args], capture_output=True, text=True, check=False
    )
    return out.stdout.strip() if out.returncode == 0 else ""


def main_checkout() -> Path | None:
    common = git("rev-parse", "--path-format=absolute", "--git-common-dir")
    return Path(common).parent if common else None


def hub() -> Path | None:
    top = main_checkout()
    found = top / "lab" / "levi-hub" if top else None
    return found if found and (found / "deploy_push.sh").is_file() else None


def legs(base: str, bun: str, run_dir: Path, allow: tuple[str, ...] = ()) -> list[Leg]:
    """allow: the guard's own allowance arguments, as a person gave them."""
    ewk = str(EWK.relative_to(ROOT))
    found = []
    branch = git("rev-parse", "--abbrev-ref", "HEAD")
    if hub():
        guard = ("bash", str(hub() / "deploy_push.sh"), "guard", branch, *allow)
        found.append(Leg("push-guard", guard))
    found += [
        # python-base: CI's job without extras
        Leg("base-env", ("uv", "sync", "--locked", "--group", "dev"),
            ci=("uv sync --locked --group dev",), base_env=True, timeout=1200),
        Leg("contracts", (*UV, "levi", "dev", "check-contracts", "--base", base),
            ci=("uv run --no-sync levi dev check-contracts --base origin/main",), base_env=True),
        Leg("ruff", (*UV, "ruff", "check", "."), ci=("uv run --no-sync ruff check .",), base_env=True),
        Leg("ewk-guard", ("python3", ewk, "guard", "--base", base),
            ci=(f"python3 {ewk} guard --base origin/main",)),
        Leg("norms", ("bash", "-eo", "pipefail", "-c", NORMS.format(base=base)),
            ci=(NORMS.format(base="origin/main"),), base_env=True),
        Leg("skills", ("python3", "scripts/check_skills.py"), ci=("python3 scripts/check_skills.py",)),
        Leg("no-extras-imports", (*UV, "python", "scripts/no_extras_check.py", "imports"),
            ci=("uv run --no-sync python scripts/no_extras_check.py imports",), base_env=True),
        Leg("collect", (*UV, "pytest", "--collect-only", "-q"),
            ci=("uv run --no-sync pytest --collect-only -q",), base_env=True),
        Leg("no-extras-pytest",
            (*UV, "pytest", "-p", "no:cacheprovider", "--basetemp=.state/tmp/merge/pt-base", "-rfE"),
            ci=("files=$(python3 scripts/no_extras_check.py tests)",
                ("uv run --no-sync pytest $files --basetemp=.state/tmp/build/pytest "
                 "--junitxml=.state/tmp/build/junit.xml -rfE")),
            base_env=True, timeout=1800, no_extras_tests=True),
        # python: CI's full job with the agent extra and the research group (RI)
        Leg("venv", ("uv", "sync", "--locked", "--group", "dev", "--group", "research", "--extra", "agent"),
            ci=("uv sync --locked --group dev --group research --extra agent",), timeout=1200),
        Leg("research-import", (*UV, "python", "-c", "import ri"),
            ci=('uv run --no-sync python -c "import ri"',)),
        Leg("pytest",
            (*UV, "pytest", "-n", "4", "--dist", "loadfile", "-p", "no:cacheprovider",
             "--basetemp=.state/tmp/merge/pt", f"--junitxml={run_dir / 'junit.xml'}",
             "--durations=25", "-rfE"),
            ci=(("uv run --no-sync pytest -n 4 --dist loadfile --basetemp=.state/tmp/build/pytest "
                 "--junitxml=.state/tmp/build/junit.xml --durations=25 -rfE"),),
            timeout=3600),
        Leg("docs", (*UV, "levi", "docs", "check")),
        # frontend
        Leg("bun-install", (bun, "install", "--frozen-lockfile"), ci=("bun install --frozen-lockfile",)),
        Leg("validate", (bun, "run", "validate"), ci=("bun run validate",), timeout=1800),
        Leg("build", (bun, "run", "build"), ci=("bun run build",), timeout=1800),
    ]  # fmt: skip
    return found


def find_bun() -> str:
    named = os.environ.get("LEVI_TEST_BUN")
    if named:
        return named
    # The project's own Bun (levi.bootstrap installs it as .runtime/bun-<os>-<arch>/bun); a worktree has
    # none, so the main checkout's is the next place.
    for top in (ROOT, main_checkout()):
        shipped = sorted(top.glob(".runtime/bun-*/bun")) if top else []
        if shipped:
            return str(shipped[0])
    return shutil.which("bun") or "bun"


def environment(base_env: bool, bun: str) -> dict[str, str]:
    env = dict(os.environ)
    tmp = ROOT / ".state" / "tmp" / "merge"
    tmp.mkdir(parents=True, exist_ok=True)
    env.update(
        CI_ENV, LEVI_WORKSPACE=str(ROOT / ".state"), TMPDIR=str(tmp), LEVI_TEST_BUN=bun
    )
    top = main_checkout()
    cache = top / "lab" / "cache" if top else None
    if (
        cache and cache.is_dir()
    ):  # the maintainer's workspace keeps no cache under ~/.cache
        env.setdefault("UV_CACHE_DIR", str(cache / "uv"))
        env.setdefault("BUN_INSTALL_CACHE_DIR", str(cache / "bun"))
        env.setdefault("UV_PYTHON_DOWNLOADS", "never")
    if os.sep in bun:
        env["PATH"] = str(Path(bun).parent) + os.pathsep + env.get("PATH", "")
    if base_env:
        env["UV_PROJECT_ENVIRONMENT"] = str(ROOT / ".venv-base")
    else:
        env.pop("UV_PROJECT_ENVIRONMENT", None)
    return env


def preflight() -> str:
    if "LEVI_MERGE_PREFLIGHT" in os.environ:
        return os.environ["LEVI_MERGE_PREFLIGHT"]
    found = hub()
    if not found:
        return ""
    arm, activity = found / "arm_guard.py", found / "robot_activity.py"
    checks = []
    if arm.is_file():
        checks.append(shlex.join(["python3", str(arm)]))
    if activity.is_file():  # exit 3 (recent activity, not in use) does not stop a check
        run = shlex.join(["python3", str(activity)])
        checks.append(f'{{ {run}; rc=$?; [ "$rc" -eq 0 ] || [ "$rc" -eq 3 ]; }}')
    return " && ".join(checks)


def low_priority(argv: list[str]) -> list[str]:
    cpus = os.environ.get("LEVI_MERGE_CPUS", "0-3")
    prefix = ["nice", "-n", "19"] if shutil.which("nice") else []
    if cpus and shutil.which("taskset"):
        prefix += ["taskset", "-c", cpus]
    return prefix + argv


def orphaned(parent: int, child: subprocess.Popen) -> None:
    """End the leg once the process that started it is gone: ewk starts a leg in a new session and
    stops it only on its own timeout, so an interrupted tier left the leg running (review
    2026-12-12: pytest's workers went on after the tier was stopped)."""
    while os.getppid() == parent:
        time.sleep(0.2)
    # In ewk's new session the group is this leg and nothing else.
    if os.getpgrp() == os.getpid():
        os.killpg(os.getpgrp(), signal.SIGTERM)
    child.terminate()


def tee(log: str, argv: list[str]) -> int:
    """Run argv, copying its output to log and to stdout (where ewk keeps only the end of it)."""
    parent = os.getppid()
    with open(log, "wb") as out:
        try:
            child = subprocess.Popen(
                argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT
            )
        # A missing program is BLOCKED (127), not a failure of the code.
        except OSError as e:
            line = f"merge_tier: cannot run {argv[0]}: {e}\n".encode()
            out.write(line)
            sys.stdout.buffer.write(line)
            return 127
        threading.Thread(target=orphaned, args=(parent, child), daemon=True).start()
        with child:
            assert child.stdout is not None
            for line in child.stdout:
                out.write(line)
                sys.stdout.buffer.write(line)
                sys.stdout.flush()
            return child.wait()


class PreflightRefused(Exception):
    """The passive probes said not now: nothing after it runs, and the tier exits 3."""


def run_leg(leg: Leg, bun: str, evidence: Path, run_dir: Path) -> int:
    env = environment(leg.base_env, bun)
    print(f"== {leg.id}: {' '.join(leg.argv)}", flush=True)
    check = preflight()
    if (
        check
        and subprocess.run(check, shell=True, cwd=ROOT, check=False).returncode != 0
    ):
        raise PreflightRefused(f"before {leg.id}: {check}")
    argv = list(leg.argv)
    if leg.no_extras_tests:
        listed = subprocess.run(["python3", "scripts/no_extras_check.py", "tests"], cwd=ROOT, env=env,
                                capture_output=True, text=True, check=False)  # fmt: skip
        if listed.returncode != 0 or not listed.stdout.split():
            print(f"merge_tier: no_extras_check.py tests listed nothing (rc {listed.returncode}): "
                  f"{listed.stderr.strip()[-400:]}", file=sys.stderr)  # fmt: skip
            return 1
        argv += listed.stdout.split()
    log = run_dir / f"{leg.id}.log"
    cmd = ["python3", str(EWK), "run", "--evidence", str(evidence), "--id", leg.id, "--repo", str(ROOT),
           "--timeout", str(leg.timeout), "--",
           *low_priority([sys.executable, str(Path(__file__).resolve()), "--tee", str(log), "--", *argv])]  # fmt: skip
    rc = subprocess.run(cmd, cwd=ROOT, env=env, check=False).returncode
    if rc != 0:
        print(f"   full output: {log.relative_to(ROOT)}", flush=True)
    return rc


def refusal(allow_dirty: bool) -> str:
    top = main_checkout()
    if not top:
        return f"{ROOT} is not a git checkout git can read"
    if top.resolve() == ROOT.resolve():
        if hub():
            return f"{ROOT} is the maintainer's main checkout (lab/levi-hub is next to it); run the tier in a worktree"
        linked = git("worktree", "list", "--porcelain").count("\nworktree ")
        if linked:
            return f"{ROOT} is the main checkout of {linked} linked worktree(s); run the tier in a worktree"
    if not allow_dirty:
        status = subprocess.run(["git", "-C", str(ROOT), "status", "--porcelain", "--untracked-files=all"],
                                capture_output=True, text=True, check=False)  # fmt: skip
        if status.returncode != 0:
            return f"git status failed, so the tree cannot be shown clean: {status.stderr.strip()[:400]}"
        dirty = status.stdout.strip()
        if dirty:
            return f"the worktree has changes, so a green tier would not be HEAD's:\n{dirty[:800]}\n(--allow-dirty runs anyway)"
    return ""


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["--tee"]:
        return tee(argv[1], argv[3:])
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--base", default="origin/main")
    ap.add_argument("--only", default="", help="comma-separated leg ids")
    ap.add_argument("--list", action="store_true")
    ap.add_argument(
        "--keep-going",
        action="store_true",
        help="run the remaining legs after a failure",
    )
    ap.add_argument(
        "--allow-dirty",
        action="store_true",
        help="run with uncommitted or untracked files",
    )
    ap.add_argument(
        "--allow-github-dir",
        metavar="SHA",
        action="append",
        default=[],
        help="passed to the push guard: a person allowed .github/ changes up to SHA",
    )
    ap.add_argument(
        "--allow-path",
        metavar="PATH",
        action="append",
        default=[],
        help="passed to the push guard with the --for that follows it",
    )
    ap.add_argument("--for", dest="allow_for", metavar="SHA", action="append", default=[])  # fmt: skip
    a = ap.parse_args(argv)
    if len(a.allow_path) != len(a.allow_for):
        ap.error("each --allow-path needs its own --for <sha>")
    allow = tuple(
        x for sha in a.allow_github_dir for x in ("--allow-github-dir", sha)
    ) + tuple(
        x
        for path, sha in zip(a.allow_path, a.allow_for)
        for x in ("--allow-path", path, "--for", sha)
    )
    bun = find_bun()
    sha = git("rev-parse", "--short=12", "HEAD") or "nohead"
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    evidence = EVIDENCE_DIR / f"{stamp}-{sha}.json"
    n = 1
    while (
        evidence.exists() or evidence.with_suffix("").exists()
    ):  # two runs within one second
        n += 1
        evidence = EVIDENCE_DIR / f"{stamp}-{sha}-{n}.json"
    run_dir = evidence.with_suffix("")
    all_legs = legs(a.base, bun, run_dir, allow)
    if a.list:
        for leg in all_legs:
            mirrors = f"[CI: {' ; '.join(leg.ci)}]" if leg.ci else "[local]"
            print(f"{leg.id:18} {' '.join(leg.argv)}   {mirrors}")
        return 0
    wanted = [x for x in a.only.split(",") if x]
    unknown = sorted(set(wanted) - {leg.id for leg in all_legs})
    if unknown:
        ap.error(f"unknown leg(s): {', '.join(unknown)}")
    why = refusal(a.allow_dirty)
    if why:
        print(f"merge_tier: refused: {why}", file=sys.stderr)
        return 2
    chosen = [leg for leg in all_legs if not wanted or leg.id in wanted]
    run_dir.mkdir(parents=True, exist_ok=True)
    failed, refused = [], False
    for leg in chosen:
        try:
            rc = run_leg(leg, bun, evidence, run_dir)
        except PreflightRefused as e:
            print(f"merge_tier: the preflight refused {e}", file=sys.stderr)
            failed.append(leg.id)
            refused = True
            break
        if rc != 0:
            failed.append(leg.id)
            if not a.keep_going:
                break
    check = subprocess.run(
        ["python3", str(EWK), "check", "--evidence", str(evidence), "--repo", str(ROOT),
         "--require", ",".join(leg.id for leg in chosen)],
        cwd=ROOT, check=False,
    )  # fmt: skip
    print(
        f"merge_tier: {len(chosen) - len(failed)} of {len(chosen)} leg(s) passed"
        + (f"; failed: {', '.join(failed)}" if failed else "")
        + ("; the preflight refused, nothing after it ran" if refused else "")
        + ("; --allow-dirty: not evidence for HEAD" if a.allow_dirty else "")
        + f"; evidence {evidence.relative_to(ROOT)}"
    )
    return 3 if refused else 1 if failed or check.returncode else 0


if __name__ == "__main__":
    sys.exit(main())
