"""scripts/ri_levi.py: the research half of the EI+RI workflow (docs/RESEARCH_WORKFLOW.md).

Each test names the property it holds: the plan is in the ledger before anything is measured, the
verdict follows from the preregistered thresholds alone, a failed run keeps its plan and records no
observation, the operator key is made once, private and never printed, and an attestation binds the
file's bytes at the commit. Both arms are HEAD (a shallow CI checkout has it); the measured value
comes from the tree's name, so the expected verdict is known."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import stat
import subprocess
from pathlib import Path

import pytest

pytest.importorskip("ri")  # uv sync --group dev --group research

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location(
    "ri_levi", ROOT / "scripts" / "ri_levi.py"
)
ri_levi = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ri_levi)

from ri.contracts import RIError
from ri.discovery import Discovery
from ri.ledger import Ledger


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("LEVI_RI_HOME", str(tmp_path / "ri"))
    return tmp_path / "ri"


def claim(capsys, *, base, candidate, support=1.0, oppose=-1.0, extra=(), command=None):
    command = command or [
        "{python}",
        "-c",
        f"print('value', {candidate} if '{{tree}}'.endswith('candidate') else {base})",
    ]
    argv = ["claim", "--question", "q", "--prediction", "p", "--falsifier", "f", "--alternative", "a",
            "--metric", "v", "--unit", "u", "--direction", "min", "--support", str(support), "--oppose",
            str(oppose), "--pairs", "2", "--warmup", "0", "--value-regex", r"value (\d+)", "--base", "HEAD",
            "--candidate", "HEAD", *extra, "--", *command]  # fmt: skip
    assert ri_levi.main(argv) == 0
    return json.loads(capsys.readouterr().out)


@pytest.mark.parametrize(
    ("base", "candidate", "support", "oppose", "verdict"),
    [
        (2, 1, 1, -1, "SUPPORTS"),
        (1, 2, 1, -1, "OPPOSES"),
        (2, 1, 5, -5, "INCONCLUSIVE"),
    ],
)
def test_the_verdict_follows_from_the_preregistered_thresholds(
    home, capsys, base, candidate, support, oppose, verdict
):
    out = claim(capsys, base=base, candidate=candidate, support=support, oppose=oppose)
    assert out["verdict"] == verdict
    assert out["effect"]["min"] == base - candidate  # direction min: lower is better
    assert out["values"] == {
        "0": {"base": base, "candidate": candidate},
        "1": {"base": base, "candidate": candidate},
    }
    head = subprocess.run(
        ["git", "-C", str(ROOT), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    assert out["commits"] == {"base": head, "candidate": head}
    records = Discovery(Ledger(home / "ledger.sqlite3")).records(out["question"])
    ids = [r["id"] for r in records]
    assert (
        ids.index(out["plan"])
        < ids.index(out["observation"])
        < ids.index(out["assessment"])
    )


def test_the_plan_is_in_the_ledger_before_anything_is_measured(
    home, capsys, monkeypatch
):
    real, seen = ri_levi.measure, []

    def measure(*args, **kwargs):
        plans = [r for r in Discovery(Ledger(home / "ledger.sqlite3")).records(Ledger(home / "ledger.sqlite3").question("q"))
                 if r["kind"] == "plan"]  # fmt: skip
        seen.append(len(plans))
        return real(*args, **kwargs)

    monkeypatch.setattr(ri_levi, "measure", measure)
    claim(capsys, base=2, candidate=1)
    claim(
        capsys, base=2, candidate=1
    )  # the same claim again is a new plan, not a collision
    assert seen == [1, 2]


def test_every_run_is_ewk_evidence_in_alternating_order(home, capsys):
    out = claim(capsys, base=2, candidate=1)
    records = json.loads(Path(out["evidence"]).read_text())["records"]
    assert [r["id"] for r in records] == [
        "base-0",
        "candidate-0",
        "candidate-1",
        "base-1",
    ]
    assert {r["status"] for r in records} == {"PASS"} and not any(
        r["mutated_tree"] for r in records
    )
    # each arm's tree is one identity across its runs, and the two arms' states differ only by path
    assert len({r["state"] for r in records if r["id"].startswith("base")}) == 1


def test_a_failed_run_stops_the_claim_and_keeps_its_plan(home, capsys):
    with pytest.raises(SystemExit, match="candidate run 0 did not pass"):
        claim(
            capsys,
            base=2,
            candidate=1,
            command=[
                "{python}",
                "-c",
                "import sys; print('value', 1); sys.exit('{tree}'.endswith('candidate'))",
            ],
        )
    ledger = Ledger(home / "ledger.sqlite3")
    kinds = [r["kind"] for r in Discovery(ledger).records(ledger.question("q"))]
    assert "plan" in kinds and "observation" not in kinds and "assessment" not in kinds


def test_the_key_is_made_once_private_and_never_printed(home, capsys):
    assert ri_levi.main(["init"]) == 0
    key = home / ri_levi.KEY_NAME
    first = key.read_bytes()
    assert len(first) == 32 and stat.S_IMODE(key.stat().st_mode) == 0o600
    assert ri_levi.main(["init"]) == 0 and key.read_bytes() == first
    out = capsys.readouterr().out + json.dumps(claim(capsys, base=2, candidate=1))
    assert ri_levi.main(["status"]) == 0
    out += capsys.readouterr().out
    assert first.hex() not in out and first.hex().upper() not in out


def test_an_attestation_binds_the_bytes_of_the_file_at_the_commit(home, capsys):
    argv = ["attest", "--question", "invariants", "--subject", "INV-x: example", "--artifact", "HEAD:pyproject.toml",
            "--kind", "EXACT_ARITHMETIC", "--verifier", "tests/test_x.py::test_y", "--engineering", "E1_LOGGED",
            "--validity", "M2_EXACT_CERTIFIED", "--assumption", "inputs of at most four digits"]  # fmt: skip
    assert ri_levi.main(argv) == 0
    out = json.loads(capsys.readouterr().out)
    blob = subprocess.run(
        ["git", "-C", str(ROOT), "show", "HEAD:pyproject.toml"],
        capture_output=True,
        check=True,
    ).stdout
    assert out["artifact_sha256"] == hashlib.sha256(blob).hexdigest()
    ledger = Ledger(home / "ledger.sqlite3")
    (record,) = [
        r
        for r in Discovery(ledger).records(ledger.question("invariants"))
        if r["id"] == out["attestation"]
    ]
    assert "N0_UNREVIEWED" in json.dumps(record)  # novelty is not claimed by default
    # RI's anti-conflation rule (I7) holds through the adapter: a test run alone is not exact proof
    bad = [*argv[:8], "EMPIRICAL_PROTOCOL", *argv[9:]]
    assert argv[8] == "EXACT_ARITHMETIC"
    with pytest.raises(RIError):
        ri_levi.main(bad)
