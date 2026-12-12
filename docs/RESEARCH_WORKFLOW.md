# Research workflow (EI + RI)

[中文](RESEARCH_WORKFLOW.zh-CN.md)

LEVI is developed with two pinned, unmodified upstream tools:

- **EI** (Engineering Infrastructure, `.claude/skills/engineering-workflow/`): how a change was
  checked. `ewk.py run` records a command, its exit code, duration, output tail, the git state of the
  tree it ran in and the hashes of its inputs; `ewk.py guard` runs in CI; `scripts/merge_tier.py`
  records every leg of the merge tier this way.
- **RI** (Research Infrastructure, the `research` dependency group, pinned in `uv.lock`): what a
  measurement showed. A research plan with its metric and thresholds is written into an append-only
  ledger before anything is measured; RI then scores the frozen numbers in its own sandboxed runner,
  checks the verdict against the plan, and records how each claim was verified (engineering, validity
  and novelty tiers).

`scripts/ri_levi.py` joins them. Nothing of either tool is edited in this repository.

## When to use which

| You are about to | Use |
|---|---|
| change code, docs or configuration | EI (the `engineering-workflow` skill, `ewk.py run` evidence, the merge tier) |
| write that a change is faster, smaller or better by some number | `scripts/ri_levi.py claim` first, then cite its verdict |
| state that an invariant holds, with a proof or exhaustive check | `scripts/ri_levi.py attest` |
| evaluate on a frozen or held-out set | not through RI yet: the existing rules for those sets apply |

## Setup

```sh
scripts/dev-env.sh                      # uv sync --group dev --group research, bun install
.venv/bin/python scripts/ri_levi.py init
```

The ledger (`ledger.sqlite3`), RI's receipts and the EI evidence of every claim live in
`LEVI_RI_HOME`; the default is `lab/ri` of the main checkout, which git ignores. `init` also makes the
operator key `ri-operator.key` (32 random bytes, mode 0600, kept if it exists). It authenticates RI's
receipts; nothing prints it, and `scripts/agent_guard.py` refuses commands that name it.

## A claim

```sh
.venv/bin/python scripts/ri_levi.py claim \
  --question "Does the guard answer a long script faster?" \
  --prediction "739b13dc answers it faster than 8921d360" \
  --falsifier "it is not faster" --alternative "the difference is noise" \
  --metric wall_s --unit s --direction min --support 0.5 --oppose -0.5 \
  --base 8921d360 --candidate 739b13dc --pairs 6 \
  --value-regex 'seconds ([0-9.]+)' -- '{python}' measure_guard.py '{tree}'
```

1. The question, hypothesis and plan (metric, direction, `--support` and `--oppose` thresholds,
   `--aggregate` min, mean or median of the paired effects) go into the ledger first.
2. Both commits are exported with `git archive` into repositories of their own; each export's tree
   hash must equal the commit's.
3. The command runs `--warmup` times per arm, then `--pairs` times per arm, alternating which arm goes
   first, every run through `ewk.py run` (`{tree}` is the export, `{python}` this interpreter,
   `PYTHONPATH` the export). A run that fails stops the claim; its plan stays in the ledger.
4. The value of a run is EI's `duration_s` (it includes EI's git state check, the same for both arms)
   or the first group of `--value-regex` in the output tail.
5. RI freezes the numbers, the commits, the command, the sha256 of the evidence file and of any
   file the command names outside the exports; it scores them with a look-up evaluator and records
   the run, the observation and the assessment. The paired effect is `candidate - base` for
   `--direction max` and `base - candidate` for `min`. The verdict is SUPPORTS at or above
   `--support`, OPPOSES at or below `--oppose`, else INCONCLUSIVE; RI refuses a verdict that
   contradicts the plan.

Cite the verdict, the effect, the plan and assessment ids and the evidence file in the commit message
or report. The same claim made again is a new plan: a repetition never overwrites an earlier result.

Timings on a shared machine are noisy: use at least six pairs, run under `nice -n 19 taskset`, and
prefer `--aggregate min` (every pair must clear the threshold) for a claim others will rely on. A
comparison with a control arm (for example a direct call without LEVI) is a claim whose base is the
control.

## An attestation

```sh
.venv/bin/python scripts/ri_levi.py attest --question "invariants 2026-12-12" \
  --subject "INV-15: a scaled per-step cap never allows more speed than 10 Hz" \
  --artifact 436b1732:tests/marvel0/test_marvel0_cap_as_written.py \
  --kind EXACT_ARITHMETIC --verifier tests/marvel0/test_marvel0_cap_as_written.py \
  --engineering E1_LOGGED --validity M2_EXACT_CERTIFIED --assumption "site values of ten digits"
```

The artifact's bytes at that commit are hashed into the record; `--novelty` stays `N0_UNREVIEWED` unless someone has compared the result with the literature. How LEVI's proof layers map to RI's
validity tiers: an exhaustive check over a finite domain (L1) or every interleaving or crash point of
a bounded model (L2) is `EXACT_ARITHMETIC` with `M2_EXACT_CERTIFIED`, the bounds as assumptions; a
check on the real code over sampled inputs (L3) is `EMPIRICAL_PROTOCOL` with `M0_HEURISTIC` or
`M1_SOLVER_REPORTED`. RI refuses M2 or higher from an empirical verifier alone.

## Updating RI

Change the commit in `pyproject.toml` (`[dependency-groups] research`), run `uv lock` (only RI's
lines may change), run RI's own tests at that commit and `tests/test_ri_levi.py`. RI's
`ri engineering` commands pin an older EI `ewk.py` than LEVI vendors and refuse LEVI's; use
`scripts/ri_levi.py`, which calls LEVI's EI.

## Limits

- The measurement is trusted as far as its EI evidence goes: RI checks the numbers and the verdict,
  not how the command produced them.
- The operator key authenticates receipts; it is not a boundary against an agent that runs
  `scripts/ri_levi.py`.
- Frozen and held-out sets are not registered as sealed RI splits yet; who may authorize their
  one-shot evaluation is a decision for the maintainer.
