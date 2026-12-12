#!/usr/bin/env python3
"""LEVI's adapter for Research Infrastructure (RI), the research half of the EI+RI workflow
(docs/RESEARCH_WORKFLOW.md). EI records how a change was checked; RI records what a measurement
showed, against a threshold written down before the measurement.

    uv sync --group dev --group research
    .venv/bin/python scripts/ri_levi.py init
    .venv/bin/python scripts/ri_levi.py claim --question Q --prediction P --falsifier F \
        --alternative A --metric wall_s --unit s --direction min --support 0.05 --oppose -0.05 \
        --base <sha> --candidate <sha> --pairs 6 [--value-regex RX] -- <command with {tree} {python}>
    .venv/bin/python scripts/ri_levi.py attest --question Q --subject S --artifact <sha>:<path> \
        --kind EXACT_ARITHMETIC --verifier <test id> --engineering E1_LOGGED --validity M2_EXACT_CERTIFIED
    .venv/bin/python scripts/ri_levi.py status

``claim`` writes the plan (metric, direction, support and oppose thresholds) into the ledger first,
then exports both commits with ``git archive`` and runs the command in each, alternating which goes
first, every run through EI's ``ewk.py run`` (exit code, duration, output tail and inputs in one
evidence file). RI then freezes that evidence's numbers and sha256 as a campaign, scores it with a
look-up evaluator in its own sandboxed runner, and the verdict follows from the plan: SUPPORTS when the
aggregated paired effect reaches ``--support``, OPPOSES at or below ``--oppose``, else INCONCLUSIVE.
The value of a run is EI's ``duration_s`` (it includes EI's git state check, the same for both arms)
or the first group of ``--value-regex`` in its output tail.

The ledger and the operator key live in ``LEVI_RI_HOME`` (default: ``lab/ri`` of the main checkout,
git-ignored). The key file ``ri-operator.key`` is never printed; ``scripts/agent_guard.py`` refuses
commands that name it. It authenticates receipts; it is not a boundary against an agent that runs
this script. Frozen and held-out data are not registered here.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tarfile
import time
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
EWK = ROOT / ".claude" / "skills" / "engineering-workflow" / "scripts" / "ewk.py"
KEY_NAME = "ri-operator.key"
AGGREGATE = {
    "min": "min_paired_signed_effect",
    "mean": "mean_paired_signed_effect",
    "median": "median_paired_signed_effect",
}
# The evaluator RI runs in its child interpreter: it only looks the measured value up.
LOOKUP = b"def score(config, dataset, seed):\n    return dataset['values'][str(seed)][config['arm']]\n"


def home() -> Path:
    if os.environ.get("LEVI_RI_HOME"):
        return Path(os.environ["LEVI_RI_HOME"]).resolve()
    common = subprocess.run(
        [
            "git",
            "-C",
            str(ROOT),
            "rev-parse",
            "--path-format=absolute",
            "--git-common-dir",
        ],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    return Path(common).parent / "lab" / "ri"


def _ri() -> SimpleNamespace:
    try:
        from ri import campaign, campaign_runner, contracts, discovery, ledger
    except ImportError:
        raise SystemExit(
            "RI is not installed: uv sync --group dev --group research"
        ) from None
    return SimpleNamespace(
        campaign=campaign,
        runner=campaign_runner,
        contracts=contracts,
        discovery=discovery,
        ledger=ledger,
    )


def init(where: Path) -> tuple[Path, Path]:
    """The ledger and the key, made once (an existing key is kept, never rewritten)."""
    r = _ri()
    where.mkdir(parents=True, exist_ok=True)
    key = where / KEY_NAME
    if not key.exists():
        with os.fdopen(
            os.open(key, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb"
        ) as stream:
            stream.write(secrets.token_bytes(32))
    ledger = where / "ledger.sqlite3"
    r.ledger.Ledger(ledger).init("algorithm")
    return ledger, key


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "core.hooksPath=/dev/null", "-C", str(cwd), *args],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _export(sha: str, target: Path) -> str:
    """The commit's files in ``target``, a repository of their own with one commit, so that EI's
    state check describes the measured tree and not the checkout around ``LEVI_RI_HOME``. Its tree
    hash must equal the commit's: the measured files are exactly that commit. Returns the full sha."""
    full = _git(ROOT, "rev-parse", "--verify", f"{sha}^{{commit}}")
    target.mkdir(parents=True)
    archive = subprocess.run(
        ["git", "-C", str(ROOT), "archive", "--format=tar", full],
        check=True,
        capture_output=True,
    ).stdout
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        tar.extractall(target, filter="data")
    _git(target, "init", "-q")
    _git(target, "add", "-A", "-f", ".")
    _git(
        target,
        "-c",
        "user.name=ri",
        "-c",
        "user.email=ri@localhost",
        "commit",
        "-q",
        "--no-verify",
        "-m",
        full,
    )
    if _git(target, "rev-parse", "HEAD^{tree}") != _git(
        ROOT, "rev-parse", f"{full}^{{tree}}"
    ):
        raise SystemExit(
            f"the exported tree of {full[:8]} differs from the commit's tree"
        )
    return full


def measure(
    argv: list[str],
    trees: dict[str, Path],
    pairs: int,
    evidence: Path,
    *,
    regex: str | None,
    timeout: int,
    warmup: int,
) -> dict[str, dict[str, float]]:
    """Run ``argv`` in each tree through ``ewk.py run``, alternating which arm goes first; returns
    {pair: {arm: value}} read back from the evidence file."""
    pattern = re.compile(regex) if regex else None
    order = []
    for n in range(warmup):
        order += [(f"warmup{n}", arm) for arm in trees]
    for n in range(pairs):
        arms = list(trees) if n % 2 == 0 else list(trees)[::-1]
        order += [(str(n), arm) for arm in arms]
    for pair, arm in order:
        tree = trees[arm]
        cmd = [
            part.replace("{tree}", str(tree)).replace("{python}", sys.executable)
            for part in argv
        ]
        env = dict(os.environ, PYTHONPATH=str(tree))
        subprocess.run(
            [
                sys.executable,
                str(EWK),
                "run",
                "--evidence",
                str(evidence),
                "--id",
                f"{arm}-{pair}",
                "--repo",
                str(tree),
                "--timeout",
                str(timeout),
                "--",
                *cmd,
            ],
            env=env,
            stdout=subprocess.DEVNULL,
            check=False,
        )
    runs = {
        rec["id"]: rec
        for rec in json.loads(evidence.read_text(encoding="utf-8"))["records"]
    }
    values: dict[str, dict[str, float]] = {}
    for n in range(pairs):
        for arm in trees:
            rec = runs.get(f"{arm}-{n}")
            if rec is None or rec["status"] != "PASS":
                raise SystemExit(
                    f"{arm} run {n} did not pass: {rec and rec['note'] or 'no record'}"
                )
            if pattern is None:
                value = float(rec["duration_s"])
            else:
                found = pattern.search(rec["output_tail"])
                if found is None:
                    raise SystemExit(
                        f"{arm} run {n}: --value-regex found nothing in the output tail"
                    )
                value = float(found.group(1))
            values.setdefault(str(n), {})[arm] = value
    return values


def claim(a: argparse.Namespace) -> dict:
    r = _ri()
    where = home()
    ledger_path, key_path = init(where)
    key = key_path.read_bytes()
    ledger = r.ledger.Ledger(ledger_path)
    campaigns, discovery = r.campaign.Campaigns(ledger), r.discovery.Discovery(ledger)
    question = ledger.question(a.question)
    hypothesis = ledger.hypothesis(question, a.prediction, a.falsifier, a.alternative)
    aggregation = AGGREGATE[a.aggregate]
    # Every claim is its own preregistration and its own data: the same claim made again is a new
    # plan and a new split (RI keys both by content, and refuses overlapping splits of one family).
    stamp = time.strftime("%Y%m%dT%H%M%S") + f"-{secrets.token_hex(3)}"
    # The plan and its thresholds are in the ledger before anything is measured.
    plan = discovery.plan(
        question,
        r.discovery.ResearchPlan(
            hypothesis,
            f"{a.task or a.metric} @ {stamp}",
            a.discriminator or f"paired {a.metric}",
            "validation",
            0.5,
            0.5,
            max(1, a.pairs * a.timeout * 2000),
        ),
        validation=r.discovery.ValidationContract(
            a.metric,
            a.support,
            a.oppose,
            unit=a.unit,
            direction=a.direction,
            aggregation=aggregation,
        ),
    )
    work = where / "work" / f"{stamp}-{plan[:12]}"
    evidence = where / "evidence" / f"{stamp}-{plan[:12]}.json"
    evidence.parent.mkdir(parents=True, exist_ok=True)
    try:
        trees = {"base": work / "base", "candidate": work / "candidate"}
        shas = {
            arm: _export(sha, trees[arm])
            for arm, sha in (("base", a.base), ("candidate", a.candidate))
        }
        values = measure(
            a.command,
            trees,
            a.pairs,
            evidence,
            regex=a.value_regex,
            timeout=a.timeout,
            warmup=a.warmup,
        )
    finally:
        shutil.rmtree(work, ignore_errors=True)
    canonical, digest = r.contracts.canonical, r.contracts.digest
    dataset = canonical(
        {
            "values": values,
            "commits": shas,
            "command": a.command,
            "metric": a.metric,
            "value_regex": a.value_regex,
            # A measuring script outside the trees is part of the method: bind its bytes too.
            "command_files": {
                part: hashlib.sha256(Path(part).read_bytes()).hexdigest()
                for part in a.command
                if "{tree}" not in part and Path(part).is_file()
            },
            "evidence_sha256": hashlib.sha256(evidence.read_bytes()).hexdigest(),
            "evidence_file": evidence.name,
        }
    ).encode()
    seeds = tuple(range(a.pairs))
    split = campaigns.register_split(
        key,
        family=f"levi-claim-{stamp}",
        split_name=f"{stamp}-{plan[:12]}",
        dataset=dataset,
        seeds=seeds,
        sealed=False,
        exposure_mode="OPEN_REPLAY",
    )
    initial, candidate = (
        canonical({"arm": "base"}).encode(),
        canonical({"arm": "candidate"}).encode(),
    )
    campaign = campaigns.create(
        hypothesis,
        r.contracts.Protocol(seeds, a.direction, a.support, a.oppose, 1, 60, 30),
        evaluator=LOOKUP,
        dataset=dataset,
        initial=initial,
        key=key,
        budget_ms=120_000,
        deadline=int(time.time()) + 3600,
        sensitivity=r.campaign.Sensitivity.PUBLIC,
        data_purpose=r.campaign.DataPurpose.VALIDATION,
        metric=r.contracts.MetricContract(a.metric, a.unit, a.direction, aggregation),
        split_id=split,
        reason=f"LEVI claim {shas['base'][:8]}..{shas['candidate'][:8]}",
    )
    trial = campaigns.propose(
        campaign, candidate, a.prediction, expected=digest(initial), expected_revision=0
    )
    discovery.bind_trial(question, plan, trial)
    run = r.runner.execute(campaigns, trial, "levi-ri-claim", key, digest(LOOKUP))[
        "run"
    ]
    observation = discovery.observe_run(
        question, trial, run, key, f"{a.metric}: {a.pairs} paired runs via ewk"
    )
    effects = next(x for x in discovery.records(question) if x["id"] == observation)[
        "signed_effect"
    ]
    effect = effects[a.aggregate]
    verdict = (
        "SUPPORTS"
        if effect >= a.support
        else "OPPOSES"
        if effect <= a.oppose
        else "INCONCLUSIVE"
    )
    assessment = discovery.assess(
        question,
        plan,
        verdict,
        f"{a.aggregate} paired signed effect = {effect}",
        [observation],
    )
    return {
        "verdict": verdict,
        "effect": effects,
        "question": question,
        "plan": plan,
        "trial": trial,
        "run": run,
        "observation": observation,
        "assessment": assessment,
        "evidence": str(evidence),
        "commits": shas,
        "values": values,
    }


def attest(a: argparse.Namespace) -> dict:
    r = _ri()
    ledger_path, _ = init(home())
    ledger = r.ledger.Ledger(ledger_path)
    sha, _, path = a.artifact.partition(":")
    blob = subprocess.run(
        ["git", "-C", str(ROOT), "show", f"{sha}:{path}"],
        check=True,
        capture_output=True,
    ).stdout
    question = ledger.question(a.question)
    record = r.contracts.VerificationAttestation(
        a.subject,
        hashlib.sha256(blob).hexdigest(),
        a.kind,
        tuple(a.verifier),
        tuple(a.assumption),
        a.semantic_bridge_complete,
        r.contracts.EngineeringTier(a.engineering),
        r.contracts.ValidityTier(a.validity),
        r.contracts.NoveltyTier(a.novelty),
        a.note,
    )
    return {
        "attestation": r.discovery.Discovery(ledger).record_attestation(
            question, record
        ),
        "question": question,
        "artifact": a.artifact,
        "artifact_sha256": record.artifact_sha256,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = ap.add_subparsers(dest="op", required=True)
    sub.add_parser(
        "init",
        help="make the ledger and the operator key in LEVI_RI_HOME (kept if present)",
    )
    sub.add_parser("status", help="questions, hypotheses and trials in the ledger")
    c = sub.add_parser(
        "claim",
        help="preregister a threshold, measure two commits through EI, let RI decide",
    )
    for name in (
        "question",
        "prediction",
        "falsifier",
        "alternative",
        "metric",
        "unit",
        "base",
        "candidate",
    ):
        c.add_argument(f"--{name}", required=True)
    c.add_argument("--direction", choices=("min", "max"), required=True)
    c.add_argument(
        "--support",
        type=float,
        required=True,
        help="effect at or above it supports (> 0)",
    )
    c.add_argument(
        "--oppose",
        type=float,
        required=True,
        help="effect at or below it opposes (< 0)",
    )
    c.add_argument("--aggregate", choices=tuple(AGGREGATE), default="min")
    c.add_argument("--pairs", type=int, default=6)
    c.add_argument("--warmup", type=int, default=1)
    c.add_argument("--timeout", type=int, default=300, help="seconds per run")
    c.add_argument(
        "--value-regex",
        help="take the value from the output tail (first group) instead of time",
    )
    c.add_argument("--task")
    c.add_argument("--discriminator")
    c.add_argument("command", nargs=argparse.REMAINDER)
    t = sub.add_parser(
        "attest", help="record how an invariant or claim was verified (E, M, N axes)"
    )
    for name in ("question", "subject", "artifact", "kind", "engineering", "validity"):
        t.add_argument(f"--{name}", required=True)
    t.add_argument("--verifier", action="append", required=True)
    t.add_argument("--assumption", action="append", default=[])
    t.add_argument("--novelty", default="N1_KNOWN_REPRODUCTION")
    t.add_argument("--semantic-bridge-complete", action="store_true")
    t.add_argument("--note", default="")
    a = ap.parse_args(argv)
    if a.op == "init":
        ledger, key = init(home())
        out = {"ledger": str(ledger), "key": str(key)}
    elif a.op == "status":
        r = _ri()
        ledger, _ = init(home())
        out = r.ledger.Ledger(ledger).status()
    elif a.op == "claim":
        a.command = a.command[1:] if a.command[:1] == ["--"] else a.command
        if not a.command or a.pairs < 2 or not (a.support > 0 > a.oppose):
            ap.error(
                "claim needs a command after --, --pairs >= 2, --support > 0 > --oppose"
            )
        out = claim(a)
    else:
        out = attest(a)
    print(json.dumps(out, indent=2, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
