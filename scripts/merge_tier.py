#!/usr/bin/env python3
"""The merge tier: the checks CI does not run, and with --full the legs of scripts/ci_legs.py too, each one recorded as EI evidence.

    python3 scripts/merge_tier.py                  # the local-only legs (push guard, docs check), then `ewk check --require` them
    python3 scripts/merge_tier.py --full           # every leg, for when GitHub CI is unavailable
    python3 scripts/merge_tier.py --only ruff,docs # the named legs (the check still names only these)
    python3 scripts/merge_tier.py --list           # the legs, the CI job each one belongs to, and which run by default

The merge gate is a green GitHub CI run on the candidate sha (deploy_push.sh requires it to push main),
so the tier by default runs only what CI does not: the legs marked local_only in scripts/ci_legs.py and
the push guard. A branch's failure in a CI leg then shows up in CI, not here; --full runs CI's legs too.

It runs on a clean worktree (nothing modified or untracked; `--allow-dirty` runs anyway, and that
run proves nothing about HEAD) and never in the main checkout of the maintainer's workspace or of
linked worktrees (the product checkout: its .state, .venv, node_modules and .next are live). Each run writes a new evidence file,
.state/ewk/merge-tier/<UTC time>-<commit>.json, with each leg's full output next to it in
<same name>/<leg>.log. Each leg runs through the vendored EI `ewk.py run`, which binds the result to
the commit and the working tree, and `ewk.py check` then requires every leg that ran PASS and not stale.

The legs are scripts/ci_legs.py's table, the one CI runs (.github/workflows/test.yml calls
`ci_legs.py run <job>`): python-base runs in .venv-base (synced without extras), python in .venv
(synced with the agent extra), frontend with the project's Bun. Each leg's environment is the table's
(CI's job settings) plus a TMPDIR under .state; the pytest legs get their own --basetemp and
--junitxml paths. Legs run under `nice -n 19`, on the CPUs in LEVI_MERGE_CPUS (default 0-3) when
taskset exists. A leg stops with the tier: interrupted, it ends its process group. Not mirrored: the runner's own machine (a fresh
clone, its PATH without nvidia-smi, Ubuntu's packages); `ci_legs.py run <job> --fresh-clone` runs
a job that way when a difference of machine is suspected.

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
from pathlib import Path

import ci_legs
from ci_legs import Leg

ROOT = Path(__file__).resolve().parent.parent
EWK = ROOT / ".claude" / "skills" / "engineering-workflow" / "scripts" / "ewk.py"
EVIDENCE_DIR = ROOT / ".state" / "ewk" / "merge-tier"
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
    found = []
    branch = git("rev-parse", "--abbrev-ref", "HEAD")
    ref = git("rev-parse", "HEAD") if branch == "HEAD" else branch
    if hub():
        guard = ("bash", str(hub() / "deploy_push.sh"), "guard", branch, *allow)
        found.append(Leg("push-guard", guard, local_only=True))
        wip = ("bash", str(hub() / "deploy_push.sh"), "wip", ref, base)
        found.append(Leg("wip", wip, local_only=True))
    for leg in ci_legs.LEGS:
        junit = str(run_dir / f"{leg.name}.junit.xml")
        found.append(ci_legs.resolve(leg, ROOT, base, bun, junit, f".state/tmp/merge/pt-{leg.name}", Path(ci_legs.__file__)))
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


def environment(leg: Leg, bun: str) -> dict[str, str]:
    env = dict(os.environ)
    tmp = ROOT / ".state" / "tmp" / "merge"
    tmp.mkdir(parents=True, exist_ok=True)
    env.update(dict(leg.env), TMPDIR=str(tmp), LEVI_TEST_BUN=bun)
    top = main_checkout()
    cache = top / "lab" / "cache" if top else None
    if (
        cache and cache.is_dir()
    ):  # the maintainer's workspace keeps no cache under ~/.cache
        env["UV_CACHE_DIR"] = os.environ.get("UV_CACHE_DIR", str(cache / "uv"))
        env.setdefault("BUN_INSTALL_CACHE_DIR", str(cache / "bun"))
        env.setdefault("UV_PYTHON_DOWNLOADS", "never")
    if os.sep in bun:
        env["PATH"] = str(Path(bun).parent) + os.pathsep + env.get("PATH", "")
    if leg.jobs == ci_legs.BASE:  # CI's job without extras has its own environment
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
    env = environment(leg, bun)
    print(f"== {leg.name}: {' '.join(leg.argv)}", flush=True)
    check = preflight()
    if (
        check
        and subprocess.run(check, shell=True, cwd=ROOT, check=False).returncode != 0
    ):
        raise PreflightRefused(f"before {leg.name}: {check}")
    argv = list(leg.argv)
    try:
        argv += ci_legs.extra_args(leg, ROOT, env)
    except RuntimeError as error:
        print(f"merge_tier: {error}", file=sys.stderr)
        return 1
    log = run_dir / f"{leg.name}.log"
    cmd = ["python3", str(EWK), "run", "--evidence", str(evidence), "--id", leg.name, "--repo", str(ROOT),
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


def where(leg: Leg) -> str:
    if leg.local_only:
        return "[local only: runs by default]"
    return f"[CI job {','.join(leg.jobs)}: --full]"


def select(all_legs: list[Leg], wanted: list[str], full: bool) -> list[Leg]:
    if wanted:
        return [leg for leg in all_legs if leg.name in wanted]
    return [leg for leg in all_legs if full or leg.local_only]


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["--tee"]:
        return tee(argv[1], argv[3:])
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--base", default="origin/main")
    ap.add_argument("--only", default="", help="comma-separated leg ids")
    ap.add_argument("--full", action="store_true", help="every leg, CI's too (for when CI is unavailable)")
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
            print(f"{leg.name:18} {' '.join(leg.argv)}   {where(leg)}")
        return 0
    wanted = [x for x in a.only.split(",") if x]
    unknown = sorted(set(wanted) - {leg.name for leg in all_legs})
    if unknown:
        ap.error(f"unknown leg(s): {', '.join(unknown)}")
    why = refusal(a.allow_dirty)
    if why:
        print(f"merge_tier: refused: {why}", file=sys.stderr)
        return 2
    chosen = select(all_legs, wanted, a.full)
    run_dir.mkdir(parents=True, exist_ok=True)
    failed, refused = [], False
    for leg in chosen:
        try:
            rc = run_leg(leg, bun, evidence, run_dir)
        except PreflightRefused as e:
            print(f"merge_tier: the preflight refused {e}", file=sys.stderr)
            failed.append(leg.name)
            refused = True
            break
        if rc != 0:
            failed.append(leg.name)
            if not a.keep_going:
                break
    check = subprocess.run(
        ["python3", str(EWK), "check", "--evidence", str(evidence), "--repo", str(ROOT),
         "--require", ",".join(leg.name for leg in chosen)],
        cwd=ROOT, check=False,
    )  # fmt: skip
    print(
        f"merge_tier: {len(chosen) - len(failed)} of {len(chosen)} leg(s) passed"
        + (f"; failed: {', '.join(failed)}" if failed else "")
        + ("; the preflight refused, nothing after it ran" if refused else "")
        + ("; --allow-dirty: not evidence for HEAD" if a.allow_dirty else "")
        + ("" if wanted or a.full else "; CI's legs were not run (--full runs them)")
        + f"; evidence {evidence.relative_to(ROOT)}"
    )
    return 3 if refused else 1 if failed or check.returncode else 0


if __name__ == "__main__":
    sys.exit(main())
