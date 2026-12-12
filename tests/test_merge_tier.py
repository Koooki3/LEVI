"""scripts/merge_tier.py: the local merge tier covers every check CI runs, so a green tier predicts a
green CI run (2026-12-11/12: the tier lived in a scratch script and CI found three failures after it)."""

import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import merge_tier as mt

WORKFLOW = ROOT / ".github" / "workflows" / "test.yml"
# CI steps that prepare the runner rather than check the code; the tier needs no leg for them.
SETUP = ("apt-get", "mkdir -p", "ci_junit_summary.py")
RUN = re.compile(r"^(?P<indent>\s*)(?:-\s+)?run:\s*(?P<body>.*)$")


def ci_commands() -> list[str]:
    """The shell commands of every `run:` step: a `|` block line by line, a `>` block folded into one,
    and a line ending in a backslash joined with the next."""
    commands: list[str] = []
    block: list[str] | None = None
    indent, literal = 0, True

    def flush(lines: list[str]) -> None:
        if not literal:
            lines = [" ".join(lines)]
        joined: list[str] = []
        for line in lines:
            if joined and joined[-1].endswith("\\"):
                joined[-1] = joined[-1][:-1].rstrip() + " " + line
            else:
                joined.append(line)
        commands.extend(x for x in joined if x)

    for line in WORKFLOW.read_text(encoding="utf-8").splitlines():
        if block is not None:
            if not line.strip() or len(line) - len(line.lstrip()) > indent:
                if line.strip():
                    block.append(line.strip())
                continue
            flush(block)
            block = None
        m = RUN.match(line)
        if not m:
            continue
        body = m["body"].strip()
        if body[:1] in ("|", ">"):
            block, indent, literal = [], len(m["indent"]), body.startswith("|")
        else:
            flush([body])
    if block:
        flush(block)
    return commands


def test_the_workflow_has_commands_to_compare():
    cmds = ci_commands()
    assert any("bun run validate" in c for c in cmds) and any(
        "pytest" in c for c in cmds
    ), cmds


@pytest.mark.parametrize(
    "command", [c for c in ci_commands() if not any(s in c for s in SETUP)]
)
def test_every_ci_command_has_a_leg(command):
    mirrors = [
        leg.id
        for leg in mt.legs("origin/main", "bun")
        if any(ci in command for ci in leg.ci)
    ]
    assert mirrors, (
        f"CI runs `{command}` ({WORKFLOW.relative_to(ROOT)}) but scripts/merge_tier.py has no leg whose `ci` "
        "names it: add a leg that runs the same check locally, or list the step in SETUP here if it only "
        "prepares the runner"
    )


def test_every_leg_that_names_ci_matches_a_ci_command():
    cmds = ci_commands()
    stale = [
        (leg.id, ci)
        for leg in mt.legs("origin/main", "bun")
        for ci in leg.ci
        if not any(ci in c for c in cmds)
    ]
    assert not stale, (
        f"legs whose `ci` text no longer appears in {WORKFLOW.name}: {stale}"
    )


def test_leg_ids_are_unique_and_the_history_check_runs_first():
    ids = [leg.id for leg in mt.legs("origin/main", "bun")]
    assert len(ids) == len(set(ids))
    assert ids[0] == "history", (
        "the cheapest check that forces a history rewrite goes first"
    )


def test_an_unknown_leg_is_refused(capsys):
    with pytest.raises(SystemExit):
        mt.main(["--only", "no-such-leg"])
    assert "unknown leg" in capsys.readouterr().err


def test_list_names_every_leg(capsys):
    assert mt.main(["--list"]) == 0
    out = capsys.readouterr().out
    assert all(leg.id in out for leg in mt.legs("origin/main", "bun"))
