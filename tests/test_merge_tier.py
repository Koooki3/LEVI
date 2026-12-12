"""scripts/merge_tier.py: the local merge tier runs every command CI runs, word for word, so a green tier
predicts a green CI run (2026-12-11/12: the tier lived in a scratch script and CI found three failures
after it), and it can run again on the same tree (review 2026-12-12: a fixed evidence file refused
every leg the second time)."""

import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import merge_tier as mt

WORKFLOW = ROOT / ".github" / "workflows" / "test.yml"
# CI steps that prepare the runner or report on it rather than check the code (exact command starts).
SETUP = (
    "sudo apt-get ",
    "mkdir -p .state/tmp/build",
    "python3 scripts/ci_junit_summary.py ",
)
RUN = re.compile(r"^(?P<indent>\s*)(?:-\s+)?run:\s*(?P<body>.*)$")


def norm(command: str) -> str:
    return " ".join(command.split())


def ci_commands() -> list[str]:
    """The shell commands of every `run:` step: a `|` block line by line, a `>` block folded into one,
    a line ending in a backslash joined with the next, and `a && b` split into a and b."""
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
        commands.extend(
            norm(part) for x in joined for part in x.split("&&") if part.strip()
        )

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
            literal = True
            flush([body])
    if block:
        flush(block)
    return commands


def all_legs():
    return mt.legs("origin/main", "bun", Path("run"))


def test_the_parser_reads_every_kind_of_step():
    cmds = ci_commands()
    assert "bun run validate" in cmds
    assert any(
        c.startswith("uv run --no-sync pytest -n 4 --dist loadfile --basetemp")
        for c in cmds
    )  # > block
    assert (
        "files=$(python3 scripts/no_extras_check.py tests)" in cmds
    )  # | block, first line
    assert any(
        c.startswith("uv run --no-sync pytest $files --basetemp") for c in cmds
    )  # backslash
    assert any(
        c.startswith("sudo apt-get") and "install" in c for c in cmds
    )  # && split


@pytest.mark.parametrize(
    "command", [c for c in ci_commands() if not c.startswith(SETUP)]
)
def test_every_ci_command_has_a_leg(command):
    mirrors = [leg.id for leg in all_legs() if command in {norm(c) for c in leg.ci}]
    assert mirrors, (
        f"CI runs `{command}` ({WORKFLOW.relative_to(ROOT)}) but no leg of scripts/merge_tier.py names it "
        "word for word in `ci`: add a leg that runs the same check locally (and its CI text), or add the "
        "step to SETUP here if it only prepares the runner"
    )


def test_every_ci_text_of_a_leg_is_a_ci_command():
    cmds = set(ci_commands())
    stale = [
        (leg.id, ci) for leg in all_legs() for ci in leg.ci if norm(ci) not in cmds
    ]
    assert not stale, (
        f"legs whose `ci` text is no longer a command of {WORKFLOW.name}: {stale}"
    )


def test_leg_ids_are_unique():
    ids = [leg.id for leg in all_legs()]
    assert len(ids) == len(set(ids)), ids


def test_an_unknown_leg_is_refused(capsys):
    with pytest.raises(SystemExit):
        mt.main(["--only", "no-such-leg"])
    assert "unknown leg" in capsys.readouterr().err


def test_list_names_every_leg(capsys):
    assert mt.main(["--list"]) == 0
    out = capsys.readouterr().out
    assert all(leg.id in out for leg in all_legs())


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
    (top / ".gitignore").write_text(".state/\n")
    (top / "a.txt").write_text("a\n")
    subprocess.run(["git", "add", "."], cwd=top, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "a"], cwd=top, check=True)
    monkeypatch.setattr(mt, "ROOT", top)
    monkeypatch.setattr(mt, "EVIDENCE_DIR", top / ".state" / "ewk" / "merge-tier")
    monkeypatch.setattr(
        mt, "legs", lambda *a: [mt.Leg("ok", (sys.executable, "-c", "print('fine')"))]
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


def test_a_failing_preflight_stops_the_leg(repo, monkeypatch):
    monkeypatch.setenv("LEVI_MERGE_PREFLIGHT", "exit 3")
    assert mt.main([]) == 1
