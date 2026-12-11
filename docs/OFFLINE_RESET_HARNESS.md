# Offline reset and re-grasp harness

[中文](OFFLINE_RESET_HARNESS.zh-CN.md)

The **Offline reset rehearsal** card is in the existing
`/marvel_workstation` Autonomy step, below the run cards. Its start button is
in view with no toggle in front of it; on load it only reads the offline
catalog (a GET), and nothing is written before a click. It uses its own API and fixed fake executor; the
existing real-run controls and stop dock remain available. Building this
branch does not deploy it to a running workstation.

## What runs

The scenario starts with the synthetic final state of a preceding task:

1. Observe and bind the scene, object and observation sequence.
2. Select a seeded random destination within the synthetic fixture region.
3. Verify empty-hand evidence, request opening, confirm a new measured opening,
   approach validated grasp geometry, then confirm arrival before closing.
   Lift and verify measured gripper closure plus object following.
4. Clear old policy chunks, advance the epoch and obtain a new observation.
5. Admit only the matching reset policy with bound holding evidence.
6. Move to the destination, release, and verify the final object position,
   open gripper and object–gripper separation from a fresh observation.

This order matters: moving the object to its destination before re-grasp is
not a reset demonstration. The final check is required after release; a
successful command acknowledgement is insufficient. `holding` records the
historical pre-handoff evidence, while `final_observation` describes release.

Missing, stale, cross-run or cross-epoch evidence blocks progress. The grasp
retry budget is two; unknown holding stops immediately. Stop is cooperative
between skills. It never commands an emergency stop or returns the real arm
home, and handoff never calls `env.reset()`.

The stop request is checked again after observation and proposal preparation,
immediately before dispatching each skill. A stop received while preparing an
open, approach, close, lift or release prevents that skill from starting. This
cooperative check cannot interrupt a skill that has already begun.

Opening and closure have separate measured facts: not fully open does not
prove closed. The synthetic adapter uses normalized aperture `>=0.9` for open
and `<=0.3` for closed; an intermediate aperture cannot request a lift. These
are offline fixture thresholds, not reviewed hardware limits. Contradictory
open and closed evidence blocks progress. Holding proofs retain both capture
times; handoff binds the final proof sequence and capture time, requires
increasing proof sequences/times, and requires both captures within the existing
100 ms observation age limit. Missing or expired proof times block handoff even
when its new observation is fresh.

## Boundaries and provider interface

`Planner.propose(skill, target)` returns a typed `SkillProposal` with a known
skill and whitelisted target. The present provider is **scripted**, not an
LLM. The measurements, motion and policy are synthetic. A language-model
provider can later propose skills through this boundary; proposals must not
become executable code, raw joint commands or unvalidated coordinates.

The workstation scenario card has no external model request, hardware adapter, camera
input, geometric reachability solver or
physics/contact validation. The unreachable case is an injected failure.
Reopening a saved run replays its evidence in the UI; it does not replay
commands on hardware. Token counts are unavailable (`null`), not a fabricated
zero; the scripted run's actual external model call count is zero.

### Recorded observations with the actual reset policy

`scripts/offline_reset_policy.py` is a separate, explicit offline runner. It
loads the local `reset_r1_step20000` checkpoint through its own source snapshot
and original transforms, with fixed `(10,32)` noise. It reads prepared RGB/state
NPZ files, never live sensors or a policy server. `--samples`, `--checkpoint`,
`--openpi-root`, `--tokenizer` and a new `--output` directory are required for
inference. No weight change, download or physical action occurs. The original
command-based gripper input remains unchanged; measured aperture is stored
separately for diagnosis.

`levi.automatic.policy_replay` prepares three observations per source episode:
before its first close, at that close, and eight recorded rows later. Timestamps
come from the CSV, not an assumed FPS. The two historical reset instructions
are absent from the checkpoint's training prompt inventory and remain explicitly
labelled unseen. Seeded new inference cannot reproduce missing historical
action chunks or sampling noise exactly.

`regrasp_gate.advance_regrasp` checks proposals in the same typed gate used by
the synthetic flow. It requests individual skills, never admits the whole
unvalidated model pose. On recorded observations without independent empty-hand,
grasp geometry and holding evidence, it returns unknown and refuses execution.
The optional `closed_measured` fact defaults to unknown and follows `source`
in `GateObservation`, preserving earlier positional arguments. A close command
or `open_measured=false` supplies no closure or holding proof.
The harness thresholds are synthetic (open >= 0.9, closed <= 0.3) and apply to
`synthetic_measurement` only; a real gripper uses the per-object holding band of
[Measured holding fact](AUTOMATIC_PIPELINE.md#measured-holding-fact-leviautomaticholdingpy),
whose source is `verified_measurement`.
This refusal is not a measured improvement in grasp success. Saved images cannot
show what would happen after replacing an action; these runs are not closed loop.

Every synthetic harness run contains `execution_mode="offline"`, `adapter="fake"`,
`physical_execution=false` and `handoff.physical_allowed=false`. Offline
eligibility has no connection to real execution admission. No new real reset
mode is added to the existing AERI dispatcher.

## Recorded evidence and complete cached audits

`FactEvidence` binds each tri-state claim to its target object, observation/frame ID,
capture time, policy epoch, source and provenance reference. Geometry and holding
also bind the current calibration version in the gate state, observation and fact.
The provenance records what a producer asserted; the resolver does not authenticate
that producer or independently verify perception (`independently_verified=false`).

| Fact | Required producer method |
| --- | --- |
| `empty_verified` | `scene_empty_verifier` |
| `open_measured`, `closed_measured` | `gripper_measurement` |
| `approach_verified`, `at_grasp_pose` | `calibrated_geometry_verifier` |
| `holding_verified` | `object_following_verifier` |

Bare `recorded_measurement` booleans remain unknown. Legacy synthetic booleans remain
explicit fixture inputs, and bare `verified_measurement` booleans (the holding fact's
production contract, `evidence_kind="verified_measurement_booleans"`) pass as before;
the report still states `independently_verified=false`. Missing, old, future, repeated, contradictory or foreign
facts reject the envelope; a fresh observation cannot refresh an old fact. Neither
aperture nor a close command is object-following evidence. Even a consistent envelope
only requests an offline skill; physical execution and raw model admission stay false.

The maintained report command now checks every row in each saved action chunk.
`--cached-audit` additionally runs twelve named synthetic evidence sequences per chunk,
replacing the earlier unversioned archive audit script. The complete recorded result
is `rows[].recorded.decisions`; `rows[].gate` remains a first-row compatibility summary.
Each action row uses the same saved observation independently: this is not a future
observation sequence produced by those actions. Synthetic sequence checks describe
software behavior, not successful grasps.

```bash
python scripts/render_reset_policy_report.py \
  --predictions /saved/inference/reports/predictions.json \
  --samples /saved/inputs/samples.json \
  --cached-audit --output /new/review
```

Historical `sample.prompt_in_training` describes the recorded server inventory;
`record.prompt_seen_in_training` describes the evaluated checkpoint inventory. The
report preserves both and recomputes the latter from `runtime.trained_prompts` with
the same `normalized_prompt` helper as inference. Original and effective prompts
are bound separately; different inventories may legitimately disagree. Missing or
malformed checkpoint inventory and a falsified membership flag refuse reporting.

The command requires the complete sample-by-seed matrix, checkpoint/prompt identity,
and matching input hashes, and preserves raw predictions. It makes no new model calls;
`success_rate` remains null. For an intentionally moved archive, `--relocated-inputs`
explicitly maps the old manifest-relative NPZ paths into the supplied samples directory;
all hashes are still required and the saved source metadata is not rewritten.

### Read original measurements and import review claims

Add `--recorded-measurements` to the report command to read the original
`source/gripper_state.csv`. The provider checks its saved hash before and after
reading, continuous frame indices, selected row, timestamp and measured width.
Missing or changed source CSV is refused; an archived NPZ alone is insufficient.
The measured aperture ratio and camera mapping are retained, without inventing
a physical threshold. Open, closed, empty, geometry and holding classifications
remain unknown until the corresponding evidence is supplied.

Optional `--recorded-evidence /new/evidence.json` also enables that mode. Its
strict `levi.reset_policy.recorded_evidence.v1` envelope contains `entries`, each
with `context` from `recorded_evidence.context_for_sample(sample)` and a `facts`
list. Each fact has `fact`, a boolean/null `value`, its prescribed `method`, and
`proof: {path, sha256}`. Proof paths are canonical relative paths inside the
sidecar directory. The importer binds the complete sample, NPZ, target,
observation/frame, logical timestamp, epoch and existing calibration; unknown
fields, repeated entries, path escape and changed proof bytes are refused.
External classifications require an explicit target identity in the sample.
An absent target uses only a labelled sample-scoped alias for raw measurements,
never an object identity proof. Geometry/holding claims also require existing
sample calibration context.

Claims remain **unverified external claims**: hashes prove which bytes were read,
not their truth or author. No camera, perception verifier, controller or model
is invoked by this adapter. Every raw action row still uses the same saved
observation independently; offline skill requests never authorize hardware or
the proposed model actions. The default legacy report remains compatible.

## Select other saved episodes and frames

The legacy selection still uses the original two tasks, five episodes each and three
close-related timepoints. An optional strict manifest can select other recordings in
the same `reset_r1_pi05` / `reset_r1_step20000` capture format:

```json
{
  "schema": "levi.reset_policy.selection.v1",
  "episodes": [
    {"path": "task_name/demo_0017", "frames": [1, 3, 12]},
    {"path": "another_task/demo_0002", "frames": [7]}
  ]
}
```

```bash
python scripts/offline_reset_policy.py --prepare-only \
  --source-root /approved/recordings --selection-manifest /approved/selection.json \
  --output /new/prepared-inputs
```

Paths are relative to the source root and frame numbers start at one. Traversal,
escaping symlinks, duplicate episodes/frames, malformed selectors, missing inputs and
misaligned CSV clocks are rejected. Explicit selection also permits short recordings
without a close event and uses phase `selected_frame`. Original prompts and command-based
model states are preserved. Coverage describes selected recordings only; seen/unseen
membership comes from saved server metadata, not a new checkpoint inspection. Input
changes abort publication of `samples.json`; incomplete derived files can remain in a
failed output directory, which must not be treated as a completed input set.

## Run without the website

Use the project's existing Python environment, from this checkout:

```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. python -B -m levi.automatic.offline_report \
  --workspace ./lab/offline-reset-check --seed 42
```

The seven scenarios cover normal reset, empty first grasp with retry, unknown
holding, stale observation, policy mismatch, unreachable target and stop.
The report checks expected failures as well as successes. It writes
`reset-harness-report.json` and the individual run records under the selected
workspace. Repeating the same matrix request retrieves existing records;
use a fresh workspace for a new code revision. No server, GPU or weights are
needed. In a shared robotics workspace, use its resource and CPU rules.

### Fake forward/reset role round trip

The Python-only `run_scenario(..., role_contract=True)` additionally binds a fake
profile/job, policy identity, checkpoint reference and instruction through
forward → re-grasp → reset → forward. It requires new observations, incremented
epochs and cleared old chunks at the transitions; stop requests are checked
again after preparing a dispatch. References use `fake://` and load no weights.
The normal matrix report includes a `fake_roles` section generated by a separate
network-disabled child, with both expected completions and refusal cases.
Failed role checks remain failed report evidence rather than disappearing.

The original seven web scenarios and request schema stay unchanged. A fake
forward dispatch validates identity only: it does not simulate forward-task
physics. This contract is not wired to real policy switching or workstation
`reset_policy=true` admission.

## Recorded sequences and production-code contract checks

`scripts/offline_reset_contract.py` replaces the fake-role report as the entry
point for inspecting saved measurements alongside the production switching
contract. It does not replace the existing seven fake web scenarios. It reads
complete recorded CSV/video sequences, preserves recording-clock gaps, and
binds selected model inputs to source rows and decoded image pixels. Commands,
measured gripper aperture and checkpoint proposals remain separate fields.
Missing object identity, calibration, capture timestamps and classified grasp
facts remain unknown; external review claims are file-bound but unauthenticated.
A new skill request without an execution receipt suspends subsequent phase
feedback. The original recorded future is not feedback from a proposed action.

```sh
python scripts/offline_reset_contract.py \
  --samples /path/to/prepared/samples.json \
  --predictions /path/to/completed/reports/predictions.json \
  --output /path/to/new-review \
  --contracts --review-id recorded-reset-contract \
  --publish-workspace /path/to/isolated-workspace
```

The command performs no model calls. Predictions must belong to the completed,
offline inference manifest, with full sample/seed coverage and matching input
hashes. Output and publication paths must be separate from source recordings;
an existing report is never replaced. `sequence.json` retains all measurements
and selected proposal audits; `contracts.json` records the injected contract
runs; `review.json` is the bounded summary consumed by the Autonomy card.
`index.html` is a portable summary. A failed worker preserves a failed completion
receipt rather than publishing a successful summary.

With `--contracts`, network-disabled children exercise the actual
`PolicySwitcher`, `SwitchingPolicy`, bridge `Policy` and `Orchestrator` with
synthetic profiles, jobs, observations, action chunks and injected I/O. Service
preparation happens at Home without acquiring an execution token. Independent
re-grasp is followed by chunk clearing and a fresh holding handoff; the existing
orchestrator allocates the next epoch. Stop, stale holding, identity/epoch
mismatch and service loss remain refusal paths. The prepared role is checked
again at acquire, and in-flight inference is checked again before accepting a
chunk. This is a software contract check, not an installed production re-grasp
provider or physical holding validation. It does not enable `reset_policy=true`.

The Autonomy offline card lazily reads saved reports only when expanded. It
shows recorded frame counts, clock gaps, command breakpoints, unknown facts,
software check outcomes and saved inference duration. Report reads cannot
start a policy, access an arbitrary path or authorize physical execution.
Fixtures remain labelled as fixtures. JSON schema validation is not provenance
authentication; saved reports must come from a trusted local producer.

## HTTP and persistence

Prefix: `/api/levi/marvel0/reset-harness`.

| Method | Suffix                | Input / result                                        |
| ------ | --------------------- | ----------------------------------------------------- |
| GET    | `/reviews`            | Bounded saved review catalog and invalid-entry issues |
| GET    | `/reviews/{review_id}` | One validated offline review summary                  |
| GET    | empty                 | Scenarios, latest 50 runs and corrupt-record issues   |
| POST   | `/runs`               | `{request_id, scenario_id, seed}` → queued run        |
| GET    | `/runs/{run_id}`      | Latest evidence, including terminal results           |
| POST   | `/runs/{run_id}/stop` | `{request_id}` → current run and durable stop request |

The GET routes (including `/reviews`) are an intentional read surface: like the
existing run status, they carry no identity guard, change nothing and expose only
fixed-directory, size-bounded, validated summaries.

Writes use the existing Web UI identity guard; they accept neither Bearer
agent credentials nor physical parameters. Seeds are integers in
`[0, 2^32)`. Request IDs bind the scenario and seed: a conflicting reuse
returns 409, while a matching repeat never executes again.

The API store is `$LEVI_WORKSPACE/offline-reset-harness` (the normal workspace
default applies). One fixed subprocess runs at a time, with a maximum of
1000 retained runs. No automatic deletion occurs. A second launch while a
worker holds its lease returns 409. The child receives a minimal environment,
no GPU visibility and a process-local socket guard; the HTTP server's sockets
are unaffected. Each status write is atomic. Locks are held across interpreter
startup, and a saved PID is never used to signal a process. A worker missing
completion evidence is reported failed, not restarted. Corrupt records remain
on disk and are listed separately.

History reads also check successful holding and release proofs against their
run, object, epoch, target and saved phase events. Empty, contradictory or
cross-run proofs are listed as corrupt instead of retaining a success label.
Legacy v1 histories may omit both holding capture times; a partial time pair is
invalid, and no missing time is invented. Historical proofs are checked for
internal consistency, not re-aged against the current wall clock. This is not
authentication against a wholly forged record or permission to execute it.

## Implementation and checks

- [Core state machine](../levi/automatic/offline_harness.py),
  [scenarios](../levi/automatic/offline_scenarios.py),
  [worker](../levi/automatic/offline_worker.py).
- [Job store](../levi/marvel0/reset_harness.py),
  [API](../levi/marvel0/reset_harness_api.py),
  [Autonomy card](../src/components/marvel0/reset-harness-card.tsx).
- [State tests](../tests/automatic/test_offline_harness.py),
  [handoff tests](../tests/automatic/test_offline_handoff.py),
  [real subprocess/API tests](../tests/marvel0/test_reset_harness.py).

Run these targeted tests before changing the contract. Before integrating a
real provider, separately validate perception, calibration, grasp geometry,
collision checking, controller limits and an operator-reviewed physical
execution gate. Passing these software fixtures supplies none of that evidence.
