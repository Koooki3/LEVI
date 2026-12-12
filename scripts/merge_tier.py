#!/usr/bin/env python3
"""The merge tier: what CI runs plus the local-only checks, each one recorded as EI evidence.

    python3 scripts/merge_tier.py                  # every leg, then `ewk check --require` all of them
    python3 scripts/merge_tier.py --only ruff,docs # some legs (the check still names only these)
    python3 scripts/merge_tier.py --list           # the legs and the CI command each one mirrors

Each leg runs through the vendored EI `ewk.py run`, which binds the result to the commit and the
working tree; `ewk.py check` then reports a leg STALE once anything changed after it ran, so a green
tier always belongs to the tree that is merged (evidence: .state/ewk/merge-tier.json). Legs run in
order under `nice -n 19`, on the CPUs in LEVI_MERGE_CPUS (default 0-3) when taskset exists, with CI's
settings: LEVI_TEST_TIME_SCALE=2, no GPU, LEVI_DROID_SAMPLE=off, a workspace and TMPDIR under .state.
Needs the .venv (scripts/dev-env.sh); the no-extras legs make .venv-base themselves. Bun comes from
LEVI_TEST_BUN, the project's own .runtime, or PATH. tests/test_merge_tier.py checks that every
command of .github/workflows/test.yml has a leg here. Standard library only.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EWK = ROOT / ".claude" / "skills" / "engineering-workflow" / "scripts" / "ewk.py"
EVIDENCE = ROOT / ".state" / "ewk" / "merge-tier.json"
UV = ["uv", "run", "--no-sync"]


@dataclass(frozen=True)
class Leg:
    id: str
    argv: tuple[str, ...]
    ci: tuple[
        str, ...
    ] = ()  # the CI commands this leg mirrors (substrings of `run:` lines); () if local only
    base_env: bool = (
        False  # run with UV_PROJECT_ENVIRONMENT=.venv-base (CI's job without extras)
    )
    timeout: int = 900
    expand: str | None = field(
        default=None
    )  # "no-extras-tests": append the files no_extras_check.py lists


def legs(base: str, bun: str) -> list[Leg]:
    return [
        Leg("history", ("python3", "scripts/history_check.py", "--base", base)),
        Leg(
            "ewk-guard",
            ("python3", str(EWK.relative_to(ROOT)), "guard", "--base", base),
            ci=("ewk.py guard",),
        ),
        Leg(
            "skills",
            ("python3", "scripts/check_skills.py"),
            ci=("scripts/check_skills.py",),
        ),
        Leg(
            "contracts",
            (*UV, "levi", "dev", "check-contracts", "--base", base),
            ci=("levi dev check-contracts",),
        ),
        Leg("ruff", (*UV, "ruff", "check", "."), ci=("ruff check",)),
        Leg("docs", (*UV, "levi", "docs", "check")),
        Leg("lock", ("uv", "lock", "--check"), ci=("uv sync --locked",)),
        Leg(
            "collect",
            (*UV, "pytest", "--collect-only", "-q"),
            ci=("pytest --collect-only",),
        ),
        Leg(
            "pytest",
            (
                *UV,
                "pytest",
                "-q",
                "-n",
                "4",
                "--dist",
                "loadfile",
                "-p",
                "no:cacheprovider",
                "--basetemp=.state/tmp/merge/pt",
                "-rfE",
            ),
            ci=("pytest -n 4 --dist loadfile",),
            timeout=3600,
        ),
        Leg(
            "base-env",
            ("uv", "sync", "--locked", "--group", "dev"),
            base_env=True,
            timeout=1200,
        ),
        Leg(
            "no-extras-imports",
            (*UV, "python", "scripts/no_extras_check.py", "imports"),
            ci=("scripts/no_extras_check.py imports",),
            base_env=True,
        ),
        Leg(
            "no-extras-pytest",
            (
                *UV,
                "pytest",
                "-q",
                "-p",
                "no:cacheprovider",
                "--basetemp=.state/tmp/merge/pt-base",
            ),
            ci=("scripts/no_extras_check.py tests", "pytest $files"),
            base_env=True,
            timeout=1800,
            expand="no-extras-tests",
        ),
        Leg(
            "bun-install",
            (bun, "install", "--frozen-lockfile"),
            ci=("bun install --frozen-lockfile",),
        ),
        Leg(
            "validate", (bun, "run", "validate"), ci=("bun run validate",), timeout=1800
        ),
        Leg("build", (bun, "run", "build"), ci=("bun run build",), timeout=1800),
    ]


def find_bun() -> str:
    named = os.environ.get("LEVI_TEST_BUN")
    if named:
        return named
    git_common = subprocess.run(
        [
            "git",
            "-C",
            str(ROOT),
            "rev-parse",
            "--path-format=absolute",
            "--git-common-dir",
        ],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()
    # The project's own Bun (levi.bootstrap installs it as .runtime/bun-<os>-<arch>/bun); a worktree has
    # none, so the main checkout's is the next place.
    for top in (ROOT, Path(git_common).parent if git_common else None):
        shipped = sorted(top.glob(".runtime/bun-*/bun")) if top else []
        if shipped:
            return str(shipped[0])
    return shutil.which("bun") or "bun"


def environment(base_env: bool, bun: str) -> dict[str, str]:
    env = dict(os.environ)
    tmp = ROOT / ".state" / "tmp" / "merge"
    tmp.mkdir(parents=True, exist_ok=True)
    env.update(
        LEVI_TEST_TIME_SCALE=env.get("LEVI_TEST_TIME_SCALE", "2"),
        CUDA_VISIBLE_DEVICES="",
        LEVI_DROID_SAMPLE="off",
        LEVI_WORKSPACE=str(ROOT / ".state"),
        TMPDIR=str(tmp),
        LEVI_TEST_BUN=bun,
    )
    env["PATH"] = (
        str(Path(bun).parent) + os.pathsep + env.get("PATH", "")
        if os.sep in bun
        else env.get("PATH", "")
    )
    if base_env:
        env["UV_PROJECT_ENVIRONMENT"] = str(ROOT / ".venv-base")
    else:
        env.pop("UV_PROJECT_ENVIRONMENT", None)
    return env


def low_priority(argv: list[str]) -> list[str]:
    cpus = os.environ.get("LEVI_MERGE_CPUS", "0-3")
    prefix = ["nice", "-n", "19"] if shutil.which("nice") else []
    if cpus and shutil.which("taskset"):
        prefix += ["taskset", "-c", cpus]
    return prefix + argv


def run_leg(leg: Leg, bun: str) -> int:
    env = environment(leg.base_env, bun)
    argv = list(leg.argv)
    if leg.expand == "no-extras-tests":
        files = subprocess.run(
            ["python3", "scripts/no_extras_check.py", "tests"],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.split()
        if not files:
            print(
                "merge_tier: no_extras_check.py listed no tests; refusing to run the whole suite",
                file=sys.stderr,
            )
            return 1
        argv += files
    cmd = [
        "python3",
        str(EWK),
        "run",
        "--evidence",
        str(EVIDENCE),
        "--id",
        leg.id,
        "--repo",
        str(ROOT),
        "--timeout",
        str(leg.timeout),
        "--",
        *low_priority(argv),
    ]
    print(f"== {leg.id}: {' '.join(leg.argv)}", flush=True)
    return subprocess.run(cmd, cwd=ROOT, env=env, check=False).returncode


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--base", default="origin/main")
    ap.add_argument("--only", default="", help="comma-separated leg ids")
    ap.add_argument("--list", action="store_true")
    ap.add_argument(
        "--keep-going",
        action="store_true",
        help="run the remaining legs after a failure",
    )
    a = ap.parse_args(argv)
    bun = find_bun()
    all_legs = legs(a.base, bun)
    if a.list:
        for leg in all_legs:
            print(
                f"{leg.id:18} {' '.join(leg.argv)}"
                + (f"   [CI: {'; '.join(leg.ci)}]" if leg.ci else "   [local]")
            )
        return 0
    wanted = [x for x in a.only.split(",") if x]
    unknown = sorted(set(wanted) - {leg.id for leg in all_legs})
    if unknown:
        ap.error(f"unknown leg(s): {', '.join(unknown)}")
    chosen = [leg for leg in all_legs if not wanted or leg.id in wanted]
    EVIDENCE.parent.mkdir(parents=True, exist_ok=True)
    failed = []
    for leg in chosen:
        if run_leg(leg, bun) != 0:
            failed.append(leg.id)
            if not a.keep_going:
                break
    check = subprocess.run(
        [
            "python3",
            str(EWK),
            "check",
            "--evidence",
            str(EVIDENCE),
            "--repo",
            str(ROOT),
            "--require",
            ",".join(leg.id for leg in chosen),
        ],
        cwd=ROOT,
        check=False,
    )
    print(
        f"merge_tier: {len(chosen) - len(failed)} of {len(chosen)} leg(s) passed"
        + (f"; failed: {', '.join(failed)}" if failed else "")
    )
    return 1 if failed or check.returncode else 0


if __name__ == "__main__":
    sys.exit(main())
