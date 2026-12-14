# Research workflow (EI + RI)

[中文](RESEARCH_WORKFLOW.zh-CN.md)

LEVI is developed with two pinned, unmodified upstream tools:

- **EI** (Engineering Infrastructure, `.claude/skills/engineering-workflow/`): how a change was
  checked. `ewk.py run` records a command, its exit code, duration, output tail, the git state of the
  tree it ran in and the hashes of its inputs; `ewk.py guard` runs in CI; `scripts/merge_tier.py`
  records every leg of the merge tier this way.
- **RI** (Research Infrastructure, the `research` dependency group, pinned in `uv.lock`): what a
  measurement showed. A research plan with its metric and thresholds is written into an append-only
  ledger before anything is measured; RI then scores the frozen numbers with a look-up evaluator in a
  child interpreter with resource limits, checks the verdict against the plan, and records how each
  claim was verified (engineering, validity and novelty tiers).

`scripts/ri_levi.py` joins them. Nothing of either tool is edited in this repository.

## When to use which

| You are about to | Use |
|---|---|
| change code, docs or configuration | EI (the `engineering-workflow` skill, `ewk.py run` evidence, the merge tier) |
| write that a change is faster, smaller or better by some number in a decision, a commit message, a report or outside text | `scripts/ri_levi.py claim` first, then cite its verdict (a temporary timing taken while debugging needs no claim) |
| state that an invariant holds, with a proof or exhaustive check | `scripts/ri_levi.py attest` |
| evaluate on a frozen or held-out set | not through RI yet: the existing rules for those sets apply |

## Setup

```sh
scripts/dev-env.sh                      # uv sync --group dev --group research, bun install
.venv/bin/python scripts/ri_levi.py init
```

The ledger (`ledger.sqlite3`), RI's receipts and the EI evidence of every claim live in
`LEVI_RI_HOME`; the default is `lab/ri` of the main checkout, which git ignores. `init` also makes the
operator key `ri-operator.key` (32 random bytes, mode 0600, written whole or not at all, kept if it
exists; a key of another size is refused, never replaced). It authenticates RI's receipts; nothing
prints it, and `scripts/agent_guard.py` refuses commands that name it. `claim` and `attest` work on the
commits of this checkout; `--repo PATH` names another git repository.

## A claim

```sh
.venv/bin/python scripts/ri_levi.py claim \
  --question "Does the guard answer a long script faster?" \
  --prediction "739b13dc answers it faster than 8921d360" \
  --falsifier "it is not faster" --alternative "the difference is noise" \
  --metric wall_s --unit s --direction min --support 0.5 --oppose -0.5 \
  --base 8921d360 --candidate 739b13dc --pairs 6 \
  --value-regex 'seconds ([0-9.]+)' -- '{python}' "$PWD/measure_guard.py" '{tree}'
```

1. Before anything runs, the question, hypothesis and plan go into the ledger: metric, direction,
   `--support` and `--oppose`, `--aggregate` (min, mean or median of the paired effects), and the
   sha256 of a specification naming both commits and trees, the command, `--pairs`, `--warmup`,
   `--timeout`, `--value-regex`, the sha256 of the method files (absolute paths in the command and
   every `--method-file`), EI's `ewk.py`, and the interpreter and dependency set.
2. A metric already measured on the same two trees for the same question is refused unless
   `--again "<reason>"` says why (rewording the hypothesis does not make it a new test). Every claim
   reports its attempt number and the earlier plans of that metric in the question with their
   verdicts, in its output and in the assessment; `status` lists every plan, unfinished ones too.
3. Both commits are exported with `git archive` into repositories of their own; each export's tree
   hash must equal the commit's. `{python}` is a fresh interpreter that has this checkout's installed
   dependencies but not the LEVI project, so `levi`, `scripts` and `tests` resolve only to the
   export (`PYTHONPATH`); a probe checks every top-level package of both exports before the first
   run. A command that starts Python isolated (`-I`) or with a clean environment fails to import
   LEVI instead of measuring this checkout. PATH keeps no other virtual environment's bin directory,
   and a command whose program lives in one is refused before the plan: a console script there
   (`pytest`, `levi`) would run that environment's code; write `'{python}' -m pytest` instead. Both
   arms share this checkout's dependencies.
4. The command runs `--warmup` times per arm, then `--pairs` times per arm, alternating which arm goes
   first, every run through `ewk.py run` with `{tree}` the export. The first run that does not pass
   stops the claim with its exit code and output tail; its plan stays in the ledger, listed as
   unfinished. SIGTERM or Ctrl-C stops the running command and removes the claim's work directory.
5. The value of a run is EI's `duration_s` (it includes EI's git state check, the same for both arms)
   or the first group of `--value-regex` in the output tail. A relative path in the command runs
   inside the export; a method script outside the commits needs an absolute path.
6. The method files are hashed again after the measurement and a change refuses the claim. RI
   freezes the numbers, the specification and the sha256 of the evidence file, scores them and
   records the run, the observation and the assessment. The paired effect is `candidate - base` for
   `--direction max` and `base - candidate` for `min`. With `--aggregate min` the verdict is SUPPORTS
   when every pair reaches `--support` and OPPOSES when every pair is at or below `--oppose`; with
   mean or median that value is compared; otherwise INCONCLUSIVE, and INVALID when RI did not score
   the run. RI refuses a verdict that contradicts the plan.

Cite the verdict, the effect, the attempt number, the plan and assessment ids and the evidence file
in the commit message or report.

Timings on a shared machine are noisy: use at least six pairs, run under `nice -n 19 taskset`, and
prefer `--aggregate min` (every pair must clear the threshold) for a claim others will rely on. A
comparison with a control arm (for example a direct call without LEVI) is a claim whose base is the
control.

For an evaluation round of LEVI itself (moved from `LEVI/lab/AGENTS.md` R10 and R13): every round
has a control arm that does not go through LEVI (same model, decoding, episodes and scoring, never
on the GPU at the same time), recorded as the base of the claim; quality, wall-clock, local and
external tokens (separately) and blocking problems are recorded; the target is labelling quality per
unit time. When a change comes from error analysis on the test set and the gain of the last rounds
is below about 0.02, no further round is opened: wrap up and report. The round procedure is in
`LEVI/lab/levi-hub/manual/experiment-record.md`.

## An attestation

```sh
.venv/bin/python scripts/ri_levi.py attest --question "invariants 2026-12-12" \
  --subject "INV-15: a scaled per-step cap never allows more speed than 10 Hz" \
  --artifact 436b1732:tests/marvel0/test_marvel0_cap_as_written.py \
  --covers levi/marvel0/command.py --log "$PWD/inv15.log" \
  --kind EXACT_ARITHMETIC --verifier tests/marvel0/test_marvel0_cap_as_written.py \
  --engineering E1_LOGGED --validity M2_EXACT_CERTIFIED \
  --assumption "site values of at most four significant digits"
```

The record's note carries the commit and its tree; the record holds the artifact's sha256 at that
commit, and the note the sha256 of every `--covers` file at that commit and of every `--log` file.
`--supersedes <id>` names the record a new one corrects: the ledger only appends. `--novelty` stays
`N0_UNREVIEWED` unless someone has compared the result with the literature.

How LEVI's proof layers map to RI's validity tiers: an exhaustive check over a finite domain (L1) or
every interleaving or crash point of a bounded model (L2) is `EXACT_ARITHMETIC` with
`M2_EXACT_CERTIFIED`, the domain or bounds as assumptions and in the subject; a check on the real
code over sampled inputs (L3) is `EMPIRICAL_PROTOCOL` with `M0_HEURISTIC` or `M1_SOLVER_REPORTED`.
A check that is exhaustive on part of the domain and sampled on the rest is two records. RI refuses
M2 or higher from an empirical verifier alone.

## End-to-end walkthrough

Run `init`, `claim`, `attest`, and `status` against a scratch repository (`LEVI_RI_HOME` and `LEVI_E2E_*` set to temporary paths):

<!-- levi:e2e requires=ri -->
```sh
python scripts/ri_levi.py init
python scripts/ri_levi.py claim --repo "$LEVI_E2E_REPO" \
  --question "doc-e2e sample" \
  --prediction "candidate reads a smaller value than base" \
  --falsifier "candidate is not smaller" \
  --alternative "values are equal" \
  --metric score --unit pts --direction min --support 0.5 --oppose -0.5 \
  --base "$LEVI_E2E_BASE" --candidate "$LEVI_E2E_CAND" \
  --pairs 2 --warmup 0 --value-regex 'value ([0-9.]+)' \
  -- '{python}' -c "print('value', open('value.txt').read())"
python scripts/ri_levi.py attest --repo "$LEVI_E2E_REPO" \
  --question "doc-e2e sample" \
  --subject "doc-e2e sample attestation" \
  --artifact "$LEVI_E2E_CAND:scripts/value.py" \
  --covers scripts/value.py --log "$LEVI_E2E_LOG" \
  --kind EXACT_ARITHMETIC --verifier tests/test_doc_e2e.py \
  --engineering E1_LOGGED --validity M2_EXACT_CERTIFIED \
  --assumption "bounded scratch repository"
python scripts/ri_levi.py status
```

## Updating RI

Change the commit in `pyproject.toml` (`[dependency-groups] research`), run `uv lock` (only RI's
lines may change), run RI's own tests at that commit and `tests/test_ri_levi.py`. RI's
`ri engineering` commands pin a different EI `ewk.py` (sha256 `eea81538…`) than LEVI vendors
(whose sha256 is in `.claude/skills/engineering-workflow/ORIGIN.json`) and refuse LEVI's; use `scripts/ri_levi.py`, which calls LEVI's EI.

## Limits

- The measurement is trusted as far as its EI evidence goes: RI checks the numbers and the verdict,
  not how the command produced them.
- The operator key authenticates receipts; it is not a boundary against an agent that runs
  `scripts/ri_levi.py`, nor between people who share the machine's account. The guard refuses
  commands that name the key file, a search for that name included; globs and variables get past it.
- An interrupted claim's plan stays unfinished: RI retires a plan only on an OPPOSES assessment.
- Frozen and held-out sets are not registered as sealed RI splits yet; their one-shot evaluation will
  be authorized by the agent manager (the maintainer's decision of 2026-12-12).
