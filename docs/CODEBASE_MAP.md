# Codebase map

File-level notes that used to sit in [AGENTS.md](../AGENTS.md) (moved 2026-11-06): how the dataset formats are parsed, which file does what, and the gotchas behind each area. `AGENTS.md` keeps the rules and the one-line invariants; read the section for the area you are about to change. The picture-level view is the [Architecture atlas](ARCHITECTURE.md); the design system's own rules are in [Design system](DESIGN.md). 中文：[CODEBASE_MAP.zh-CN.md](CODEBASE_MAP.zh-CN.md)。

The sections from "Frontend data layer" to "Testing and CI" are the former `AGENTS.md` text word for word, only under new headings. Keep them accurate when the code changes: a stale entry sends the next agent to the wrong file. The English file is the primary one; the Chinese file has the same structure.

## Frontend data layer

### Dataset version support

Video-based v2.0, v2.1, v3.0 and v3.1 are supported. Version is detected from `meta/info.json` → `codebase_version`.

| Version  | Path pattern                                                      | Episode metadata                           | Video                                          |
| -------- | ----------------------------------------------------------------- | ------------------------------------------ | ---------------------------------------------- |
| **v2.0** | `data/{episode_chunk:03d}/episode_{episode_index:06d}.parquet`    | `meta/episodes.jsonl` when available         | Full file per episode                          |
| **v2.1** | Same as v2.0                                                      | `meta/episodes.jsonl`                       | Full file per episode                          |
| **v3.0/v3.1** | `data/chunk-{N:03d}/file-{N:03d}.parquet` (via `buildV3DataPath`) | `meta/episodes/chunk-{N}/file-{N}.parquet` | Segmented (timestamps per episode, per camera) |

### Routing to parsers

`src/app/[org]/[dataset]/[episode]/fetch-data.ts` → `getEpisodeData()` dispatches to:

- `getEpisodeDataV2()` for v2.0 and v2.1
- `getEpisodeDataV3()` for v3.0 and v3.1

### v3.x specifics

- Episode metadata row has named keys (`episode_index`, `data/chunk_index`, `data/file_index`, `dataset_from_index`, `dataset_to_index`, `videos/{key}/chunk_index`, etc.)
- Integer columns from parquet come out as **BigInt** — always use `bigIntToNumber()` from `src/utils/typeGuards.ts`
- Row-range selection: `dataset_from_index` / `dataset_to_index` allow reading only the episode's rows from a shared parquet file
- Fallback format uses numeric keys `"0"`.."9"` when column names are unavailable
- Episode metadata can span **multiple chunks** (when episode count exceeds `chunks_size`). Always walk via the `iterateEpisodeMetadataFilesV3(repoId, version)` async generator in `fetch-data.ts` — it advances chunk-000 → chunk-001 → … and stops on the first missing `file-000`. Never hardcode `chunk-000`.
- Multi-task episodes: episode-metadata rows carry a `tasks` field (`list[str]`) — prefer it over the legacy single `task_index` lookup. `EpisodeMetadataV3.tasks?: string[]` exposes it.
- `meta/tasks.parquet` lookup: rows are **not** ordered by `task_index`, and the task string lives in a named pandas index (`__index_level_0__`). Always filter by the `task_index` **column** (`row.task_index === taskIndexNum`), never by row position.

### v2.x path construction

```ts
formatStringWithVars(info.data_path, {
  episode_chunk: Math.floor(episodeId / chunkSize)
    .toString()
    .padStart(3, "0"),
  episode_index: episodeId.toString().padStart(6, "0"),
});
// → "data/000/episode_000042.parquet"
```

`formatStringWithVars` strips `:03d` format specifiers — padding must be done by the caller.

### Key files

| File                                              | Purpose                                                                                                                                  |
| ------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------- |
| `src/app/[org]/[dataset]/[episode]/fetch-data.ts` | Main data-loading entry point; v2/v3 parsers; `computeColumnMinMax`                                                                      |
| `src/utils/versionUtils.ts`                       | `getDatasetInfo`, `getDatasetVersionAndInfo`, `buildVersionedUrl`                                                                        |
| `src/utils/stringFormatting.ts`                   | `buildV3DataPath`, `buildV3VideoPath`, `buildV3EpisodesMetadataPath`, padding helpers                                                    |
| `src/utils/parquetUtils.ts`                       | `fetchParquetFile`, `readParquetAsObjects`, `formatStringWithVars`                                                                       |
| `src/utils/dataProcessing.ts`                     | Chart grouping pipeline: `buildSuffixGroupsMap` → `computeGroupStats` → `groupByScale` → `flattenScaleGroups` → `processChartDataGroups` |
| `src/utils/typeGuards.ts`                         | `bigIntToNumber`, `isNumeric`, `isValidTaskIndex`, etc.                                                                                  |
| `src/utils/constants.ts`                          | `PADDING`, `EXCLUDED_COLUMNS`, `CHART_CONFIG`, `THRESHOLDS`                                                                              |
| `src/types/`                                      | TypeScript types: `DatasetVersion`, `EpisodeMetadataV3`, `VideoInfo`, `ChartDataGroup`, etc.                                             |

### Action Insights scope

`loadCrossEpisodeActionVariance(repoId, version, info, fps, options)` takes a
`CrossEpisodeRequest`: a `scope` (`all` | `range` | `task`) plus `maxEpisodes`,
where `null` means "every episode in scope". The scope filter runs **before**
sampling, so a range or task gets the whole budget.
`CROSS_EPISODE_DEFAULTS.sampleSize` is only the panel's starting sample size;
`CROSS_EPISODE_DEFAULTS.ceiling` is the runaway guard. Note the `process.env`
reads in this module are inert in the browser (no `NEXT_PUBLIC_` prefix and no
`env` block in `next.config.ts`) — the episode-viewer path always gets the
fallback values. Parquet reads are concurrency-limited (`mapWithConcurrency`);
`onProgress` only fires for client-side calls.

`loadDatasetTaskIndex(repoId, version)` builds the dataset-wide task ↔ episode
map (v2: `meta/tasks.jsonl` + the `tasks` field on `meta/episodes.jsonl` rows;
v3: the `tasks` list on episode-metadata rows) and caches it for 5 minutes. It
powers both the by-task insights scope and the sidebar task filter, and
de-duplicates task strings — a dataset may declare the same instruction under
two `task_index` values.

### Chart data pipeline

Series keys use `" | "` as delimiter (e.g. `observation.state | 0`).
`groupRowBySuffix` groups by **suffix**: if two different prefixes share suffix `"0"` (e.g. `observation.state | 0` and `action | 0`), they are merged under `result["0"] = { "observation.state": ..., "action": ... }`. A series with a unique suffix stays flat with its full original key.

### URL structure

Remote dataset URLs (local datasets use the same-origin LEVI file service):

```
https://huggingface.co/datasets/{org}/{dataset}/resolve/main/{path}
```

Built by `buildVersionedUrl(repoId, version, path)`. The `version` param is accepted but currently unused in the URL (always `main` revision).

### Excluded columns (not shown in charts)

Reserved/bookkeeping columns from lerobot — see `EXCLUDED_COLUMNS` in `src/utils/constants.ts`:

- v2.x: `timestamp`, `frame_index`, `episode_index`, `index`, `task_index`, `next.reward`, `next.done`, `next.truncated`, `is_success`
- v3.0: `index`, `task_index`, `episode_index`, `frame_index`, `next.reward`, `next.done`, `next.truncated`, `subtask_index`

## 3D URDF viewer

The viewer is `src/components/urdf-viewer.tsx`.

- URDFs and meshes are hosted in the HF bucket `lerobot/robot-urdfs` — base URL `https://huggingface.co/buckets/lerobot/robot-urdfs/resolve` (no `/main` segment; buckets are unbranched). Override with `NEXT_PUBLIC_URDF_BASE_URL` for local development.
- Asset layout under the bucket: `g1/`, `openarm/`, `so101/` (both SO-100 and SO-101 live here).
- **URDFLoader gotcha**: after our `loadMeshCb` returns, `URDFLoader.js` does `if (obj instanceof THREE.Mesh) obj.material = <urdf-material>`, overwriting any material we set. Workaround: wrap the loaded mesh in a `THREE.Group` so the `instanceof Mesh` check fails. DAE returns a Group already; STL must be wrapped explicitly.
- **STLLoader event ordering**: `manager.itemEnd(url)` fires _before_ the user `onLoad` callback, so `manager.onLoad` can fire before meshes are attached to the robot tree. Defer post-load work (auto-fit camera, shadow flags) with `setTimeout(..., 0)`. Don't try to rebuild materials in `manager.onLoad` — pick the archetype color directly inside `loadMeshCb`.
- **OpenArm DAE files ship 23 stray `PointLight`s** that drown out scene lighting. Strip non-`AmbientLight` lights from `collada.scene` before adding it to the robot.
- Scene setup: `<Canvas shadows>` with `ACESFilmicToneMapping` (exposure 0.9), 3-point directional + ambient lights, `<Environment preset="studio" background={false} />`, `<color attach="background" args={[MEDIA_BACKGROUND]} />` (black, from `src/components/viewer/data-palette.ts`). `<OrbitControls makeDefault />` is required so `useThree().controls` exposes the controls for auto-fit.

## Design system

`src/app/globals.css` is the one global stylesheet: it sets the page base from the design tokens (`src/app/levi.css` and the older variables and Tailwind colour remaps are gone; a Tailwind colour class is Tailwind's own colour, and a test rejects any left in `src/`).
The design system: `--ds-*` tokens in `src/styles/tokens.css`, `ds-*` styles in `src/styles/ds.css`, components in `src/components/ds/`, the frame (sticky top bar, palette, toasts, error pages) in `src/components/shell/` and `src/styles/shell.css`, one LEVI mark in `src/components/shell/brand.tsx`, a specimen at `/design` in development. Every route uses it. New UI code uses `ds-*` components and tokens and never hard-codes a colour (ESLint covers all of `src`; the exceptions are listed with reasons in `eslint.config.mjs`). `title=` is never the only carrier of a control's name, a disabled reason or an icon's meaning. See docs/DESIGN.md (its "Migration status" says what still lays itself out with Tailwind utilities over the tokens).
`src/components/levi-locale.tsx` and `src/i18n/` supply the Chinese/English UI; `src/i18n/__tests__/catalog.test.ts` keeps the two catalogues equal and finds a `t("…")` without a key.
Preserve the light and dark themes, keyboard access and responsive layouts when editing inherited components.

## Built-in conversion and service

- Reverse grasp in `levi/automatic/`: `orchestrator.py` selects a forward release position, `auto_grasp.py` checks alignment, `fr3_assist.py` carries the target to the send checks in `fr3_bridge.py`, and `grasp_assist.py` verifies measured holding during the lift. See [Automatic pipeline](AUTOMATIC_PIPELINE.md).
- `levi/conversion/`: modular conversion. `registry.py` lists input formats (`inputs/`: `robot_capture`, `image_sequence`, `lerobot`) and export targets (`outputs/`: `lerobot_v21`, `recap_value`); `pipeline.py` is the single-pass converter (parent plans from CSVs, spawn pool does one decode + one encode per camera, or a lossless remux in `retime` mode), `report.py` the inspection/compatibility models the Workbench renders. `raw.py`/`media.py`/`dataset.py` are the tested primitives. Timestamps are always `frame_index / fps`. See docs/CONVERSION.md and docs/RECAP.md.
- `levi/annotations/sidecar.py`: object annotations. Parquet stores the mask flat (`rle_size`/`rle_counts`); `read_annotations`/`read_episode` return the `mask_rle` shape that `ObjectAnnotation` and the viewer both expect. Do not convert at a call site — that duplication is what once left the overlay with no mask.
- `levi/views.py`: browsing views of raw captures (with the measured FR3 joint angles when every episode has them, never the gripper width: `joint_states.settle_view`); `levi/conversion/replay_meta.py` writes `meta/levi_replay.json` (declared end-effector frame, per-episode safety block, gripper meaning; for a simulated episode its `simulation` block and its objects) for the 3D replay ([3D replay](REPLAY_3D.md)), and `levi/conversion/sim_objects.py` the objects' poses of a simulated capture (`sim_object_poses.csv`) to `meta/levi_sim_objects/` (a side file, never a column); `levi/annotations/carryover.py` moves annotations into conversions by `source_demo`; `levi/annotations/outcomes.py` stores human success/failure labels.
- Naming (`levi/naming.py`): per-dataset artifacts use the catalog name, per-run artifacts a timestamp — never a hash. `uv run levi migrate` upgrades older workspaces. See `docs/WORKSPACE.md`.
- `levi/sync.py`: background workspace sync (discover, refresh, rebuild raw views, drop removed datasets); `levi/revision.py` is the stat-only dataset revision shared with the annotation backend and viewer. Catalog writes go through `catalog.locked()` (cross-process).
- `levi/jobs.py`: allowlisted worker processes, immutable plans, timeouts and recovery.
- `levi/children.py`: every worker process group LEVI starts (SAM3, conversion, Pilot) is tracked with its owner's identity; the service terminates its own on stop and reclaims a killed service's on start and `levi stop`. Register any new long-running child here (`track` / `untrack`).
- `levi/service.py`: local API, catalog, diagnostics and dataset file serving.
- `src/app/api/levi/` and `src/app/api/annotation/`: runtime proxies to the loopback backend.
- `levi/maintenance.py`: bounded cache cleanup and orphan reporting; preserve registered datasets, results and environments. It refuses while the service runs — `levi stop` first.
- `levi/agent/usage.py`: per-agent cost model (fixed + per-episode + per-frame, priced by reading mode, calibrated from recorded runs). Online runs are metered by LEVI itself; external agents self-report. Never present an estimate as a price.
- `levi/harness/`: task closure (one per finished run, no model call) → `datasets/<name>/tasks/<run>/ledger.json`, `workbench/memory/<name>.json` (human-committed facts only; given to the next task at plan time) and `workbench/improvements/<name>/<slug>.json` (plan §6.6 state machine; only `PARAMETERS` can be published, by a person). Agent and web-UI calls are counted separately; only the agent's are tokens. `cost.py` gives every run one token/time record (metered / reported / delivered lower bound) and a per-dataset, per-agent cost profile that triage and `plans.estimate` use. Open problems, data knowledge and harness lessons are kept as local memory in `.state/memory/` (git-ignored, never given to a learner): remove an issue once its fix is tested. Knowledge that holds for any dataset belongs in `levi/knowledge/<topic>.md` (built in, reaches every model through `harness/knowledge.py`); promote it with `levi agent knowledge promote`, never by pasting dataset-specific facts.
- `levi/eval/`: evaluation records of subtask annotation (`<workspace>/eval/`), one metric module for people and agents; the agent record is written at run closure for full-dataset temporal runs. `levi/eval/adapters/` turns the runs of arms A, B and C into `arm_record.v2` files for `compare` (`python -m levi.eval.adapters`, see [Evaluation](EVALUATION.md)).
- `levi/agent/anchored.py` and `levi/agent/anchored_specs/*.json`: release-anchored review (`workflow.anchored`). A spec (JSON, frozen by the plan) declares the anchor, frames per camera, question, answer fields and rules, and optionally a start check, vetoes, a per-language `title` and a `status` (`stable` or `candidate`; a candidate is never a default). Task-specific behaviour belongs in a spec, not in this module. Results are read through `anchored.specs` / `anchored.get` and the `/api/anchored/*` routes. See docs/ANCHORED_REVIEW.md.
- `levi/segmentation/`, `backend/segmentation.py`, `integrations/segmentation/`: fast instance segmentation. The core never imports Torch: a student model runs in its own worker environment (labelling and distillation jobs, one worker process per live overlay session, each tracked in `levi/children.py`); results are ordinary object annotations, written with `SidecarStore.publish_merged` so a run replaces only the (episode, camera) pairs it covered. `LEVI_GPU_LOCK_FILE` is an opt-in `flock` that only these jobs take. See docs/SEGMENTATION.md.
- `levi/recap/` and `integrations/recap_value/`: RECAP value model in LEVI (checkpoint store, worker jobs, per-dataset revisions under `workbench/recap_values/<name>/`, `levi recap`). Inference is in the worker's own environment; the `fake` provider needs no model. See docs/RECAP.md.
- `levi/training_manifest.py` and `integrations/training_manifest/levi_manifest_reader.py`: training manifests (`levi export`). Operations are task-generic and read only outcomes and frame labels. The reader is one standalone file that trainers copy. See docs/TRAINING_MANIFEST.md.
- `levi/pool/`: training pool (`levi pool`, `/pool`): a read-only per-episode index over `LEVI_POOL_ROOTS`, recipes and exports, with held-out episodes refused. See docs/TRAINING_POOL.md.
- `levi/report.py`: the read-only technical report behind `/report` (`LEVI_REPORT_DIR`, confined to that folder). `levi/samples/`: the DROID test sample. `catalog.create_namespace` / `levi namespace`: isolated experiments over one source dataset.
- `levi/docs.py`: `levi docs check|sync`. The test suite fails when docs miss a capability, a `levi agent` command, a user-facing `LEVI_*` setting, a link target or a regenerated section. After adding any of these, update the docs (or run `levi docs sync`) in the same change.
- `levi/harness/context.py` builds the brief a model LEVI runs gets in its prompt (dataset memory, teacher notes, examples from other episodes only); `teaching.py` turns supervision feedback into `datasets/<name>/teaching/` files and memory notes; `tasking.py` is the natural-language task entry (spec → catalog check → human approval → `advance` to each gate); `grading.py` grades a learner against `teaching/reference-<task>.json`.
- `levi/inference/`: local-model provider (`provider.LocalProvider`) over two protocol clients picked by `client_for`: native Ollama (`ollama.py`, plus the owned service in `runtime.py`) and a local OpenAI-compatible server such as vLLM (`openai_local.py`, profile kind `openai-local`), both on the pinned loopback transport (`transport.py`). `gpu.py` is the off-peak guard: no local-model call or service start while another process computes on the GPU or left it < `LEVI_GPU_QUIET_SECONDS`; the service unloads models when one appears; the processes serving an `openai-local` profile's port (found through its listening socket) count as that profile's own model, and as someone else's work to Ollama and to other profiles; a blocked run resumes when the GPU is clear for its own profile. Tests set `LEVI_GPU_SHARING=allow` in `conftest.py` so results never depend on who is training on the machine.
- `levi/agent/housekeeping.py`: deletes only what `runs.prepare` can rebuild; committed revisions, provenance, inverse patches and open drafts stay.
- `levi/agent/detection.py`: model-free candidate regions for object annotation (colour quantisation plus connected components). It measures, it does not recognise.
- `src/utils/serviceToken.ts`: the UI token for the loopback API, read from the file the service owns so a Core restart does not strand the frontend. `authHeaders(url)` attaches it only to LEVI's own file service — never to a Hugging Face request.

- Offline reset: `levi/automatic/regrasp_gate.py` binds per-fact provenance; `policy_replay.py` selects saved inputs; `policy_audit.py` and `scripts/render_reset_policy_report.py` check complete cached action chunks. See [Offline reset harness](OFFLINE_RESET_HARNESS.md) for boundaries and commands.
- `levi/automatic/recorded_evidence.py` reads hash-bound gripper CSV rows and imports explicitly unverified review claims; `offline_roles.py` checks fake forward/reset identities and revoked chunks in the isolated offline matrix. Neither provides a real perception verifier or robot adapter.

## Testing and CI

- Test files live in `**/__tests__/` directories alongside source
- Uses `bun:test` (built-in, no extra install)
- BigInt literals (`42n`) require `tsconfig.test.json` (target ES2020) — test files are excluded from `tsconfig.json`
- `@types/bun` is installed as a devDependency for `bun:test` type resolution
- Mocking fetch: `globalThis.fetch = mock(() => Promise.resolve(new Response(...))) as unknown as typeof fetch`
- Python tests are in `tests/`; use `uv run pytest`. Run one suite at a time: two concurrent runs sharing `--basetemp` leave residue that makes later runs fail in unrelated places (ffprobe on a half-written fixture, `rm_rf` on a non-empty directory). If a run fails oddly, `rm -rf .state/tmp/build/pytest` and try again.
- A wall-clock wait in a Python test goes through `scaled()` (`tests/conftest.py`; CI sets `LEVI_TEST_TIME_SCALE=2`): write `time.monotonic() + scaled(10)`, not `time.monotonic() + 10`, and poll until the condition holds instead of `for _ in range(100): time.sleep(0.02)` (a fixed count times a fixed sleep does not scale either; only a literal `range(N)` with a literal `time.sleep(s)` and N x s of at least 1 s is seen, not `range(n)` with a variable). `tests/test_no_unscaled_deadlines.py` scans `tests/**/*.py` for both shapes and compares the count per file with `tests/unscaled_deadlines_baseline.json` (the counted loops under its `count_loops` key), a ratchet that only goes down: a new literal deadline or counted loop fails, and so does a fixed one until the baseline is lowered with `python3 tests/test_no_unscaled_deadlines.py --write-baseline`. A use that is not a wait takes `# unscaled-ok: <why>`.
- `bun run test` (`scripts/test-isolated.ts`) runs each frontend test file in its own process and kills a file still running after `LEVI_TEST_FILE_TIMEOUT_S` seconds (default 120 x `LEVI_TEST_TIME_SCALE`), naming it as failed; on GitHub Actions each failing file is also an `::error` annotation, readable through the public API without a login (the job log is not).
- CI: `.github/workflows/test.yml` runs four jobs on push/PR: `frontend` (validation and the production build), `python (no extras)` (`levi dev check-contracts`, Ruff, `scripts/no_extras_check.py`, the collection check) and, side by side, `python (unit)` (four workers) and `python (system)` (two workers), which together run the whole suite once with the `agent` extra. `tests/system_tests.txt` lists the test files that start processes or PTYs, open sockets, read /proc or send signals; they run in the system job, and `tests/test_system_registry.py` fails for such a file that is not listed. The `collect` leg of `python (no extras)` checks that the two jobs collect exactly the tests one full collection finds (`ci_legs.py partition-check`). A newer push to the same branch cancels the older run; every push to `main` keeps its own. A test that hangs fails after the per-test `timeout` in `pyproject.toml` instead of holding the job.
- `scripts/merge_tier.py` runs the merge tier on a clean worktree. By default it runs only what CI does not (the legs marked `local_only` in `scripts/ci_legs.py`, today `levi docs check`, and the push guard); the merge gate is a green CI run on the candidate sha. `--full` runs every leg, for when CI is unavailable. To see what the runner sees and this machine hides (a file git does not have, a warm HOME, `nvidia-smi`), `python3 scripts/ci_legs.py run <job> --fresh-clone` runs a CI job in a fresh clone of HEAD under `.state/tmp`, with HOME inside the clone, `nvidia-*` removed from PATH (the PATH copies live outside the clone) and `CI=true`; `--env NAME=VALUE` passes a uv cache or Python directory from outside, `--keep-clone` keeps the clone. The legs are those of `scripts/ci_legs.py`, the one table that every job of `.github/workflows/test.yml` runs with `ci_legs.py run <job>` (CI runs `origin/main`'s copy of the table when main has one; a job fails when a leg of its table did not run; the pytest legs keep their own `--basetemp` and `--junitxml` paths here), grouped like CI's jobs (`python (no extras)` in `.venv-base`, the unit and system tests in `.venv` synced with the `agent` extra, then the frontend), plus `levi docs check` (in `--full`); a test fails when a workflow job does not call the table or a workflow step runs a check outside it. Each run writes new evidence, `.state/ewk/merge-tier/<time>-<commit>.json` with every leg's full output in `<same name>/<leg>.log`, and passes only when `ewk.py check` finds every leg PASS and not stale. Legs run under `nice -n 19 taskset -c 0-3` (`LEVI_MERGE_CPUS`). It refuses uncommitted or untracked files (`--allow-dirty` runs anyway, proving nothing about HEAD), a tree `git status` cannot read, and the main checkout of the maintainer's workspace or of linked worktrees. A leg it starts ends when the tier is interrupted; a missing program is BLOCKED (127). `--list` names the legs and whether each runs by default, `--only a,b` runs the named ones, `--keep-going` continues past a failure. In the maintainer's workspace it also runs the push guard on the branch (it needs the network and the deploy key; a person's `--allow-github-dir SHA` and `--allow-path P --for SHA` are passed on) and, before each leg, the passive probes `arm_guard.py` and `robot_activity.py` read as lab/AGENTS.md R12 (`LEVI_MERGE_PREFLIGHT` replaces the command; a refusal ends the tier with exit code 3).

## Verification measurements

The evidence behind the numbers in the verification tiers of [AGENTS.md](../AGENTS.md).

- **Cost of a check.** Measured with 4 cores at nice 19: the whole frontend check takes about 25 s; the Python suite takes about 9 minutes with four workers (`-n 4 --dist loadfile`; 527 s on 2026-10-27) and about 28 minutes in one process. This is why the frontend check runs in full at every commit and the full Python suite only before a merge.
- **Agent extra.** The merge tier runs the full suite in an environment synced with the `agent` extra (`scripts/dev-env.sh --agent`). It is a superset of the default install, whose full run differed only in 3 skipped tests.
- **Test selector.** `scripts/select_tests.py` is a heuristic, not a proof. At 9702dcc9 ("fix(dev): select_tests no longer under-selects; dev-env.sh refuses the main checkout"), replaying the last 300 commits that changed both code and tests with `--eval-history`, it named 521 of the 533 test files those commits changed, about 98%. The replay leaves out deleted and renamed files, and it was not repeated after later selector changes.
