# scripts/ri_levi.py (docs/RESEARCH_WORKFLOW.md) on a scratch repository whose value.txt is 2 then 1.
from __future__ import annotations

import hashlib
import importlib.util
import itertools
import json
import os
import signal
import sqlite3
import stat
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import scaled

pytest.importorskip(
    "ri"
)  # uv sync --group dev --group research (CI's full job and dev-env.sh do)

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "ri_levi.py"
spec = importlib.util.spec_from_file_location("ri_levi", SCRIPT)
ri_levi = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ri_levi)

from ri.contracts import RIError, canonical
from ri.discovery import Discovery, _scientific_verdict
from ri.ledger import Ledger

READ_VALUE = ["{python}", "-c", "print('value', open('value.txt').read())"]
CLEAN_CHILD = (
    "import os, subprocess, sys; sys.exit(subprocess.call([sys.executable, '-c', 'import levi'], "
    "cwd='/', env={'PATH': os.environ['PATH']}))"
)


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("LEVI_RI_HOME", str(tmp_path / "ri"))
    return tmp_path / "ri"


@pytest.fixture
def repo(tmp_path):
    path = tmp_path / "repo"
    (path / "levi").mkdir(parents=True)
    (path / "levi" / "__init__.py").write_text("")
    (path / "scripts").mkdir()
    (path / "scripts" / "value.py").write_text("")

    def git(*args):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@localhost", "-c",
                               "core.hooksPath=/dev/null", "-C", str(path), *args],
                              check=True, capture_output=True, text=True).stdout.strip()  # fmt: skip

    git("init", "-q")
    shas = []
    for value in ("2", "1"):
        (path / "value.txt").write_text(value)
        git("add", "-A")
        git("commit", "-q", "-m", value)
        shas.append(git("rev-parse", "HEAD"))
    return SimpleNamespace(path=path, git=git, two=shas[0], one=shas[1])


def argv_of(repo, base, candidate, support, oppose, extra, command):
    return ["claim", "--repo", str(repo.path), "--question", "q", "--prediction", "p", "--falsifier", "f", "--alternative", "a",
            "--metric", "v", "--unit", "u", "--direction", "min", "--support", str(support), "--oppose",
            str(oppose), "--pairs", "2", "--warmup", "0", "--value-regex", r"value (\d+)", "--base",
            base, "--candidate", candidate, *extra, "--",
            *command]  # fmt: skip


def claim(capsys, repo, base, candidate, support, oppose, extra, command):
    assert (
        ri_levi.main(argv_of(repo, base, candidate, support, oppose, extra, command))
        == 0
    )
    return json.loads(capsys.readouterr().out)


def records(home, question):
    ledger = Ledger(home / "ledger.sqlite3")
    return Discovery(ledger).records(ledger.question(question))


@pytest.mark.parametrize(
    ("arms", "support", "oppose", "verdict", "effect"),
    [
        (("two", "one"), 1, -1, "SUPPORTS", 1),
        (("one", "two"), 1, -1, "OPPOSES", -1),
        (("two", "one"), 5, -5, "INCONCLUSIVE", 1),
    ],
)
def test_the_verdict_follows_from_the_preregistered_thresholds(
    home, repo, capsys, arms, support, oppose, verdict, effect
):
    base, candidate = (getattr(repo, arm) for arm in arms)
    out = claim(capsys, repo, base, candidate, support, oppose, (), READ_VALUE)
    assert out["verdict"] == verdict
    assert out["effect"]["min"] == effect  # direction min: lower is better
    values = (
        {"base": 2, "candidate": 1} if arms[0] == "two" else {"base": 1, "candidate": 2}
    )
    assert out["values"] == {"0": values, "1": values}
    assert out["commits"] == {"base": base, "candidate": candidate}
    ids = [r["id"] for r in records(home, "q")]
    assert (
        ids.index(out["plan"])
        < ids.index(out["observation"])
        < ids.index(out["assessment"])
    )


@pytest.mark.parametrize("aggregate", sorted(ri_levi.AGGREGATE))
def test_the_adapter_verdict_is_ris_for_every_disposition_and_effect(aggregate):
    rules = {"metric": "v", "support_at_least": 1.0, "oppose_at_most": -1.0,
             "aggregation": ri_levi.AGGREGATE[aggregate]}  # fmt: skip
    grid = (-2.0, -1.0, 0.0, 1.0, 2.0)
    for disposition in [
        *sorted(ri_levi.SCORED),
        "BUDGET_OVERRUN",
        "BLOCKED",
        "EXPIRED",
    ]:
        for effects in [
            {},
            *(
                {"min": a, "mean": b, "median": c, "max": d}
                for a, b, c, d in itertools.product(grid, repeat=4)
            ),
        ]:
            observation = {"disposition": disposition, "signed_effect": effects}
            assert ri_levi.verdict(
                observation, aggregate, 1.0, -1.0
            ) == _scientific_verdict(rules, observation)


def test_pairs_on_both_sides_of_zero_are_inconclusive_under_min(
    home, repo, capsys, tmp_path
):
    # Regression: an adapter that opposed on the minimum alone had its assessment refused by RI.
    counter = tmp_path / "n"
    code = (f"import pathlib; c = pathlib.Path({str(counter)!r}); n = int(c.read_text()) if c.exists() else 0; "
            "c.write_text(str(n + 1)); v = open('value.txt').read(); print('value', v if v == '2' else (1 if n < 2 else 4))")  # fmt: skip
    out = claim(
        capsys, repo, repo.two, repo.one, 1.0, -1.0, (), ["{python}", "-c", code]
    )
    assert out["values"] == {
        "0": {"base": 2, "candidate": 1},
        "1": {"base": 2, "candidate": 4},
    }
    assert (out["effect"]["min"], out["effect"]["max"], out["verdict"]) == (
        -2,
        1,
        "INCONCLUSIVE",
    )


def test_the_plan_and_the_digest_of_what_is_measured_come_before_any_run(
    home, repo, capsys, tmp_path
):
    seen = tmp_path / "seen"
    # The measured command itself reads the ledger, so the order is observed where it matters.
    look = (f"import re, sqlite3; db = sqlite3.connect('file:{home / 'ledger.sqlite3'}?mode=ro', uri=True); "
            "cells = [str(v) for (n,) in db.execute(\"SELECT name FROM sqlite_master WHERE type='table'\") "
            "for row in db.execute(f'SELECT * FROM \"{n}\"') for v in row if isinstance(v, (str, bytes))]; "
            "found = sorted({m for c in cells for m in re.findall(r'\\[levi-spec [0-9a-f]{64}; trees [0-9a-f.]+\\]', c)}); "
            f"open({str(seen)!r}, 'a').write(repr(found) + chr(10)); print('value', open('value.txt').read())")  # fmt: skip
    out = claim(
        capsys, repo, repo.two, repo.one, 1.0, -1.0, (), ["{python}", "-c", look]
    )
    trees = [repo.git("rev-parse", f"{sha}^{{tree}}") for sha in (repo.two, repo.one)]
    expected = [f"[levi-spec {out['spec_sha256']}; trees {trees[0]}..{trees[1]}]"]
    assert (
        seen.read_text().splitlines() == [repr(expected)] * 4
    )  # 2 pairs x 2 arms, no warmup
    with sqlite3.connect(
        home / "ledger.sqlite3"
    ) as db:  # the sealed dataset holds the specification
        (dataset,) = [
            json.loads(bytes(c))
            for (c,) in db.execute("SELECT content FROM artifacts")
            if b"spec_sha256" in bytes(c)
        ]
    assert (
        dataset["spec_sha256"]
        == hashlib.sha256(canonical(dataset["spec"]).encode()).hexdigest()
    )
    assert (
        dataset["spec"]["commits"] == out["commits"]
        and list(dataset["spec"]["trees"].values()) == trees
    )
    assert (
        dataset["spec"]["command"] == ["{python}", "-c", look]
        and dataset["spec"]["pairs"] == 2
    )


def test_the_same_metric_on_the_same_trees_needs_a_reason_and_is_listed(
    home, repo, capsys
):
    first = claim(capsys, repo, repo.two, repo.one, 1.0, -1.0, (), READ_VALUE)
    with pytest.raises(SystemExit, match="already measured on these two trees"):
        ri_levi.main(argv_of(repo, repo.two, repo.one, 1.0, -1.0, (), READ_VALUE))
    reworded = argv_of(repo, repo.two, repo.one, 1.0, -1.0, (), READ_VALUE)
    reworded[reworded.index("--prediction") + 1] = (
        "p."  # a reworded hypothesis is the same test
    )
    with pytest.raises(SystemExit, match="already measured on these two trees"):
        ri_levi.main(reworded)
    assert [r["kind"] for r in records(home, "q")].count(
        "plan"
    ) == 1  # refused before a plan
    again = claim(
        capsys,
        repo,
        repo.two,
        repo.one,
        1.0,
        -1.0,
        ("--again", "noise check"),
        READ_VALUE,
    )
    assert again["attempt"] == 2
    assert [(e["plan"], e["verdict"]) for e in again["earlier"]] == [
        (first["plan"], "SUPPORTS")
    ]
    analysis = next(
        r["analysis"] for r in records(home, "q") if r["id"] == again["assessment"]
    )
    assert (
        "attempt 2" in analysis
        and first["plan"][:12] in analysis
        and "again: noise check" in analysis
    )
    assert ri_levi.main(["status"]) == 0
    listed = json.loads(capsys.readouterr().out)["plans"]
    assert [(p["plan"], p["verdict"]) for p in next(iter(listed.values()))] == [
        (first["plan"], "SUPPORTS"),
        (again["plan"], "SUPPORTS"),
    ]
    other = claim(
        capsys, repo, repo.one, repo.two, 1.0, -1.0, (), READ_VALUE
    )  # other trees: no reason needed
    assert other["attempt"] == 3 and other["verdict"] == "OPPOSES"


@pytest.mark.parametrize(
    "command",
    [
        ["{python}", "-I", "-c", "import levi"],  # isolated: no PYTHONPATH, no cwd
        [
            "{python}",
            "-c",
            "import scripts.ri_levi",
        ],  # in this checkout, not in the commits
        ["{python}", "-c", CLEAN_CHILD],  # a child started with a clean environment
    ],
)
def test_an_arm_imports_only_its_own_export(home, repo, capsys, command):
    with pytest.raises(SystemExit, match="base run 0 did not pass"):
        claim(capsys, repo, repo.two, repo.one, 1.0, -1.0, (), command)


def test_the_import_probe_names_code_from_outside_the_export(tmp_path):
    if not any(Path(p).resolve() == ROOT for p in sys.path if p):
        pytest.skip("this checkout is not on sys.path (no editable install)")
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "x.py").write_text("")
    with pytest.raises(
        SystemExit, match=r"imports resolve outside the exported commit: \{'scripts'"
    ):
        ri_levi._check_imports(Path(sys.executable), {"base": tmp_path})
    (tmp_path / "scripts" / "x.py").unlink()
    (tmp_path / "integrations" / "sub").mkdir(
        parents=True
    )  # .py files one level down only
    (tmp_path / "integrations" / "sub" / "x.py").write_text("")
    with pytest.raises(SystemExit, match=r"\{'integrations'"):
        ri_levi._check_imports(Path(sys.executable), {"base": tmp_path})


def test_a_program_from_another_virtual_environment_is_not_measured(
    home, repo, capsys, tmp_path, monkeypatch
):
    venv = tmp_path / "other-venv"
    (venv / "bin").mkdir(parents=True)
    (venv / "pyvenv.cfg").write_text("home = /usr/bin\n")
    tool = venv / "bin" / "probe-cli"
    tool.write_text("#!/bin/sh\necho value 7\n")
    tool.chmod(0o755)
    monkeypatch.setenv("PATH", f"{venv / 'bin'}{os.pathsep}{os.environ['PATH']}")
    for program in ("probe-cli", str(tool)):
        with pytest.raises(SystemExit, match="runs from a virtual environment"):
            ri_levi.main(argv_of(repo, repo.two, repo.one, 1.0, -1.0, (), [program]))
    assert not (home / "ledger.sqlite3").exists()  # refused before a plan
    with pytest.raises(SystemExit, match="base run 0 did not pass"):
        claim(
            capsys, repo, repo.two, repo.one, 1.0, -1.0, (), ["sh", "-c", "probe-cli"]
        )


def test_a_failed_run_stops_the_claim_at_once_says_why_and_keeps_its_plan(
    home, repo, capsys
):
    command = [
        "{python}",
        "-c",
        "import sys; print('value', 1); print('broken'); sys.exit(open('value.txt').read() == '1')",
    ]
    with pytest.raises(
        SystemExit, match=r"candidate run 0 did not pass: exit 1, FAIL.*broken"
    ):
        claim(capsys, repo, repo.two, repo.one, 1.0, -1.0, (), command)
    (evidence,) = (home / "evidence").glob("*.json")
    assert [r["id"] for r in json.loads(evidence.read_text())["records"]] == [
        "base-0",
        "candidate-0",
    ]
    kinds = [r["kind"] for r in records(home, "q")]
    assert "plan" in kinds and "observation" not in kinds and "assessment" not in kinds
    assert not list((home / "work").iterdir())


@pytest.mark.parametrize(
    "extra",
    [
        ("--pairs", "65"),
        ("--pairs", "1"),
        ("--warmup", "-1"),
        ("--timeout", "0"),
        ("--value-regex", "("),
        ("--value-regex", r"value \d+"),
        ("--discriminator", "x [levi-spec " + "0" * 64 + "; trees a..b]"),
    ],
)
def test_bad_options_are_refused_before_a_plan(home, repo, extra):
    with pytest.raises(SystemExit) as stop:
        ri_levi.main(argv_of(repo, repo.two, repo.one, 1.0, -1.0, extra, READ_VALUE))
    assert stop.value.code == 2 and not (home / "ledger.sqlite3").exists()


def test_a_short_timeout_still_covers_the_frozen_attempt(home, repo, capsys):
    assert (
        claim(
            capsys, repo, repo.two, repo.one, 1.0, -1.0, ("--timeout", "5"), READ_VALUE
        )["verdict"]
        == "SUPPORTS"
    )


def test_a_method_file_is_bound_and_a_change_during_the_measurement_is_refused(
    home, repo, capsys, tmp_path
):
    method = tmp_path / "method.py"
    method.write_text("print('value', open('value.txt').read())\n")
    out = claim(
        capsys, repo, repo.two, repo.one, 1.0, -1.0, (), ["{python}", str(method)]
    )
    assert out["verdict"] == "SUPPORTS"
    method.write_text(
        "import sys\nopen(sys.argv[0], 'a').write('#\\n')\nprint('value', open('value.txt').read())\n"
    )
    with pytest.raises(
        SystemExit, match="a method file changed during the measurement"
    ):
        claim(
            capsys,
            repo,
            repo.two,
            repo.one,
            1.0,
            -1.0,
            ("--again", "changed method"),
            ["{python}", str(method)],
        )
    with pytest.raises(SystemExit, match="--method-file needs absolute paths"):
        claim(
            capsys,
            repo,
            repo.two,
            repo.one,
            1.0,
            -1.0,
            ("--method-file", "method.py", "--again", "relative"),
            READ_VALUE,
        )


def alive(pid: int) -> bool:
    # A zombie waiting for its reaper counts as gone.
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z"
    except (OSError, IndexError):
        return False


def test_a_stopped_claim_leaves_no_process_and_no_work_directory(home, repo, tmp_path):
    pidfile = tmp_path / "pid"
    command = [
        "{python}",
        "-c",
        f"import os, time; open({str(pidfile)!r}, 'w').write(str(os.getpid())); time.sleep(120)",
    ]
    driver = (f"import importlib.util, sys; from pathlib import Path; s = importlib.util.spec_from_file_location('r', {str(SCRIPT)!r}); "
              f"m = importlib.util.module_from_spec(s); s.loader.exec_module(m); sys.exit(m.main(sys.argv[1:]))")  # fmt: skip
    err = (
        tmp_path / "err"
    )  # a file: the measured command inherits it, a pipe would wait for it
    with err.open("wb") as stream:
        proc = subprocess.Popen([sys.executable, "-c", driver, *argv_of(repo, repo.two, repo.one, 1.0, -1.0, (), command)],
                                env=dict(os.environ, LEVI_RI_HOME=str(home)), stdout=subprocess.DEVNULL,
                                stderr=stream)  # fmt: skip
    deadline = time.monotonic() + scaled(120)
    while not (pidfile.exists() and pidfile.read_text()):
        assert proc.poll() is None and time.monotonic() < deadline, err.read_text()
        time.sleep(0.1)
    pid = int(pidfile.read_text())
    proc.send_signal(signal.SIGTERM)
    assert proc.wait(timeout=60) == 1 and "stopped by signal" in err.read_text()
    deadline = time.monotonic() + scaled(10)
    while alive(pid) and time.monotonic() < deadline:
        time.sleep(0.1)
    if alive(pid):
        os.kill(pid, signal.SIGKILL)
        pytest.fail("the measured command outlived the claim")
    assert not list((home / "work").iterdir())


def test_the_key_is_whole_private_made_once_and_never_printed(home, repo, capsys):
    assert ri_levi.main(["init"]) == 0
    key = home / ri_levi.KEY_NAME
    first = key.read_bytes()
    assert len(first) == 32 and stat.S_IMODE(key.stat().st_mode) == 0o600
    assert ri_levi.main(["init"]) == 0 and key.read_bytes() == first
    assert not list(home.glob(f".{ri_levi.KEY_NAME}.*"))  # no temporary key left
    out = capsys.readouterr().out + json.dumps(
        claim(capsys, repo, repo.two, repo.one, 1.0, -1.0, (), READ_VALUE)
    )
    assert ri_levi.main(["status"]) == 0
    out += capsys.readouterr().out
    assert first.hex() not in out and first.hex().upper() not in out
    key.write_bytes(
        b""
    )  # an init interrupted between create and write, as RI would find it
    with pytest.raises(SystemExit, match="is not 32 bytes"):
        ri_levi.main(["init"])
    assert (
        key.read_bytes() == b""
    )  # kept for a person to look at, never replaced silently


def test_an_attestation_binds_commit_tree_artifact_covered_files_and_log(
    home, repo, capsys, tmp_path
):
    log = tmp_path / "run.log"
    log.write_text("2 passed\n")
    argv = ["attest", "--repo", str(repo.path), "--question", "invariants", "--subject", "INV-x: example", "--artifact",
            f"{repo.one[:8]}:value.txt", "--kind", "EXACT_ARITHMETIC", "--verifier", "tests/test_x.py::test_y",
            "--engineering", "E1_LOGGED", "--validity", "M2_EXACT_CERTIFIED", "--assumption",
            "inputs of at most four digits", "--covers", "levi/__init__.py", "--log", str(log)]  # fmt: skip
    assert ri_levi.main(argv) == 0
    out = json.loads(capsys.readouterr().out)
    tree = repo.git("rev-parse", f"{repo.one}^{{tree}}")
    empty, logged = (hashlib.sha256(data).hexdigest() for data in (b"", b"2 passed\n"))
    assert out["artifact"] == f"{repo.one}:value.txt"
    assert out["artifact_sha256"] == hashlib.sha256(b"1").hexdigest()
    assert (
        out["note"]
        == f"commit {repo.one} tree {tree}; covers levi/__init__.py {empty}; log run.log {logged}"
    )
    (record,) = [
        r for r in records(home, "invariants") if r["id"] == out["attestation"]
    ]
    assert record["note"] == out["note"] and "N0_UNREVIEWED" in json.dumps(record)
    fixed = [*argv, "--supersedes", out["attestation"]]
    fixed[fixed.index("EXACT_ARITHMETIC")] = "EMPIRICAL_PROTOCOL"
    fixed[fixed.index("M2_EXACT_CERTIFIED")] = "M0_HEURISTIC"
    assert ri_levi.main(fixed) == 0
    assert json.loads(capsys.readouterr().out)["note"].endswith(
        f"supersedes {out['attestation']}"
    )
    with pytest.raises(SystemExit, match="is not an attestation of this question"):
        ri_levi.main([*argv, "--supersedes", "0" * 64])
    # RI's anti-conflation rule (I7) holds through the adapter: a test run alone is not exact proof
    bad = [("EMPIRICAL_PROTOCOL" if v == "EXACT_ARITHMETIC" else v) for v in argv]
    with pytest.raises(RIError):
        ri_levi.main(bad)
