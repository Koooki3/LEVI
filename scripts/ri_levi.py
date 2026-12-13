#!/usr/bin/env python3
"""LEVI's adapter for Research Infrastructure (RI), the research half of the EI+RI workflow
(docs/RESEARCH_WORKFLOW.md). EI records how a change was checked; RI records what a measurement
showed, against a threshold written down before the measurement.

    uv sync --group dev --group research
    .venv/bin/python scripts/ri_levi.py init
    .venv/bin/python scripts/ri_levi.py claim --question Q --prediction P --falsifier F \
        --alternative A --metric wall_s --unit s --direction min --support 0.05 --oppose -0.05 \
        --base <sha> --candidate <sha> --pairs 6 [--value-regex RX] [--again REASON] \
        -- <command with {tree} {python}>
    .venv/bin/python scripts/ri_levi.py attest --question Q --subject S --artifact <sha>:<path> \
        --kind EXACT_ARITHMETIC --verifier <test id> --engineering E1_LOGGED \
        --validity M2_EXACT_CERTIFIED [--covers <path>] [--log <file>] [--supersedes <id>]
    .venv/bin/python scripts/ri_levi.py status

``claim`` writes the plan into the ledger first: metric, direction, thresholds, and the sha256 of a
specification naming both commits and trees, the command, the counts, the method files, EI's
``ewk.py`` and the dependency set. A metric already measured on the same two trees for the same
question needs ``--again`` with a reason, and every claim lists the earlier attempts. Then both
commits are exported with ``git archive`` and the command runs in each, alternating which goes first,
every run through EI's ``ewk.py run``, under an interpreter that has this checkout's dependencies but
not the LEVI project and a PATH without other virtual environments, so ``levi``, ``scripts`` and
``tests`` can only come from the export (checked before the first run). RI freezes the numbers, the specification and the evidence's sha256 as a
campaign, scores them with a look-up evaluator in a resource-limited child interpreter, and the
verdict follows from the plan: SUPPORTS when the aggregated paired effect reaches ``--support``,
OPPOSES at or below ``--oppose``, else INCONCLUSIVE.

The ledger and the operator key live in ``LEVI_RI_HOME`` (default: ``lab/ri`` of the main checkout,
git-ignored). The key file is never printed; ``scripts/agent_guard.py`` refuses commands that name it.
It authenticates receipts; it is not a boundary against an agent that runs this script, nor between
people sharing one OS account. Frozen and held-out data are not registered here.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import importlib.metadata
import io
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import sysconfig
import tarfile
import time
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
EWK = ROOT / ".claude" / "skills" / "engineering-workflow" / "scripts" / "ewk.py"
KEY_NAME, KEY_BYTES = "ri-operator.key", 32
AGGREGATE = {
    "min": "min_paired_signed_effect",
    "mean": "mean_paired_signed_effect",
    "median": "median_paired_signed_effect",
}
# RI 0d510359 discovery._scientific_verdict: any other disposition makes the verdict INVALID
SCORED = {"PROMOTED", "RECORDED", "EVALUATED_ONLY", "REPRODUCED"}
# The evaluator RI runs in its child interpreter: it only looks the measured value up.
LOOKUP = b"def score(config, dataset, seed):\n    return dataset['values'][str(seed)][config['arm']]\n"
# Where each importable top-level name of an export resolves, printed as JSON by the arm's interpreter.
PROBE = """import importlib.util, json, sys
out = {}
for name in sys.argv[1:]:
    spec = importlib.util.find_spec(name)
    out[name] = [] if spec is None else [spec.origin or "", *(spec.submodule_search_locations or [])]
print(json.dumps(out))
"""
# The adapter writes this marker last in a plan's discriminator (a --discriminator may not contain it).
SPEC_RX = re.compile(r"\[levi-spec ([0-9a-f]{64}); trees ([0-9a-f]+)\.\.([0-9a-f]+)\]$")


def home() -> Path:
    if os.environ.get("LEVI_RI_HOME"):
        return Path(os.environ["LEVI_RI_HOME"]).resolve()
    common = _git(ROOT, "rev-parse", "--path-format=absolute", "--git-common-dir")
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


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _make_key(key: Path) -> None:
    # If another process made the key meanwhile, the link fails and that key is kept.
    tmp = key.with_name(f".{KEY_NAME}.{os.getpid()}.tmp")
    try:
        with os.fdopen(
            os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb"
        ) as stream:
            stream.write(secrets.token_bytes(KEY_BYTES))
            stream.flush()
            os.fsync(stream.fileno())
        with contextlib.suppress(FileExistsError):
            os.link(tmp, key)
        directory = os.open(key.parent, os.O_RDONLY)
        try:
            os.fsync(directory)  # the link itself survives a crash
        finally:
            os.close(directory)
    finally:
        tmp.unlink(missing_ok=True)


def init(where: Path) -> tuple[Path, Path]:
    r = _ri()
    where.mkdir(parents=True, exist_ok=True)
    key = where / KEY_NAME
    if not key.exists():
        _make_key(key)
    if key.stat().st_size != KEY_BYTES:
        raise SystemExit(
            f"{key} is not {KEY_BYTES} bytes (an interrupted init?): move it aside and run init"
        )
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


def _show(repo: Path, commit: str, path: str) -> bytes:
    return subprocess.run(
        ["git", "-C", str(repo), "show", f"{commit}:{path}"],
        check=True,
        capture_output=True,
    ).stdout


def _export(repo: Path, full: str, tree: str, target: Path) -> None:
    # A repository of its own, so that EI's state check describes the measured tree and not the
    # checkout around LEVI_RI_HOME.
    target.mkdir(parents=True)
    archive = subprocess.run(
        ["git", "-C", str(repo), "archive", "--format=tar", full],
        check=True,
        capture_output=True,
    ).stdout
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        tar.extractall(target, filter="data")
    _git(target, "init", "-q")
    _git(target, "add", "-A", "-f", ".")
    _git(target, "-c", "user.name=ri", "-c", "user.email=ri@localhost", "commit", "-q",
         "--no-verify", "-m", full)  # fmt: skip
    if _git(target, "rev-parse", "HEAD^{tree}") != tree:
        raise SystemExit(
            f"the exported tree of {full[:8]} differs from the commit's tree"
        )


def _environment(where: Path) -> Path:
    # The .pth line adds the dependency directories as plain paths: .pth files there, the editable
    # install's among them, are not processed, so levi, scripts and tests come only from PYTHONPATH.
    subprocess.run(
        [sys.executable, "-m", "venv", "--without-pip", str(where)],
        check=True,
        capture_output=True,
    )
    python = where / "bin" / "python"
    site = subprocess.run(
        [
            str(python),
            "-I",
            "-c",
            "import sysconfig; print(sysconfig.get_path('purelib'))",
        ],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    dirs = dict.fromkeys(sysconfig.get_path(n) for n in ("purelib", "platlib"))
    Path(site, "levi-ri-dependencies.pth").write_text("".join(f"{d}\n" for d in dirs))
    return python


def _in_venv(directory: str | Path) -> bool:
    # Not resolved: a venv's python is a link out of it.
    return (Path(directory).absolute().parent / "pyvenv.cfg").exists()


def _arm_env(tree: Path, python: Path) -> dict[str, str]:
    # A console script in another venv (pytest, levi) would run that venv's code, the checkout's
    # editable install included.
    keep = [
        d for d in os.environ.get("PATH", "").split(os.pathsep) if d and not _in_venv(d)
    ]
    return dict(os.environ, PYTHONPATH=str(tree), VIRTUAL_ENV=str(python.parent.parent),
                PATH=os.pathsep.join([str(python.parent), *keep]))  # fmt: skip


def _check_program(command: list[str]) -> None:
    # A program in a venv's bin directory runs that venv's Python, not the export.
    program = command[0]
    if "{" in program:
        return
    found = program if os.sep in program else shutil.which(program)
    if found and _in_venv(Path(found).parent):
        raise SystemExit(
            f"{program} runs from a virtual environment ({found}); measure it as "
            "'{python}' -m <module> or '{python}' <script>"
        )


def _check_imports(python: Path, trees: dict[str, Path]) -> None:
    # A name that resolves outside the arm's export would measure other code under this commit's name.
    names = sorted(
        {
            p.name
            for tree in trees.values()
            for p in tree.iterdir()
            if p.is_dir()
            and p.name.isidentifier()
            and (next(p.glob("*.py"), None) or next(p.glob("*/*.py"), None))
        }
    )
    for arm, tree in trees.items():
        out = subprocess.run(
            [str(python), "-c", PROBE, *names],
            cwd=tree,
            env=_arm_env(tree, python),
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        if out.returncode:
            raise SystemExit(f"{arm}: the import probe failed: {out.stderr[-500:]}")
        root = os.path.realpath(tree) + os.sep
        leaks = {
            name: outside
            for name, places in json.loads(out.stdout).items()
            if (
                outside := [
                    p for p in places if p and not os.path.realpath(p).startswith(root)
                ]
            )
        }
        if leaks:
            raise SystemExit(
                f"{arm}: imports resolve outside the exported commit: {leaks}"
            )


def _stop(proc: subprocess.Popen) -> None:
    # ewk starts the command in a session of its own and leaves it running when ewk itself is stopped.
    try:
        children = (
            Path(f"/proc/{proc.pid}/task/{proc.pid}/children").read_text().split()
        )
    except OSError:
        children = []
    for pid in [*map(int, children), proc.pid]:
        with contextlib.suppress(OSError):
            os.killpg(pid, signal.SIGKILL)
    proc.wait()


def _run(argv: list[str], env: dict[str, str]) -> None:
    proc = subprocess.Popen(
        argv, env=env, stdout=subprocess.DEVNULL, start_new_session=True
    )
    try:
        proc.wait()
    except BaseException:
        _stop(proc)
        raise


def _why(rec: dict | None) -> str:
    if rec is None:
        return "ewk wrote no record"
    tail = " | ".join(rec.get("output_tail", "").strip().splitlines()[-3:])
    note = f", {rec['note']}" if rec.get("note") else ""
    return f"exit {rec['exit_code']}, {rec['status']}{note}" + (
        f": {tail}" if tail else ""
    )


def measure(
    argv: list[str],
    trees: dict[str, Path],
    pairs: int,
    evidence: Path,
    *,
    python: Path,
    regex: str | None,
    timeout: int,
    warmup: int,
) -> dict[str, dict[str, float]]:
    pattern = re.compile(regex) if regex else None
    order = [(f"warmup{n}", arm) for n in range(warmup) for arm in trees]
    for n in range(pairs):
        order += [
            (str(n), arm) for arm in (list(trees) if n % 2 == 0 else list(trees)[::-1])
        ]
    values: dict[str, dict[str, float]] = {}
    for pair, arm in order:
        tree, run_id = trees[arm], f"{arm}-{pair}"
        cmd = [
            p.replace("{tree}", str(tree)).replace("{python}", str(python))
            for p in argv
        ]
        _run([sys.executable, str(EWK), "run", "--evidence", str(evidence), "--id", run_id,
              "--repo", str(tree), "--timeout", str(timeout), "--", *cmd],
             _arm_env(tree, python))  # fmt: skip
        records = json.loads(evidence.read_text(encoding="utf-8"))["records"]
        rec = next((r for r in reversed(records) if r["id"] == run_id), None)
        if rec is None or rec["status"] != "PASS":
            raise SystemExit(f"{arm} run {pair} did not pass: {_why(rec)}")
        if pair.startswith("warmup"):
            continue
        if pattern is None:
            value = float(rec["duration_s"])
        else:
            found = pattern.search(rec["output_tail"])
            if found is None:
                raise SystemExit(
                    f"{arm} run {pair}: --value-regex found nothing in the output tail"
                )
            value = float(found.group(1))
        values.setdefault(pair, {})[arm] = value
    return values


def _method_files(command: list[str], extra: list[str]) -> dict[str, str]:
    # A relative path runs inside the export, where the tree hash already binds it.
    files = {}
    for part in [*command, *extra]:
        path = Path(part)
        if "{" not in part and path.is_absolute() and path.is_file():
            files[part] = _sha256(path.read_bytes())
    missing = [f for f in extra if f not in files]
    if missing:
        raise SystemExit(
            f"--method-file needs absolute paths of existing files: {missing}"
        )
    return files


def _dependencies() -> str:
    names = sorted(
        {
            f"{d.metadata['Name']}=={d.version}"
            for d in importlib.metadata.distributions()
        }
    )
    return _sha256("\n".join(names).encode())


def plans(discovery, question: str) -> list[dict]:
    verdicts = {
        r["plan"]: r["verdict"]
        for r in discovery.records(question)
        if r["kind"] == "assessment"
    }
    out = []
    for p in discovery.plan_states(question):
        spec = SPEC_RX.search(p["discriminator"])
        out.append({"plan": p["id"], "hypothesis": p["hypothesis"], "task": p["task"],
                    "metric": (p.get("validation") or {}).get("metric"), "state": p["state"],
                    "verdict": verdicts.get(p["id"]), "trees": [spec[2], spec[3]] if spec else None})  # fmt: skip
    return out


def verdict(observation: dict, aggregate: str, support: float, oppose: float) -> str:
    # Computed here too: assess refuses a verdict that differs from RI's.
    effects = observation["signed_effect"]
    if observation["disposition"] not in SCORED or not effects:
        return "INVALID"
    low, high = (
        (effects["min"], effects["max"])
        if aggregate == "min"
        else (effects[aggregate],) * 2
    )
    return (
        "SUPPORTS"
        if low >= support
        else "OPPOSES"
        if high <= oppose
        else "INCONCLUSIVE"
    )


def _spec(
    a: argparse.Namespace,
    shas: dict[str, str],
    trees: dict[str, str],
    method: dict[str, str],
) -> dict:
    return {
        "commits": shas,
        "trees": trees,
        "command": a.command,
        "pairs": a.pairs,
        "warmup": a.warmup,
        "timeout": a.timeout,
        "aggregate": a.aggregate,
        "value_regex": a.value_regex,
        "metric": [a.metric, a.unit, a.direction, a.support, a.oppose],
        "method_files": method,
        "ewk_sha256": _sha256(EWK.read_bytes()),
        "python": [sys.version, _dependencies()],
    }


def _earlier_attempts(
    discovery, question: str, a: argparse.Namespace, pair: list[str]
) -> list[dict]:
    # Repeats are found by question, metric and trees: rewording the hypothesis is not a new test.
    earlier = [p for p in plans(discovery, question) if p["metric"] == a.metric]
    same = [p["plan"] for p in earlier if p["trees"] == pair]
    if same and not a.again:
        raise SystemExit(
            f"{a.metric} was already measured on these two trees for this question (plans {same}); "
            "a new attempt needs --again '<reason>' and is listed with the earlier ones"
        )
    return earlier


def _warn_unfinished_work(where: Path) -> None:
    stale = sorted(p.name for p in (where / "work").glob("*"))
    if stale:
        print(
            f"ri_levi: work directories of unfinished claims: {stale}", file=sys.stderr
        )


def _register_plan(
    r: SimpleNamespace,
    discovery,
    question: str,
    hypothesis: str,
    a: argparse.Namespace,
    task: str,
    spec_sha: str,
    pair: list[str],
    aggregation,
) -> str:
    # The plan, its thresholds and the specification's digest are in the ledger before anything runs.
    return discovery.plan(
        question,
        r.discovery.ResearchPlan(
            hypothesis,
            task + (f"; again: {a.again}" if a.again else ""),
            f"{a.discriminator or 'paired ' + a.metric} [levi-spec {spec_sha}; trees {pair[0]}..{pair[1]}]",
            "validation",
            0.5,
            0.5,
            max(30_000, (2 * a.pairs + 2 * a.warmup) * a.timeout * 1000),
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


def _measure_arms(
    a: argparse.Namespace,
    where: Path,
    shas: dict[str, str],
    trees: dict[str, str],
    method: dict[str, str],
    stamp: str,
    plan: str,
) -> tuple[dict, Path]:
    work = where / "work" / f"{stamp}-{plan[:12]}"
    evidence = where / "evidence" / f"{stamp}-{plan[:12]}.json"
    evidence.parent.mkdir(parents=True, exist_ok=True)
    try:
        exports = {"base": work / "base", "candidate": work / "candidate"}
        for arm, target in exports.items():
            _export(a.repo, shas[arm], trees[arm], target)
        python = _environment(work / "env")
        _check_imports(python, exports)
        values = measure(a.command, exports, a.pairs, evidence, python=python,
                         regex=a.value_regex, timeout=a.timeout, warmup=a.warmup)  # fmt: skip
    finally:
        shutil.rmtree(work, ignore_errors=True)
    if _method_files(a.command, a.method_file) != method:
        raise SystemExit("a method file changed during the measurement")
    return values, evidence


def _run_campaign(
    r: SimpleNamespace,
    campaigns,
    discovery,
    key: bytes,
    a: argparse.Namespace,
    *,
    question: str,
    hypothesis: str,
    plan: str,
    aggregation,
    dataset: bytes,
    shas: dict[str, str],
    pair: list[str],
    stamp: str,
) -> tuple[str, str]:
    canonical = r.contracts.canonical
    seeds = tuple(range(a.pairs))
    # One family per question, metric and pair of trees: RI refuses an overlapping split in a family,
    # so a repetition without --again is refused by RI as well as above.
    family = f"levi-claim-{question[:12]}-{_sha256(a.metric.encode())[:8]}-{pair[0][:12]}-{pair[1][:12]}"
    split = campaigns.register_split(
        key,
        family=family + (f"-again-{stamp}" if a.again else ""),
        split_name=f"{stamp}-{plan[:12]}",
        dataset=dataset,
        seeds=seeds,
        sealed=False,
        exposure_mode="OPEN_REPLAY",
    )
    initial, candidate = (
        canonical({"arm": arm}).encode() for arm in ("base", "candidate")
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
        campaign,
        candidate,
        a.prediction,
        expected=r.contracts.digest(initial),
        expected_revision=0,
    )
    discovery.bind_trial(question, plan, trial)
    run = r.runner.execute(
        campaigns, trial, "levi-ri-claim", key, r.contracts.digest(LOOKUP)
    )["run"]
    return trial, run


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
    shas = {arm: _git(a.repo, "rev-parse", "--verify", f"{ref}^{{commit}}")
            for arm, ref in (("base", a.base), ("candidate", a.candidate))}  # fmt: skip
    trees = {
        arm: _git(a.repo, "rev-parse", f"{full}^{{tree}}") for arm, full in shas.items()
    }
    method = _method_files(a.command, a.method_file)
    spec = _spec(a, shas, trees, method)
    spec_sha = _sha256(r.contracts.canonical(spec).encode())
    pair = [trees["base"], trees["candidate"]]
    earlier = _earlier_attempts(discovery, question, a, pair)
    stamp = time.strftime("%Y%m%dT%H%M%S") + f"-{secrets.token_hex(3)}"
    _warn_unfinished_work(where)
    task = (
        f"{a.task or a.metric}: {shas['base'][:12]}..{shas['candidate'][:12]} @ {stamp}"
    )
    plan = _register_plan(
        r, discovery, question, hypothesis, a, task, spec_sha, pair, aggregation
    )
    values, evidence = _measure_arms(a, where, shas, trees, method, stamp, plan)
    dataset = r.contracts.canonical(
        {
            "values": values,
            "spec": spec,
            "spec_sha256": spec_sha,
            "evidence_sha256": _sha256(evidence.read_bytes()),
            "evidence_file": evidence.name,
        }
    ).encode()
    trial, run = _run_campaign(r, campaigns, discovery, key, a, question=question, hypothesis=hypothesis,
                               plan=plan, aggregation=aggregation, dataset=dataset, shas=shas, pair=pair,
                               stamp=stamp)  # fmt: skip
    observation = discovery.observe_run(
        question, trial, run, key, f"{a.metric}: {a.pairs} paired runs via ewk"
    )
    observed = next(x for x in discovery.records(question) if x["id"] == observation)
    decided = verdict(observed, a.aggregate, a.support, a.oppose)
    effects = observed["signed_effect"] or {}
    history = ", ".join(
        f"{p['plan'][:12]} {p['verdict'] or p['state']}" for p in earlier[-10:]
    )
    assessment = discovery.assess(
        question,
        plan,
        decided,
        f"{a.aggregate} paired signed effect = {effects.get(a.aggregate)}; attempt "
        f"{len(earlier) + 1} of {a.metric} in this question"
        + (f" (earlier: {history})" if history else "")
        + (f"; again: {a.again}" if a.again else ""),
        [observation],
    )
    return {
        "verdict": decided,
        "effect": effects,
        "attempt": len(earlier) + 1,
        "earlier": earlier,
        "question": question,
        "plan": plan,
        "spec_sha256": spec_sha,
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
    discovery = r.discovery.Discovery(ledger)
    ref, _, path = a.artifact.partition(":")
    full = _git(a.repo, "rev-parse", "--verify", f"{ref}^{{commit}}")
    parts = [f"commit {full} tree {_git(a.repo, 'rev-parse', f'{full}^{{tree}}')}"]
    parts += [f"covers {p} {_sha256(_show(a.repo, full, p))}" for p in a.covers]
    parts += [f"log {Path(f).name} {_sha256(Path(f).read_bytes())}" for f in a.log]
    question = ledger.question(a.question)
    if a.supersedes:
        kinds = {x["id"]: x["kind"] for x in discovery.records(question)}
        if kinds.get(a.supersedes) != "verification_attestation":
            raise SystemExit(f"{a.supersedes} is not an attestation of this question")
        parts.append(f"supersedes {a.supersedes}")
    note = "; ".join([*parts, a.note] if a.note else parts)
    if len(note) > 1024:
        raise SystemExit(
            f"the note would be {len(note)} characters; RI keeps at most 1024"
        )
    record = r.contracts.VerificationAttestation(
        a.subject,
        _sha256(_show(a.repo, full, path)),
        a.kind,
        tuple(a.verifier),
        tuple(a.assumption),
        a.semantic_bridge_complete,
        r.contracts.EngineeringTier(a.engineering),
        r.contracts.ValidityTier(a.validity),
        r.contracts.NoveltyTier(a.novelty),
        note,
    )
    return {
        "attestation": discovery.record_attestation(question, record),
        "question": question,
        "artifact": f"{full}:{path}",
        "artifact_sha256": record.artifact_sha256,
        "note": note,
    }


def status() -> dict:
    r = _ri()
    where = home()
    ledger_path, _ = init(where)
    ledger = r.ledger.Ledger(ledger_path)
    discovery = r.discovery.Discovery(ledger)
    out = (
        ledger.status()
    )  # its "trials" are RI campaign trials; a claim's state is in "plans"
    out["plans"] = {q["id"]: plans(discovery, q["id"]) for q in out["questions"]}
    out["unfinished_work"] = sorted(p.name for p in (where / "work").glob("*"))
    return out


REPO_HELP = (
    "git repository whose commits are measured or attested (default: this checkout)"
)


def _stopped(signum: int, _frame: object) -> None:
    raise SystemExit(f"stopped by signal {signum}")


def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = ap.add_subparsers(dest="op", required=True)
    sub.add_parser(
        "init",
        help="make the ledger and the operator key in LEVI_RI_HOME (kept if present)",
    )
    sub.add_parser(
        "status", help="questions, hypotheses, every plan with its state and verdict"
    )
    c = sub.add_parser(
        "claim",
        help="preregister a threshold, measure two commits through EI, let RI decide",
    )
    for name in ("question", "prediction", "falsifier", "alternative", "metric", "unit", "base",
                 "candidate"):  # fmt: skip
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
    c.add_argument("--pairs", type=int, default=6, help="2 to 64")
    c.add_argument("--warmup", type=int, default=1)
    c.add_argument("--timeout", type=int, default=300, help="seconds per run")
    c.add_argument(
        "--value-regex",
        help="take the value from the output tail (first group) instead of time",
    )
    c.add_argument("--method-file", action="append", default=[],
                   help="absolute path of a file the method reads besides the command (repeatable)")  # fmt: skip
    c.add_argument(
        "--again",
        help="why the same metric is measured on the same two trees again for this question",
    )
    c.add_argument("--task")
    c.add_argument("--repo", type=Path, default=ROOT, help=REPO_HELP)
    c.add_argument("--discriminator")
    c.add_argument("command", nargs=argparse.REMAINDER)
    t = sub.add_parser(
        "attest", help="record how an invariant or claim was verified (E, M, N axes)"
    )
    for name in ("question", "subject", "artifact", "kind", "engineering", "validity"):
        t.add_argument(f"--{name}", required=True)
    t.add_argument("--verifier", action="append", required=True)
    t.add_argument("--assumption", action="append", default=[])
    t.add_argument(
        "--covers",
        action="append",
        default=[],
        help="implementation file the check covers",
    )
    t.add_argument(
        "--log",
        action="append",
        default=[],
        help="run log of the verifier (its sha256 is kept)",
    )
    t.add_argument("--supersedes", help="id of the attestation this one corrects")
    t.add_argument("--novelty", default="N0_UNREVIEWED")
    t.add_argument("--semantic-bridge-complete", action="store_true")
    t.add_argument("--note", default="")
    t.add_argument("--repo", type=Path, default=ROOT, help=REPO_HELP)
    return ap


def main(argv: list[str] | None = None) -> int:
    ap = _parser()
    a = ap.parse_args(argv)
    if a.op == "init":
        ledger, key = init(home())
        out = {"ledger": str(ledger), "key": str(key)}
    elif a.op == "status":
        out = status()
    elif a.op == "claim":
        a.command = a.command[1:] if a.command[:1] == ["--"] else a.command
        if (
            not a.command
            or not 2 <= a.pairs <= 64
            or a.warmup < 0
            or a.timeout < 1
            or (2 * a.pairs + 2 * a.warmup) * a.timeout > 86_400
            or not a.support > 0 > a.oppose
            or "[levi-spec" in (a.discriminator or "")
        ):
            ap.error("claim needs a command after --, 2 <= --pairs <= 64, --warmup >= 0, "
                     "(2 pairs + 2 warmup) x --timeout <= 86400 s, --support > 0 > --oppose, no '[levi-spec' "
                     "in --discriminator")  # fmt: skip
        try:
            if a.value_regex and re.compile(a.value_regex).groups < 1:
                ap.error(
                    "--value-regex needs a capturing group: the value is its first group"
                )
        except re.error as error:
            ap.error(f"--value-regex does not compile: {error}")
        _check_program(a.command)
        previous = signal.signal(signal.SIGTERM, _stopped)
        try:
            out = claim(a)
        finally:
            signal.signal(signal.SIGTERM, previous)
    else:
        out = attest(a)
    print(json.dumps(out, indent=2, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
