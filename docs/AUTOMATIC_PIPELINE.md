# Automatic evaluation pipeline (AERI)

For the separate fake-only Autonomy rehearsal, see
[Offline reset and re-grasp harness](OFFLINE_RESET_HARNESS.md).

[中文](AUTOMATIC_PIPELINE.zh-CN.md)

**Status: software implementation with fake-I/O validation; hardware acceptance is pending.** This page documents the software contracts and explicit execution bridge.

The pipeline joins three parts through versioned messages:

- **A** event intelligence proposes events and judges goals and scenes;
- **B** the performance runtime grants resources and serves policy chunks;
- **C** the automatic pipeline is the only part with motion authority and
  the only writer of the run journal.

## Contracts (`levi.aeri.*.v1`)

| Schema | From → to | Model(s) |
| --- | --- | --- |
| `levi.aeri.event.v1` | A → C | `EventProposal` |
| `levi.aeri.judgement.v1` | A → C | `Judgement` or `JudgementUnavailable` (field `kind`) |
| `levi.aeri.scene.v1` | A → C | `SceneAssessment` or `SceneUnavailable` |
| `levi.aeri.runtime.v1` | B ↔ A/C | `WorkloadSpec`, `ResourceLease`, `AdmissionRejected`, `ResourcePressure`, `PolicyHandle`, `ChunkRequest`, `ChunkResponse`, `QuiesceAck`, `RuntimeUnavailable` |
| `levi.aeri.run_event.v1` | C only | `RunEvent` (one journal line) |

Every message carries `schema`, `minor`, `run_id` and `emitted_wall_ns`
(wall clock, audit only, never compared).

**Reading a message.** Always use `aeri.parse(raw, contract)` (or
`aeri.validate(dict, contract)` for a message built in Python). It refuses,
with an `AeriError` whose `code` says why:

| Code | Cause |
| --- | --- |
| `E_TOO_LARGE` | more than 256 KiB |
| `E_JSON` | not JSON |
| `E_DUPLICATE_KEY` | a key appears twice in one object |
| `E_NONFINITE` | `NaN`, `Infinity`, or a number that overflows (`1e400`) |
| `E_CONTROL_FIELD` | a robot or reset command key anywhere in an A or B message (`robot_stop`, `execute_reset`, `go_home`, `resume`, `command`, any `robot_`/`execute_`/`cmd_`/`force_` prefix…), after Unicode normalisation: compatibility forms folded, zero-width, soft-hyphen and combining characters dropped, camelCase split, case folded, and spaces, `-`, `.`, `/`, `:` read as `_` (so `robotStop`, `robot.stop`, `ｒｏｂｏｔ＿ｓｔｏｐ` are all caught) |
| `E_SCHEMA` | wrong schema id, wrong type (strict: `true` is not `1`, `"1"` is not `1`), missing field, value out of range |
| `E_SCHEMA_TOO_NEW` | a newer `minor` than this reader knows (fail closed) |
| `E_UNKNOWN_FIELD` | a field the contract does not define, at any depth |
| `E_INCONSISTENT` | fields that contradict each other (below) |
| `E_SPEC_MISMATCH` | with `specs=`: a predicate the cited spec does not declare |

`model_validate_json` is not used: it silently keeps the last of two
duplicate keys. Pydantic's default (lax) mode turns `true` and `"1"` into
the integer 1; the AERI models are strict and refuse both. Tests pin both
behaviours.

**Three kinds of result, never mixed.** `decision: confirmed | rejected`;
`decision: unknown` (the evidence was read and does not settle it; it needs an
`unknown_reason`); and `kind: unavailable` (nothing was judged: gate closed,
busy, timeout, model error…). Neither "unknown" nor "unavailable" is ever a
success. Only `gate_closed`, `busy` and `admission_rejected` (with
`retry_after_ms`) may be retryable.

**Consistency rules (selection).** `confirmed` needs at least one required
predicate, all true, and no confirmed or undecided veto; `rejected` needs a
false required predicate or a confirmed veto. A scene is `ready` only when
every required predicate is true; `failed_predicates` and
`unknown_predicates` must list exactly the required predicates that are
false or unreadable. `valid_until_ns` is later than `produced_ns` and at
most `MAX_RESULT_VALIDITY_MS` (30 s) after it; a lease lasts at most
`MAX_LEASE_MS` (10 min). An episode id is `<run_id>.<forward|reset>.<NNNN>`
and must belong to the message's run. A policy endpoint is loopback only and
never names port 5000, 5001, 5100, 7470 or 8000. An episode result follows
its goal verification exactly: `verified` is `success`, `contradicted` is
`failure`, `undecided` and `unavailable` are `unknown` (not judged is never
counted as a failure). When a judgement carries the online judgement's own
values (`legacy_c5`), they must agree with the decision: an undecided answer
is `unknown` / `model_undecided` whatever its outcome (a success with an
undecided veto, a disputed exemption or a missing input is undecided), a
decided success `confirmed`, a decided failure `rejected`. The run event has no field for operator labels, and its
states are the 15 AERI states only. These cross-field rules are not
expressible in JSON Schema, so the snapshots cannot see them change: the
`E_INCONSISTENT` fixtures guard them.

**Clocks.** All `*_ns` fields of a message share its `clock_domain`, written
`host-mono:<boot_id>` for this machine's monotonic clock.
`aeri.check_fresh(message)` (a judgement, scene assessment or lease) reads
**the consumer's own clock** (`time.monotonic_ns()` and this host's domain;
tests may pass both `now_ns` and `local`, never one alone) and raises
`E_CLOCK_DOMAIN` for another clock domain (it cannot be compared, so it
counts as expired), `E_FUTURE` when `produced_ns`/`granted_ns` is more than
`FUTURE_TOLERANCE_NS` (100 ms) ahead of that clock, and `E_EXPIRED` once the
validity has passed. It is a necessary check, not a sufficient one: the run,
episode, epoch and request fences come on top. A chunk response's
`received_ns` is filled by the receiving side from its own clock, never by
the server, and is for audit only: whether a chunk met its deadline is
decided by `aeri.check_deadline(deadline)` on the receiver's clock (a passed
hard deadline raises `E_EXPIRED`, a soft one returns `False`).

**Versions.** A consumer accepts every `minor` up to its own and refuses a
newer one. A minor version may add optional fields, register event types,
loosen bounds or add control keys. Anything else (a removed field, a new
required field, any change to a closed enum, a type, a pattern or a default,
a shorter control-key list) needs a new major version.

## Schema snapshots

The models are the source. `uv run levi dev check-contracts` checks, besides
the older `docs/architecture/contracts.json`:

1. `docs/architecture/aeri/v1/<contract>.schema.json` against the models,
   byte for byte, spelling out every breaking difference;
2. the models against the snapshots **at `git merge-base HEAD <base>`**. The
   base is `--base <ref>` if given, else the `LEVI_CONTRACT_BASE`
   environment variable, else a local `main`, else `origin/main`; a named
   ref that does not resolve is not replaced by another. A breaking change
   committed together with its rewritten snapshot passes the first check;
   this one catches it, on the branch before the merge (on `main` itself it
   compares `main` with `main`). A base that cannot be read (no git, a
   source tree outside a checkout, no such ref, history too shallow for a
   merge base) fails the check instead of passing it, and says how to fix
   it. CI runs `levi dev check-contracts --base origin/main` with the full
   history fetched (`actions/checkout` leaves no local `main` on pull
   requests and tag pushes). A snapshot missing at the base is a new
   contract.

`aeri.RELEASED` is `False` while v1 is not released: until then a breaking
difference against the base is printed as a note and does not fail. Set it
to `True` when v1 is released; from then on it fails, and a breaking change
needs a new major version.

`uv run levi dev check-contracts --write` rewrites the snapshots (the AERI
schemas and `contracts.json` together: nothing is written when the AERI part
is refused). It refuses a change that is breaking within v1 unless
`--accept-breaking` is given; that flag is only for the time before v1 is
released (it is refused once `RELEASED` is set, and refused without
`--write`). The control-key list, the retryable codes, the forbidden ports
and the validity limits are part of each snapshot (`x-levi-*`), so a change
to them shows up in review.

Fixtures for every contract are in `tests/automatic/fixtures/<contract>/`
(`valid/`, and `invalid/` named `<case>.<ERROR_CODE>.json`); they are
generated by `tests/automatic/aeri_factory.py`.

## The run journal (`levi/automatic/journal.py`)

One run, one directory (`<rollout_root>/.aeri/runs/<run_id>/`, a dot folder
the live service does not scan):

| File | What it is |
| --- | --- |
| `state_journal.jsonl` | the only source of truth: append-only `levi.aeri.run_event.v1` lines, line 0 the run header (plan sha256, contract versions, LEVI commit, reset mode and scene check), each line chained to the previous one by `prev_sha256` |
| `plan.json` | the normalised plan the run started with and its `plan_sha256` (the header's), written once before the header (temporary file, fsync, replace, fsync of the folder) |
| `journal.lock` | the process identity of the single writer, which holds an `flock` on the run folder itself; a second writer is refused (`JournalBusy`), even if this file was removed, and the kernel releases the lock when the holder dies |
| `state.json` | a snapshot derived after each commit (temporary file, fsync, replace, fsync of the folder); never read to decide anything |
| `torn/` | bytes of a torn last line, kept before the file is cut back to whole lines |

**Durability.** Each line is written with one `write` and then `fsync`; the
folder is synced when the file is created. The live service's own JSON
writer (`levi/live/jsonio`) does not fsync and is not used.

**Transactions.** `prepared` is on disk before the caller acts;
`acknowledged` records what the controller reports (`yes`, `no`, `unknown`:
that it executed, not that the goal was reached); only `committed` changes
the state. A real action is committed only after `executed: yes`; anything
else is `aborted`. A `none` action needs no acknowledgement. One transaction
is open at a time, `from_state` is the current state, the control epoch
never goes back, and nothing is prepared after `COMPLETED`.

**Idempotency: rules for the orchestrator.** Transaction ids are unique.

- A **physical action** (`home`, `policy_steps`, a reset start included) is
  always `non_idempotent: true`; the contract refuses anything else.
- Every non-idempotent action carries a **`step`**, assigned by the
  orchestrator and **increasing per (episode, action kind)**. `step: null` on
  a non-idempotent action is refused by the contract; a step that is not
  higher than the last one prepared for that episode and kind is refused by
  the journal (even one never used).
- `idempotency_key = sha256(run_id, episode_id, kind, step)` (helper
  `aeri.action_key`), deliberately **without the control epoch**; the
  contract checks it on every prepared line. A key once prepared is refused
  for good, in every later epoch and after any recovery: the FR3 server
  cannot deduplicate a command, so a physical action is never sent twice.
- Two legitimate actions of the same kind in one episode (a second home)
  simply use the next step.
- **Retry after `executed: no`**: the controller reported that the action did
  not run, the transaction was aborted. A retry is a new logical command: a
  new (higher) step and `retry_of: <transaction id>` naming that closed
  transaction, of the same kind and episode. `retry_of` pointing at an
  action whose outcome was `yes`, `unknown` or never acknowledged is
  refused; an `unknown` outcome goes to `FAULT_LOCKED`, never to a retry.

`by_command(command_id)` returns what an operator command already did, and `expected_seq=` makes an append a
compare-and-set on the next line number.

**Reading back.** Only a last line that has no newline, or that cannot be
decoded as JSON, is **torn** (a crash: each line is one write followed by
fsync, so a crash leaves at most a line without its newline): it is ignored
and, when a writer reopens the journal, set aside in `torn/`. A whole line
that decodes but does not chain to the line before (an edit, which a crash
never produces; this is stricter than design note X1 §5), a whole chained
line that fails the contract (a newer `minor`, an unknown field, a broken
rule), a bad line anywhere before the last, or lines that break the
transaction rules make the journal **corrupt**: nothing is cut, it opens
read-only, is never written again, and both `Journal.state` and
`Scan.effective_state` say `FAULT_LOCKED`.

**Recovery.** `Journal.open(...)` then `recover(authority=<recovery
principal>)` after any restart. It never replays or sends anything:

- the run reached `COMPLETED`: nothing to do;
- a corrupt journal: reports `FAULT_LOCKED` / `journal_corrupt` and writes
  nothing;
- anything else (a dangling transaction, or a run stopped in any state,
  `WAIT_HUMAN` included): the dangling transaction is aborted with a
  `crash_before_commit` note, and a new transaction under a new control
  epoch moves the run to `FAULT_LOCKED` / `recovery_ambiguous`. The new
  epoch voids every motion token issued before the crash.

Leaving `FAULT_LOCKED` takes an operator's command: the journal accepts a
transaction out of it only from an operator with a `command_id`, only to
`PREFLIGHT`, and with a `none` action (a recovery may only re-enter
`FAULT_LOCKED`). A commit must keep the reason, episode and policy epoch it
prepared. Tests kill a child process with SIGKILL at each crash point
(`before_prepared`, `after_prepared`, `after_execute`,
`after_acknowledged`, `after_committed`) and cut the file at every byte;
recovery is consistent in every case and the stand-in robot command is
never repeated.

**Run header and plan.** `Journal.create(..., reset_mode=, scene_check=,
plan=)` writes the two modes (code names) into the header only when they
are given, and every line at the header's minor: a new run is written at
`aeri.MINORS["run_event"]` (1), and the header's `contracts` list names each
contract at its own minor. The orchestrator always passes its config's
`reset_strategy` and `scene_check`; the dry run also passes the job's
plan. The plan must hash to `plan_sha256` (`journal.plan_digest`, the rule
of `load_job`); a `plan.json` already in the folder must hold the same
`plan_sha256`, on create and on every open, and is never overwritten.
`journal.read_plan(run_dir)` reads it back (refused, `E_PLAN`, when it is
not JSON or its plan does not hash to its digest). A plan whose digest
would change once read back from JSON (keys that are not text) is refused
before anything is written. A damaged `plan.json` refuses every open, so
the run cannot be recovered until it is dealt with: the run header is the
authority, so move `plan.json` aside and reopen (an open with `plan=`
writes it again, checked against the header's `plan_sha256`).

Reopening (`Journal.open(..., reset_mode=, scene_check=, authority=,
plan=)`, which `Orchestrator.restore` calls with its config) refuses a
mode the header names differently: `E_PLAN`, a `run_header_mismatch` note
when an authority is given (one per distinct mismatch: a supervisor that
restarts the run again and again does not grow the journal), and the
header is never rewritten. A header
without the modes (a run_event minor-0 log) and a caller that gives none
are not checked. A minor-0 log opens, takes appends and recovers as before,
and every line appended to it stays at minor 0: one log never mixes
minors. `plan=` on reopening keeps `plan.json` for a run that started
without one. A process killed while the header is written leaves no run
(the folder locked, an empty file, a torn header, or `plan.json` alone):
`open` says `E_EMPTY` and the run is created again; killed after the
header, the run exists and recovers to `FAULT_LOCKED`.

A reader refuses a log of a minor newer than its own
(`E_SCHEMA_TOO_NEW`): the journal counts as corrupt and the run is
`FAULT_LOCKED`. Code from before run_event minor 1 (before commit
`acbb56c`) reads the logs new runs write that way (fail closed: read only,
nothing written). Code from `acbb56c` up to `c8c9836` reads minor 1 but
predates this writer: it takes a new log over, appends minor-0 lines to it
and checks neither the modes nor `plan.json`. The reader does not enforce
one minor per log (that would turn a rolled-back run corrupt), so do not
reopen a run with older code.

**Limits.** Only the run folder and its parent are synced at creation, not
every ancestor; the journal is never rotated while a run lasts (a run
writes a few lines per transition, not per control step).

## The state machine (`levi/automatic/state_machine.py`)

The contract has 16 states, including `FORWARD_JUDGING`, `RESET_JUDGING` and the optional `GRASP_ASSIST` (the takeover before a reset policy, below). These states mean motion is paused while evidence is judged. The UI must show that pause and judgement explicitly, keep the run active, and disable human reset until it enters `WAIT_HUMAN`. The explicit event-pause mode moves from `*_ACTIVE` to `*_JUDGING`, then seals to `WAIT_HUMAN` or resumes to `*_ACTIVE` with a fresh journal transaction and epoch.

The normal path of a run:

```
PREFLIGHT -> VERIFY_INITIAL -> FORWARD_ACTIVE -> FORWARD_STOPPING -> FORWARD_FINALIZE
  -> ROBOT_HOME -> SCENE_ASSESS -> FORWARD_ACTIVE (next episode) ... -> COMPLETED
VERIFY_INITIAL / SCENE_ASSESS -> RESET_ACTIVE -> RESET_VERIFY -> RESET_FINALIZE
  -> VERIFY_INITIAL (home first, then a fresh initial-state check)
```

`TRANSITIONS` lists, for each allowed `(from, to)`, the reasons, the
principals (`orchestrator`, `operator`, `safety_guard`, `recovery`) and the
one action kind a transition may name; `check_transition` refuses anything
else (`E_ILLEGAL`, `E_REASON`, `E_AUTHORITY`, `E_ACTION`, `E_STEP`,
`E_EPISODE`, `E_RESULT`), and `check_journal` re-reads a whole journal
against the same table. The rules that matter most:

- motion states (`FORWARD_ACTIVE`, `RESET_ACTIVE`) are entered by the orchestrator
  with `policy_steps`: from a scene decision (`VERIFY_INITIAL`, `SCENE_ASSESS`),
  or from the corresponding journalled `*_JUDGING` state in explicit event-pause mode;
- `policy_steps` and `home` are physical and not idempotent: the action must
  say `non_idempotent` and carry a `step` (`step=None` is refused). The
  orchestrator numbers the physical actions of an episode (0: its steps,
  1: its home) and never reuses an episode number, so the journal's
  idempotency key refuses a second attempt in any epoch, after any recovery;
- every live state may move to `FAULT_LOCKED` (orchestrator, safety guard or
  recovery). `WAIT_HUMAN` and `FAULT_LOCKED` are left only by an operator's
  command (`command_id`) to `PREFLIGHT`, never straight back to motion. An
  operator principal always names its command, on every rule;
- the home after a forward episode is `ROBOT_HOME -> SCENE_ASSESS` with the
  reason `robot_home_reached`; after an operator's stop the run may instead
  go `ROBOT_HOME -> WAIT_HUMAN` (`operator_stop`, the operator's command, no
  motion);
- the episode result is committed on `FORWARD_FINALIZE -> ROBOT_HOME`,
  `RESET_FINALIZE -> VERIFY_INITIAL | WAIT_HUMAN`, and on a move from an
  episode state to `FAULT_LOCKED` (an episode ended by a fault: its result
  says `task_outcome: unknown` and the fault as `stop_reason`, following
  pipeline §4.3 where the design X1 §2.5 had no result; the stop reasons
  gained `recorder_failed` and `home_failed` for this). An episode that ran
  no step discards its recording (`recorder_abort`).

**Motion fence.** `MotionFence` holds the one current `MotionToken`
(`run_id`, `transaction_id`, `control_epoch`, `kind`, `episode_id`,
`policy_epoch`, expiry on the orchestrator's clock). A robot adapter calls
`fence.check(token, kind, now)` before every command. Policy-step tokens are
issued after the commit into an active state; a home token between the home
transaction's prepared and acknowledged lines. The orchestrator revokes the
token before it checks or prepares any other transaction, so a late thread,
a late chunk or a refused transition cannot leave motion authorised.

## The orchestrator (`levi/automatic/orchestrator.py`)

`Orchestrator.create(run_dir, RunConfig, robot=, policy=, recorder=, events=,
verifier=, scene=, clock=, fence=)` starts a run; `run()` drives it until it
needs a person (`WAIT_HUMAN`, `FAULT_LOCKED`) or ends (`COMPLETED`). Every
state change is `prepare` (synced) -> act -> `acknowledge` -> `commit`;
`executed: no` aborts and moves to `WAIT_HUMAN` or `FAULT_LOCKED`,
`executed: unknown` always to `FAULT_LOCKED`. Nothing is retried
automatically.

- **Threads.** `run()` belongs to one thread; `stop()` and `resume()` may
  come from any thread. One re-entrant state lock serialises every "read the
  state, check, prepare, commit", so no transaction is prepared from a state
  other than the one it was checked against. `stop()` never waits for it:
  it registers the stop at once (in a registry the loop reads at every step
  and before every episode, under its own small lock) and returns
  `stop_requested`, even while an adapter call inside a transaction is slow
  or hung. A new stop registered after a `WAIT_HUMAN` commit ends that
  waiting run (`COMPLETED`, `operator_stop`): with the lock free within
  50 ms, `stop()` completes it itself; otherwise the runner completes the
  pending intent at its next waiting safe point, without another request.
  `stop()` does not hold
  the robot itself (that is the next safe point of the loop, or, when an
  adapter hangs, the robot side's watchdog and the token's expiry). A stop
  registered before that wait's commit takes effect by bringing the run
  to a person, whatever the wait's reason; those earlier registrations are
  consumed (ids beyond the first are noted as `stop_commands_merged`).
  Repeating one of those ids never turns it into a command to end the run.
  Registrations after the commit, including while its listener still holds
  the state lock, keep their separate completion intent. Each command id
  keeps its registration generation and committed state/sequence; completion
  rechecks the exact waiting commit under the state lock and occurs once,
  without Home, gripper release or policy replay. A resume
  clears only the stops registered before it began (written as a
  `stop_command_lost` note); a stop that arrives during a resume survives
  it and takes effect at the next decision point. A stop that arrives while
  the run is completing on its own (its last transaction to `COMPLETED`
  already under way) cannot act: that commit consumes it and notes it as
  `stop_command_overtaken`; nothing moves after it. An intent from an older
  wait cannot complete a later wait. `FAULT_LOCKED` and SIGTERM retain their
  existing rules; a signal while waiting still exits without a typed stop.
- **Exceptions.** Any exception escaping the loop (an adapter, the journal)
  revokes the motion token first, then holds the robot, closes an open
  transaction as `executed: unknown`, moves the run to `FAULT_LOCKED`
  (`watchdog_timeout`) and only then propagates. When even that cannot be
  written, the orchestrator halts in memory (`halted`): it refuses to run or
  resume, and a restart (`restore`) recovers from the journal.
- **Notes.** Audit notes from the loop (dropped chunks or judgements, bad
  events) are counted in memory and written as one summary line per code at
  the next transaction boundary, at most `note_lines_per_episode` lines per
  episode (then one `notes_suppressed` line, and another at the end of
  `run()` for anything suppressed since); nothing is fsync'd per note inside
  the loop. Notes that explain a lock or a disputed verdict
  (`orchestrator_exception`, `hold_failed`, `motion_unacknowledged`,
  `recorder_error`, `early_stop_disputed`, `stop_command_lost`,
  `stop_command_overtaken`) are written
  beyond the budget. A hold, a quiesce or a move to `FAULT_LOCKED` acts
  first; the backlog of notes is written after it.
- **Inside an episode** the loop never waits for a judgement: requests are
  submitted and collected with a zero timeout, and withdrawn after
  `judge_request_timeout_ns`. A chunk is waited for at most its hard
  deadline and accepted only for the current policy epoch, request and
  episode, on time by C's own clock, with the right dimensions and
  `valid_from_action_index >= action_start_index`; anything else is dropped
  with a journal note (`chunk_dropped_*`). The first chunk of an episode (no step done yet) may take `chunk_first_timeout_ns` (1.5 s; later chunks keep `chunk_timeout_ns`, 0.5 s; RELAXED[2026-11-17], was 0.5 s for every chunk). A real `policy_error` before the first step is asked once more (`chunk_retry_first` note) before it stops the episode (RELAXED[2026-11-17], was: the first one stopped it). `chunk_failure_limit` (5; RELAXED[2026-11-17], was 3) failures in
  a row stop the episode (`policy_error`).
- **Safety.** A latched guard or a red light stops at once into
  `FAULT_LOCKED` (`safety_stop`, by `safety_guard`); a command the robot did
  not acknowledge (`unknown`) is `watchdog_timeout`; a recorder failure is
  `recorder_failed` and the rollout becomes `incomplete_*` with no
  `.complete` marker; a failed home is `home_failed`. Every home first
  passes the safety check (no latch, no red light), else `safety_stop`.
- **Scene.** Unknown or unavailable never skips a reset: with
  `on_scene_unknown = "reset"` (default) the reset policy runs, otherwise the
  run waits for a person; `max_reset_attempts` bounds the resets between
  two forward episodes. A reset that reaches its horizon is sealed, homed
  and waits for a person (`reset_horizon_exhausted`).
- **Results.** The forward result is committed before the home
  (`robot_home: not_attempted`, `scene_reset: unknown` at that moment);
  `task_outcome` follows `goal_verification` exactly, so unknown and
  unavailable are never a success. A final judgement is always asked once
  the policy is quiesced; an early stop (`goal_verified`) is a success only
  when that final judgement confirms it too, otherwise it is `undecided`
  (or `unavailable`) with an `early_stop_disputed` note. The final judgement
  must cover the end of the episode: its evidence from step 0 through the
  last step, observed no earlier than the request (after the quiesce);
  otherwise it is dropped (`judgement_dropped_stale`) and the goal is
  `unavailable`. Camera frames
  unchanged for `camera_stall_limit` observations, or a judge ignored for
  contract violations, make the final judgement `unavailable`. An episode
  counts towards `episodes` only once its rollout is sealed complete.
- **Stops.** A stop is checked before the scene assessment, after it,
  inside the transaction that opens the episode and at every step: a stop
  never opens a new episode. An episode the stop caught before its first
  step is discarded (`incomplete`, `unknown`), not counted and not homed;
  the run waits for a person. After a stop that interrupted steps, the arm
  is homed first (`home_after_operator_stop = true`, the design's path) or
  left where it stands (`false`) before the run waits for a person. Both
  rules hold for forward and reset episodes (`ROBOT_HOME -> WAIT_HUMAN`,
  `RESET_FINALIZE -> WAIT_HUMAN` without a home), and for a stop that
  arrives after the steps ended (during the quiesce, the final judgement or
  the seal).
- **Restart.** `Orchestrator.restore(run_dir, config, ...)` opens the
  journal and runs its recovery: every run that had not completed is
  `FAULT_LOCKED` (`recovery_ambiguous`); nothing is replayed. When the crash
  cut an episode short (the last committed state is inside an episode with
  no result), that move carries the episode's result: `task_outcome:
  unknown`, `stop_reason: orchestrator_crash`, the rollout `complete` only if
  its seal was committed, and `robot_home: failed` when a home was prepared
  and never committed (it may have run). Counters
  (episode numbers, policy epoch, completed episodes) are read back from
  the journal.
- **Operator commands.** `resume(command_id, expected_seq=,
  environment_handled=True, health_rechecked=True)` moves `WAIT_HUMAN` or
  `FAULT_LOCKED` to `PREFLIGHT`, where the run stays until `run()` is called
  again (a resume moves nothing by itself); repeating a command returns its first
  result (a command id another command used is refused), a stale
  `expected_seq` is refused. `stop(command_id)`: the same stop again, while
  pending (`stop_requested`, repeated) or after it took effect and before
  the next resume (`repeated`), changes nothing, so it never ends a run that
  is already waiting for a person; an id a resume used, or a stop id used
  before the last resume, is refused (`command_used`), and the stop must be
  sent again with a new id. `stop(command_id)` stops the
  current episode in a controlled way and waits at the next decision point;
  in `WAIT_HUMAN` it ends the run (`COMPLETED`).
- **AERI state on the client's session file (C2).** See
  `adapters/legacy_live.py` below.

`RunConfig` holds every parameter (episodes, horizons, timeouts, limits,
`termination`). The run's sequence numbers, steps and episode numbers come
from the journal, so a seeded run on fakes replays identically.

## The termination arbiter (`levi/automatic/termination.py`)

Four stages, never skipped: a **candidate** (an event of priority
`goal_candidate` or of a type in `goal_event_types`) -> **evidence** (one
request at a time, covering the candidate and `settle_steps` after it) ->
**confirmation** (a fresh `confirmed` judgement for this run, episode,
target and request, not overtaken by a retraction; `confirmations` in a
row) -> a **stop request** (`goal_verified`).

Never a stop: `unknown`, `unavailable`, a timeout, a judgement for another
run or episode, an unsolicited or repeated answer, an expired one, one from
another clock domain or produced in the future, one whose evidence ends
before the settling window, a contract violation. Each is dropped with a
note and the episode goes on to its horizon (`on_unknown:
continue_to_horizon`, the only v1 policy). A dropped answer withdraws its
request so the arbiter never waits for ever; after `violation_limit`
contract violations the judge is ignored for the episode (and gives no
final judgement), and after as many event contract violations the event
provider is cut off for the episode; either way the run waits for a person
at the next decision point (`contract_violation_limit`), before the end of
the run. A late event never moves the candidate back, and a confirmation
must cover the candidate (`observed_from_step` at or before it).

| `TerminationConfig` | Default | Meaning |
| --- | --- | --- |
| `allow_early_stop` | `true` | `false`: confirmations are recorded, never acted on |
| `min_steps` | 10 | no request before this step |
| `settle_steps` | 8 | the evidence reaches this many steps past the candidate |
| `cooldown_steps` | 15 | steps between two requests |
| `max_requests` | 6 (20 with `event_pause_judge`) | requests per episode |
| `confirmations` | 1 | confirmed judgements in a row for a stop |
| `control_fraction` | 0.0 | share of episodes without early stops (chosen from the episode id with `control_seed`), to measure false early stops |
| `goal_event_types` | `object_settled` | event types that make a candidate |
| `violation_limit` | 3 | contract violations before the judge is ignored |

The defaults are not calibrated on any data.

## Reset arbitration (`scene_assessment.py`, `reset_manager.py`)

The machine contract and its presentation are separate. `describe()` (including
`format` and `view_rule`), `plan.contract`, and the plan digest remain frozen
machine/audit data; CLI JSON preserves those values. The plan API exposes only
contract identity/version/status, and the pending card exposes identity/status
and predicates. The UI renders status through its English/Chinese catalogue,
not by translating or rewriting the frozen description. Currently neither
`FORMAT_STATUS` nor `VIEW_RULE` is displayed by these views. This boundary has
regression candidates; it does not establish runtime validation or a current
user-visible defect.

**Only a `ready` scene with enough evidence skips a reset.** A scene
assessment is the provider's claim; `scene_assessment.arbitrate` reads it
against the task's **Initial State Contract** (`RunConfig.initial_state`):

| Assessment | Verdict |
| --- | --- |
| `ready`, every required predicate of the contract read true, at least `min_evidence_refs` **distinct** frame or clip references (the same reference twice counts once), from **every** preferred view (`require_all_views`, when `require_visible_evidence`) | `ready`: the next forward episode starts |
| `ready` that leaves out or does not read a required predicate | `unknown` (`scene_missing_predicate` note) |
| `ready` without a reference from every preferred view | `unknown` (`scene_missing_view` note) |
| `ready` with too few distinct references | `unknown` (`scene_insufficient_evidence` note) |
| any assessment observed before it was asked for (before the home or the reset's end) | `unavailable` (`scene_dropped_stale` note) |
| `ready` without a contract | `unknown` (`scene_no_contract` note) |
| an assessment of another contract | `unavailable` (`scene_contract_mismatch` note) |
| `reset_required`, `unknown`, unavailable | as they are |

**Without a contract no scene is ready** (`initial_state = None`, the
default): a `ready` needs a contract and its evidence, so no forward
episode can start, and no reset runs either (none could make the scene
ready): the run waits for a person at every scene check. `levi automatic
validate` refuses such a job for a real run (`validate --dry-run` and
`run --dry-run` still run it, with a warning). **The
contract file is a draft (HA-23):** its format below is the smallest one
that carries pipeline §6.1 and waits for the user's confirmation, and so
does the **view rule**: a reference names its camera view by the text
before its first `:` (`<view>:<frame>`); the view names come from the
contract's `observations.preferred`, never from the code.

```yaml
initial_state:
  id: stack-plates-initial
  version: "1"
  status: draft            # draft until the user confirms (HA-23)
  robot:
    home_pose: fr3_safe_home
    gripper: open
  predicates:
    required: [object_at_source, gripper_open]
    optional: []
  observations:
    preferred: [side, wrist]
    require_visible_evidence: true
    min_evidence_refs: 1
    require_all_views: true   # every preferred view in the evidence (HA-23)
```

`scene_assessment.load_contract(text)` reads it. The reader takes a strict
YAML subset (no new dependency): block mappings indented by spaces, lists
of scalars (`- a` or `[a, b]`), quoted or plain scalars, `true`/`false`/
`null`, finite numbers and `#` comments; tabs, anchors, aliases, tags,
block scalars, flow mappings, several documents and duplicate keys are
refused, and unknown keys too. A document that starts with `{` is read as
JSON. The predicate names are the scene provider's: the contract
registers `(id, version)` with exactly these names for `aeri.parse`.

**What happens when the scene is not ready** is the reset strategy's choice
(`RunConfig.reset_strategy`, `reset_manager.py`):

| Strategy | Not ready |
| --- | --- |
| `single_reset_policy` (default) | `reset_required` runs the reset policy; `unknown`/`unavailable` too with `on_scene_unknown = "reset"`, else a person; at most `max_reset_attempts` resets between two forward episodes, then a person |
| `human_assisted` | always a person (no reset policy runs) |

`human_assisted` is the "policy evaluation only" mode (reset by hand,
AUT-22); the arbitration does not depend on `single_reset_policy`. After
the person's resume the system checks the scene again (the second
confirmation, design X2 §1.2) and **only `ready` starts the forward
episode**: `unknown`, unavailable, a contradicting or mismatched answer,
evidence observed before the request or too thin, an answer about another
episode all wait for the person again, with the cause in a note. A scene
check that can never answer would make the run go back and forth between
`WAIT_HUMAN` and `VERIFY_INITIAL`; launching that mode without a scene
provider is refused (`cli.launch_problems`; a person attesting the scene,
`operator_attested` of design X2, is a later task). `atomic_skill_sequence` and `scripted_safe_reset`
(pipeline §6.4) are refused in v1. `reset_manager.check_plan` refuses a
strategy that would start a forward episode on any scene but `ready`, and
`check_after` one that
would go on after a reset that reached its horizon, was stopped or lost
its policy, or retry after a stop. A verified reset always goes on to the
next scene check, where a stop that arrived late (during the quiesce or the
reset's scene check) takes effect: the run waits for a person with the
reset's result as it was, homed first unless `home_after_operator_stop` is
false. A strategy that breaks a rule hands over to a person
(`strategy_refused` note), it never locks the run. A reset at its horizon is sealed (the failed rollout is kept, its
result `failure` / `horizon_exhausted`), homed, and waits for a person; a
failed home locks the run (`home_failed`) and nothing moves again until an
operator's resume, which leads through `PREFLIGHT` and a fresh
initial-state check. A repeated resume (same command id) resumes once.

## Provider adapters (`levi/automatic/adapters/`)

**Fake providers (`events.py`).** `FakeEventStream`, `FakeGoalVerifier` and
`FakeSceneAssessor` hand over bytes of the contracts and are read with
`aeri.parse`; scripts set the decision (`confirmed`, `rejected`, `unknown`,
`ready`, `reset_required`), an unavailable code at submit or collect, a
delay, an expired, future or other-domain validity, a newer minor, a
control key, contradicting predicates, an unregistered predicate, another
episode or request. `make_request` refuses any request carrying operator or
evaluation keys or a robot command.

**Online judgement (C5) -> judgement (`legacy_live.py`, `from_c5`).** Only
public names of `levi.live.online` are read; nothing there is changed.

| C5 `status` | Condition | Result |
| --- | --- | --- |
| `ok` | `undecided` (also an undecided success) | `unknown` / `model_undecided` |
| `ok` | `outcome=success` | `confirmed`; when the answer fields do not both support it, `unknown` / `conflicting_predicates` |
| `ok` | `outcome=failure` | `rejected` (with a confirmed `c5-rule` veto when both fields look fine) |
| `unavailable` | `gate_closed`, `gate_pending`, `busy`, `service_busy` | `Unavailable`, retryable: a degradation, not an error |
| `unavailable` | `cold_start`, `vllm_starting`, `no_room`, `wake_failed`, `vllm_failed`, `shutting_down` | `Unavailable`, not retryable |
| `error` | `timeout:` | `Unavailable(timeout)`: a timeout is never `unknown` |
| `error` | `invalid_answer:`, `model_error:`, `internal_error:`, `invalid_request:` | `Unavailable(invalid_answer / model_error / provider_error / contract_violation)` |
| other | | `Unavailable(contract_violation)` |

The mapped judgement always keeps C5's own values (`legacy_c5`), and the
contract re-checks the mapping against them: a wrong mapping is returned as
`Unavailable(contract_violation)` (with the values in `detail`), never let
through without its audit copy.

**AERI state -> client session state (C2).** Only the client's seven states
are written; every state in which a policy may infer is `running`:

| AERI state | C2 state of the active role's file |
| --- | --- |
| `PREFLIGHT` | `standby` |
| `VERIFY_INITIAL`, `SCENE_ASSESS`, `WAIT_HUMAN`, `FORWARD_FINALIZE`, `RESET_VERIFY` | `waiting_reset` |
| `FORWARD_ACTIVE`, `FORWARD_STOPPING` | `running` (forward file) |
| `RESET_ACTIVE`, `GRASP_ASSIST` | `running` (reset file; the forward file says `standby`; `GRASP_ASSIST` keeps the GPU gate closed while a person takes over) |
| `ROBOT_HOME`, `RESET_FINALIZE` | `homing` |
| `FAULT_LOCKED` | `fault` |
| `COMPLETED` | `finished` (`stopped` after an operator's stop) |

Tests feed every state to the live service's own gate (`gpumgr.gate`) and
cold-start guard: the gate closes for inference exactly while a policy may
infer. Writing `waiting_reset`, or any new state name, for the reset
policy's active state would open it.

## Recorder layer (`levi/automatic/recorder.py`)

`RolloutRecorder(root, run_id=, run_dir=, group=, texts=, media=)` writes
every episode as a rollout folder the live service already reads
(interface C1): `<root>/<group>/<task_folder>/demo_NNNN`, `NNNN` the
episode number, forward and reset episodes in their own task folders
(`RunConfig.forward_folder`, `reset_folder`). Give each run its own task
folders: a number already used in the folder (`demo_`, `incomplete_` or
`discarded_`) is never overwritten; the episode cannot open and the run
locks (`recorder_failed`).

**Sealing** keeps the live service's rule (`levi.live.criteria`): the
steps file (`aeri_steps.csv`) is synced, the media sink finishes,
`events.csv` gets its `episode_end` row and `metadata.json` its
`stopped_at`, `media_storage.video_frames_match_csv` and
`cameras.stall_detection.stalled`, each written whole and synced; both are
read back; **`.complete` is created last** (temporary file, fsync, rename,
fsync of the folder). A failed write anywhere before the marker raises, so
no marker is left on a rollout that is not whole; the run locks
(`recorder_failed`) and the folder becomes `incomplete_NNNN` with
`eval.abort_reason` (`fr3_fault` for a safety stop, which the live service
reads as an FR3 fault). Sealing twice returns the first result.

**Labels.** `eval.outcome` stays `unlabeled`, `eval.verdict_by` is `aeri`,
and there is no `eval.agent_label`: the automatic verdict is recorded in
the run journal only, never as an operator or agent label. `eval.aeri`
names the run and the episode.

**Run manifest** (`<run_dir>/manifest.json`, `levi.aeri.manifest.v1`):
every episode the run opened, its folder and state (`opening`, `open`,
`complete`, `incomplete`), a reset's `after_forward` and a forward
episode's `after_resets`. An entry is written before its folder exists. It
is a derived view; the journal stays the source of truth.

**After a restart** `Orchestrator.restore` calls `recorder.recover(...)`:
every rollout of this run whose seal the journal did not commit becomes
`incomplete_*` (`orchestrator_crash`), its marker removed if a crash came
between the marker and the commit, so a folder never says complete while
the journal says incomplete. Folders of other runs are never touched.

**Session files (C2).** `SessionFiles(root, run_id=, group=, folders=)`
is the orchestrator's `listener`: after every committed state it rewrites
both role files (`<root>/.eval_sessions/<group>__<task_folder>.json`)
with the client's seven states only (table above), ISO times,
`levi.reset_wait_s: null`, `levi.mode: unattended` on the forward file,
`levi.enabled: false` on the reset file, `episode_role` and
`aeri{run_id, state, control_epoch}`. A failed session write is a note
(`session_write_failed`), never a stop. `heartbeat()` rewrites the last
state (the live reader calls a session crashed after 10 s without an
update and with its process gone). Exclude the reset folder from the live
service (`watch.exclude`) so the forward spec never labels a reset.

**Media.** A `MediaSink` (`open`, `frame`, `finish`, `abort`) writes the
capture format (videos, pose and gripper CSVs) and reports its facts. The
default `NullMedia` writes no video. The recorder itself seals a camera
whose frame did not change for `stall_limit` (10) observations as stalled,
so the live service rejects that rollout, as it does the client's.

## Metrics (`levi/automatic/metrics.py`)

`metrics.report(events, labels=, manifest=, termination=, max_steps=,
reset_mode=, scene_check=)` reads a run journal (and the run manifest for
step counts) and returns the groups below; every rate is `{"n", "of", "rate", "wilson95"}` with the
Wilson 95 % interval of the live service's statistics
(`levi.live.stats.wilson`). With the 20-30 episodes of an exploratory check
read the interval, not the rate.

| Group | Metrics |
| --- | --- |
| autonomous | forward episodes, outcomes, `autonomous_success_rate` (unknown stays in the denominator), stop reasons |
| early termination | confusion of early stops (`goal_verified`) against the truth; precision (early stops truly successful / early stops), recall (early stops / truly successful episodes the detector could have stopped: an early stop or the horizon, not an episode a person, a fault or the policy ended), **false early stop rate from the control group only** (pipeline §5.5: control episodes, run to their horizon with the stop withheld, in which the detector would have stopped, among those that truly failed, ran to their horizon, were sealed and carry their control record; the others are counted apart in `left_out` (`cut_short`: ended by a person, a fault or the policy; `not_recorded`: no seal or no control record); `available: false` and no number without them), the treatment group's early stops truly failed / truly failed episodes as `treatment_false_early_stop_lower_bound` (the stop hid what came after it), saved steps (`max_steps` minus the steps run, summed over early stops), control episodes apart, agreement of the verdict with the truth and false successes |
| reset | resets, `autonomous_reset_success_rate`, scene decisions and skips; skip accuracy (a skip on a truly ready scene or a reset on a scene that truly needed one / labelled decisions), wrong-skip rate, unneeded-reset rate, reset durations |
| automation | interventions (moves into `WAIT_HUMAN` or `FAULT_LOCKED`) by reason, resumes, longest run of forward episodes without one, the time people waited (only when the clock domain did not change) |
| turnaround | from episode k's home reached (`ROBOT_HOME -> SCENE_ASSESS` committed) to episode k+1's `FORWARD_ACTIVE` committed, split by the state the run was in: `scene_ms` (`SCENE_ASSESS`), `reset_policy_ms` (`RESET_*`), `human_reset_ms` (`WAIT_HUMAN`, `FAULT_LOCKED`), `verify_ms` (`PREFLIGHT`, `VERIFY_INITIAL`); the parts add up to `turnaround_ms`. `with_person` is the share of turnarounds a person was needed in. A window across a clock-domain change is `unmeasured`; the one after the last episode is `no_next_episode`; one the run is still in is `open`. An episode that ended without its home reached (`ROBOT_HOME -> WAIT_HUMAN` after an operator's stop where the arm stands, `ROBOT_HOME -> FAULT_LOCKED` after a failed home) starts no window: `turnaround_unmeasured` counts every left-out turnaround by reason (`clock_domain_changed`, `not_homed:<state>:<reason>`) |
| per valid episode | `time_per_valid_episode_ms` (the journal's span on the monotonic clock, summed per clock domain, / forward episodes sealed complete; the downtime between a crash and the restart is not in it: `downtime_excluded: true`) and `human_minutes_per_valid_episode` (minutes in `WAIT_HUMAN`/`FAULT_LOCKED` closed by a resume or an operator's stop / the same count; a wait the run is still in is `open_waits`; a fault during a planned wait makes the rest of it unplanned); `value` is null with no valid episode |
| scene decisions by a person | with `scene_check: operator_attested` a person answered the scene checks: those decisions are listed in `scene_decisions_by_human` and left out of the reset group's skip accuracy, which is a machine provider's |
| agreement | the automatic verdict against the operator's own label, in total and by how the episode ended (`by_ended_by`: `budget`, `early_stop`, `operator_stop`, `unknown`); see "Operator labels and the dual-label comparison" below |

**Comparable across reset modes** (design X2 §1.2). The report head names
`reset_mode` (`single_reset_policy`, or `human_assisted`: policy evaluation
only, a person resets the scene) and `scene_check` (`provider` or
`operator_attested`), and `mode_source` says where each came from: the
caller, the run header (contract minor 1), the manifest (a forward
episode a person reset the scene for: `episodes[*].preceded_by:
human_reset` or a non-empty `after_human_resets`), the journal (a reset
episode means the reset policy), a default (`provider`), or `unknown`. `comparable` lists the fields that mean the same in both modes;
compare runs of different modes on those only (`mode_specific` lists the
rest). In `human_assisted`, a scene check (`VERIFY_INITIAL`/`SCENE_ASSESS`)
sending the run to `WAIT_HUMAN` for `scene_reset_required`/`scene_unknown`
is a **planned** intervention: it is how that mode resets. Everything else
is **unplanned**: `FAULT_LOCKED`, a reset policy out of attempts, a failed
preflight, an operator's stop. `automation` keeps its earlier keys
unchanged and adds `planned`, `unplanned` (by reason, and the unplanned
share with its interval), `longest_run_without_unplanned` (comparable),
`longest_run_without_any_human` (every intervention, as
`longest_run_without_intervention`) and `person_ms`. A run whose mode is
unknown (a minor-0 journal without a reset episode, called without the
mode) counts every intervention as unplanned, which never flatters it.

**Four kinds of label, never mixed** (pipeline §9.4).
`autonomous_verdict` is the journal's own episode result: never written
anywhere else, never called ground truth (its rates are `autonomous_*`).
`posthoc_verdict`, `operator_label` and `adjudicated_ground_truth` live in
`<run_dir>/labels/<kind>.jsonl`, one append-only file per kind (each line
synced), written with `LabelStore.add(kind, episode_id, value, subject=,
by=)`. Adding a label never touches another kind's file; a second label of
the same kind, episode and subject is refused unless it says
`supersede=True`, and then it is appended (the first stays). `by` is an
opaque principal id (no names, no addresses). Subjects: `task_outcome`
(`success`/`failure`; an `operator_label` may also say `discarded` or
`unclear`, never truth) and `initial_state` (`ready`/`reset_required`: did
the scene need a reset before the episode that started). The truth for the
rates is the adjudicated label where there is one, else the operator's
(`truth="adjudicated"` uses adjudicated labels only); episodes without one
are counted as `unlabeled` and left out.

A label file whose last line was cut short (a crash mid-write) is not lost
data: before the next label the torn bytes are moved to `labels/torn/` and
the file is cut back to whole lines, under a lock that also covers the
check for an earlier label. A whole line that cannot be read makes the
file unusable until a person looks at it (never skipped).

**Control episodes** (`termination.control_fraction`, `control_seed`: the
share and the draw, parameters pending the user, HA-23) are recorded in the
run manifest: each sealed episode has `control` and, for a control
episode, `would_stop_step` (where the detector would have stopped, or
`null`).

## Operator labels and the dual-label comparison

The operator gives each ended forward episode their own outcome label,
kept apart from the run's automatic verdict, and the two are compared
(T-CL-14). This is the same dual-label check as on the robot's own path
(`levi live`, `agreement.by_ended_by`), here for AERI runs in both reset
modes; with `human_assisted` the operator labels the episode that just
ended while resetting the scene.

**What a label says.** `operator_label`, subject `task_outcome`, takes
`success`, `failure`, `discarded` (the episode should not count) or
`unclear` (the operator could not tell). `by` is an opaque principal id
(no names, no addresses). An episode may be labelled again: each label is
appended to `<run_dir>/labels/operator_label.jsonl` and the latest one is
the current value, the earlier ones stay on file. `discarded` and
`unclear` are never truth: an episode whose current operator label is one
of them has no operator truth (an adjudicated label still gives it one).

**When.** `metrics.label_operator(run_dir, episode_id, value, by=)` labels
a forward episode whose result the run journal committed, whatever ended
it (an early stop, the budget, the operator, a fault), while the run goes
on, while it waits for a person, or after it ended. An episode that has
not ended, does not exist, or is a reset episode is refused. The label
channel reads the journal without its lock and never writes it, the
manifest, a rollout or a session file: only the label file (and the
labels' lock file).

**Blind first.** The operator judges before seeing what the run decided.
The first `success` or `failure` label of an episode reveals its automatic
verdict; `discarded` and `unclear` reveal nothing. Every operator outcome
label records, decided under the labels' lock, `verdict_revealed_before`
(was the verdict already revealed when it was written) and
`reveals_verdict` (this label revealed it), so the reveal itself is on
file. Revealed is per episode, not per person: the card shows the verdict
to whoever looks from then on.

The waiting card (`recorder.pending_card`) has an `operator_label` block
for the forward episode that ended last: its current label (null when not
labelled yet), `blind_label` (the first success/failure label), `revealed`,
`revised_after_reveal`, how many labels it has, the values allowed,
`ended_by`, and the automatic verdict only once revealed; until then
`automatic_verdict` and `ended_by` are null, `automatic_verdict_hidden` is
`hidden_until_labelled`, and `agrees` (the blind label against the
verdict) is null. The card is blind by default: until the reveal it also
hides `task_outcome`, `goal_verification` and `stop_reason` in
`last_episode` (`verdict_hidden`), because an early stop
(`goal_verified`) is never a failure and so tells the operator what the
detector decided. `pending_card(run_dir, blind=False)` keeps
`last_episode` as it was before (the operator_label block still hides the
verdict). `levi automatic label` prints neither the verdict nor how the
episode ended.

**How an episode ended** (`ended_by`, from the episode's stop reason in
the journal): `budget` (`horizon_exhausted`), `early_stop`
(`goal_verified`), `operator_stop` (`operator_stop`), else `unknown` (a
fault, the policy, a watchdog, a crash, no reason).

**The comparison** (`metrics.report(...)["agreement"]`). The automatic
verdict is the episode's final judgement in the journal
(`goal_verification`: `verified` is success, `contradicted` failure,
`undecided` undecided, `unavailable` none). Only episodes the operator
called success or failure are compared, by their **blind label** (the
first success/failure label, written before the reveal); a later change
is kept on file and becomes the current value and the truth, but the
comparison counts it only in `revised_after_reveal`. Episodes without a
blind label count by their current value (`discarded`, `unclear`,
`unlabelled`). `judged` counts the compared episodes the run decided too. Per stratum (`by_ended_by`: `budget`, `early_stop`,
`operator_stop`, `unknown`) and in `total`: `episodes`, `unlabelled`,
`discarded`, `unclear`, `operator_decided`, `matrix` (operator ×
automatic), `judged`, `agree`, `agreement`,
`agent_success_operator_failure` (the run said success where the operator
said failure) and `agent_failure_operator_success` (the reverse), both over
decided pairs only, `undecided` and `none` apart (never counted as
agreement), and `revised_after_reveal`. These are not `levi live`'s
`false_success`/`missed_success`: those count an undecided verdict in their
denominators (`missed_success` counts it as a miss), these leave it out, so
the two are not compared number for number. Every share has its Wilson
95 % interval; below 10 decided pairs (`min_n`) a stratum gets the
interval and no point estimate (`rate` null, `small_sample` true). `min_n`
is a display threshold, not a test of significance: at 10 pairs the
interval is still about 0.45 wide. `agreement` is in `comparable`: it means
the same in both reset modes.

**Reading the strata.** In AERI an early stop is the detector's, and an
unattended run stops the same way. `budget` is the judge's agreement on
whole episodes the detector did not stop (selected by the detector, so
leaning to failures; control episodes are the only budget episodes not
selected that way). `early_stop` is the detector and the judge together,
as an unattended AERI run uses them. `operator_stop` episodes were ended by
a person: they do not carry over to unattended runs. (In `levi live` the
early end is the operator's key, which is why there only `budget` carries
over.)

**Limits.** The length of an episode (its video) still shows the operator
whether it stopped early, so the `early_stop` stratum is not blind to the
detector's online decision; the card only stops adding to that. With
the 20-30 episodes of an exploratory check every stratum is small: read
the interval. The operator label is one person's judgement, not
adjudicated truth (`adjudicated_ground_truth` overrides it for the rates).
The HTTP route (`POST /runs/{id}/labels`) and the page are later tasks.

## Policy evaluation only mode (human resets)

`reset.strategy: human_assisted` evaluates the forward policy alone: no
reset policy runs, a person puts the scene back. Everything else is the
same run as with a reset policy (the same state machine, early stops, final
judgement, sealing and home); `RESET_ACTIVE`, `RESET_VERIFY` and
`RESET_FINALIZE` are never reached. This section supersedes the "later
task" remarks about `operator_attested` above.

**Behaviour.** A scene that is not `ready` (at `VERIFY_INITIAL` or after a
forward episode) moves the run to `WAIT_HUMAN` (`scene_reset_required` or
`scene_unknown`). While it waits nothing holds a motion token.

**Two confirmations.** First the operator's own: `resume(command_id,
expected_seq, environment_handled=True, health_rechecked=True)`, refused
when either confirmation is missing (`confirmations_missing`), idempotent
per command id (`repeated`), refused with a stale sequence
(`stale_sequence`). Then the system's: `PREFLIGHT` checks the robot again
and `VERIFY_INITIAL` assesses the scene again. Only a `ready` verdict of
the arbitration starts the forward episode; `unknown` and unavailable go
back to `WAIT_HUMAN`. There is no way around the second check.

**Who checks the scene** (`reset.scene_check`):

| `scene_check` | Who | Notes |
| --- | --- | --- |
| `provider` (default) | the machine scene provider | a human-assisted launch is refused without a provider whose `reachable()` answers `True` (no such check counts as unreachable; `E_SCENE_PROVIDER_MISSING`, `cli.scene_provider_problems`), so the run can never loop between `WAIT_HUMAN` and `VERIFY_INITIAL` with nobody able to answer |
| `operator_attested` | a person (`adapters/human.py`, `HumanSceneProvider`, `provider: human`) | `human_assisted` only, with an Initial State Contract |

**On a real run (`fr3_run --execute`) the terminal releases every round,
whatever the scene check** (L2-UI2-PROVIDER-RELEASE, decision 2026-10-15;
`console.ConfirmedScene`). With `provider`, before each round: after a
forward episode the reset prompt waits for `Enter` (the frames are taken
after it); the provider is asked and waited for (`scene_timeout_s`); its
answer is printed as `Model's view: ready / reset needed / uncertain / no
answer (for reference only ...)`; then the same question as with
`operator_attested` is asked at the terminal and only its `y` / `n` / `u`
keys answer it (the page shows it, its answers never count). The
assessment the run uses is the person's (`provider: human`): `y` on every
required predicate starts the round, `n` or `u` take the usual routes (a
reset by the reset policy, or `WAIT_HUMAN`). The provider's answer never
releases motion; when it differs from the person's a
`scene_model_disagreed` note records both (`model=... operator=...`) and the
person's decision stands. The question waits up to
`human_scene_timeout_s`, in slices, so a stop ends it at once. A real run
without the terminal is refused before any connection (see "The old typed
path" below). Offline and fake runs are unchanged: the provider's answer is
the decision.

With `operator_attested` the check captures the current camera frames
first (after the resume and its preflight), keeps them in the run's
evidence store, then asks one question: the request id (asked once), a
random `nonce` (`secrets`), the contract `id@version` and status, every
predicate in words, and the frames with their files
(`evidence/frames/<sha256>.<ext>`, relative to the run directory) and
`frames_sha256`, so the person answers on the frames the system captured.
An answer is `{request_id, nonce, frames_sha256, predicates}`
(`human.answer_for`): the nonce and frame digest echoed, each required
predicate `true`, `false` or `null` ("cannot tell") and nothing else. An
answer that was there before its question (request ids are predictable),
or carries another nonce or frame digest, is never taken. The nonce and the
digest prove that an answer was made after, and for, this question; they cannot
prove that a person looked at the frames (a program that can write to the
transport can echo them), so the transport's folder is as private as the run
directory. The decision
follows from the answers (a false required predicate: `reset_required`; a
`null`: `unknown`; all true: `ready`, still checked by the arbitration,
evidence rule and views included). An answer may not carry a decision or a
"ready": it is refused. A repeated answer, an answer to a request that was
never asked, already answered or withdrawn is dropped
(`scene_answer_unsolicited`, `E_UNSOLICITED`); a malformed one is refused
(`scene_answer_refused`) and the question stays open. A check nobody
answers within `reset.human_scene_timeout_s` (default 600) is withdrawn
and counts as unavailable: the run waits for a person again. An operator's
stop ends a pending check at once. A failing camera or transport is
unavailable, never a pass. A frame that could not be kept (over the frame
limit, budget spent, no evidence store) is no evidence: the record lists
it under `frame_unsaved`, and the assessment is `unknown`, never `ready`.
The transports in this version are
`QueueTransport`, `ScriptedTransport` (dry runs) and the file protocol
`FileTransport` (`questions/<request_id>.json`, `answers/*.json`, each
written whole); the page that shows the question is a later task.

**Data ownership.** A human reset writes no reset rollout, no reset task
folder and no reset session file (the run's `SessionFiles` has the
forward role only, so the live service never lists a reset session that
stays `standby`). The facts are in the journal: the `WAIT_HUMAN` commit,
the operator's resume (`authority.principal_kind: operator`, an opaque
`principal_id`, the `command_id`). From them the next forward episode
gets, in the run manifest, `preceded_by` and `after_human_resets`
(`[{wait_seq, resume_seq, wait_ms, principal_id, reason}]`), and in its
rollout metadata `eval.aeri.preceded_by` (`none`, `reset_policy` or
`human_reset`: the most recent of the two), so a training pool can tell
the episodes apart. Only a wait for a reset (`WAIT_HUMAN` with a
`scene_*` reason) ended by a resume is a human reset; a resume after a
stop, a fault or a failed preflight stays in the journal and is not
counted.

**Evidence.** Every scene assessment, accepted or not (a timeout, a stale
or refused message included), is kept as
`<run_dir>/evidence/<assessment_id>.json` (the request id when the
provider gave none): C's decision and reason, the provider's decision,
failed and unknown predicates, predicate results, references and the
frames of a person's check (`evidence/frames/<sha256>.<ext>`,
content-addressed). Files are written whole (temporary file, fsync,
rename, fsync of the folder); a temporary file left by a killed writer is
removed when the next store opens. A frame over 4 MiB is not kept, frames
stop at 90 % of a 256 MiB budget per run, records at the budget; the
record says what was skipped. `recorder.pending_card(run_dir)` reads, and
never writes, what the person needs while the run waits: the reason, the
sequence a resume must name, how long the run has waited and which wait
this is, the last episode's result with its rollout path and last frames,
the Initial State Contract (`id@version`, status: a draft is flagged "not
confirmed by the user, HA-23"), its predicates in words, and the
assessment that led to the wait. Its `operator_label` block asks for the
operator's label of the forward episode that ended last and shows the
automatic verdict only after a success/failure label exists; the card is
blind by default (see "Operator labels and
the dual-label comparison").

**The job file.** Both modes share `levi.aeri.job.v1`
(`levi/domain/aeri.py`, `JobSpec`, snapshot
`docs/architecture/aeri/v1/job.schema.json`). With `human_assisted`,
`policies.reset`, `task.reset_instruction`, `recording.reset_folder`,
`reset.enabled`, `reset.max_attempts` and `reset.on_unknown` may be left
out; written anyway they are listed as `ignored` next to the plan
(`validate`) and left out of the plan, so its `plan_sha256` does not
change with them. `single_reset_policy` needs `policies.reset.max_steps`
(unless `reset.enabled: false`). The plan also holds the resolved
`rollout_root` (realpath, relative to the job file), the sha256 of the
contract file's bytes, `reset_mode` and `scene_check`. Strategy aliases
(`single_policy`, `scripted_safe`, `atomic_skills`) are read in the job
file only; the plan, the journal and the contracts carry the code names.
Switching a job to a reset policy later means changing `strategy` and
adding `policies.reset`; the forward folder, contract, run layout and
metrics stay as they are.

```yaml
reset:
  strategy: human_assisted
  scene_check: operator_attested   # or provider (default)
  human_scene_timeout_s: 600
```

**Contract version.** `levi.aeri.run_event.v1` is at minor 1:
`RunHeader` has the optional `reset_mode` and `scene_check` (code names
only; a minor-0 line carrying them is refused). The other contracts stay
at minor 0 (`aeri.MINORS`). A log written at minor 0 reads as before;
`aeri.header_modes(header, plan)` takes the modes from the header or,
when it has none, from the job's plan; a caller can get that plan from
the run folder with `journal.read_plan`. New runs write both fields (see
the run journal's "Run header and plan"). The metrics and `cli report`
do not read `plan.json` yet: for a minor-0 log they still infer the modes
(a follow-up task).

**Known limits.** No page answers the scene question yet (the protocol
and its fakes only). The predicates' readable text is the name with
spaces until the contract format has a text field (HA-23). A person's
check is as good as the frames the cameras give; the arbitration's view
and evidence rules apply to it unchanged. Metrics do not yet tell planned
from unplanned interventions (the mode-matrix work).

## Subtask loop (`reset_strategy: subtask_loop`)

A run without a reset policy: only the evaluation policy and the local VLM.
The operator sets the task name (`task.instruction`) and the number of rounds
(`experiment.episodes`); the VLM plans pick-and-place subtasks, the policy runs
each one as an ordinary episode, and a reverse loop restores the round-start
layout. Code: `levi/automatic/subtask_loop.py` (note codes, template,
validators, fakes), the orchestrator's `_decide_subtask` and the methods after
it, `levi/automatic/subtask_vlm.py` (the real VLM client and its sleep/wake).
**Wired but not verified on the real robot, a real policy server or a real
vLLM**: every test runs on fakes.

**One run.**

1. At the start, the VLM lists the objects on both cameras (`inventory`, the
   Lynx prompt and schema: ids such as `pink_plate_1`, where each one is,
   whether it can be picked). Terminal D shows the list; `y` confirms it,
   `n` rejects it (`WAIT_HUMAN`, `subtask_inventory_rejected`). The confirmed
   list plus `table` is frozen as the run's whitelist (note
   `subtask_inventory_confirmed` with its sha256 and a sidecar file).
2. Each round: the read-only start-pose check, then the operator presses
   Enter in terminal D to release the round. Nothing else releases it: not the
   page, the command inbox, the VLM or a timeout. The round-start frames are
   kept as evidence (refs and sha256): they are the reference layout.
3. Forward plan: the VLM gets the task name, the whitelist and the current
   frames and answers `{"steps": [{"pick", "place", "instruction",
   "done_when": [{"fact", "subject", "target"}]}]}`. `pick` must be a
   graspable whitelist id, `place` another whitelist id or `table`, every fact
   (`on`, `in`, `in_gripper`, `gripper_empty`) names whitelist ids only. The
   policy prompt is **rendered by code** from `pick` and `place` with one of
   three fixed templates (`INSTRUCTION_TEMPLATES`, one constant table): `on`
   -> `put the {pick} on the {place}`, `in` (a container) -> `put the {pick}
   into the {place}`, the table -> `put the {pick} on the table`. The
   relation is the plan's own `on`/`in` fact about exactly `pick` and `place`;
   a subtask that states none is refused (`no_relation`). Ids become words
   (`pink_plate_2` -> `pink plate`). Two same-colour items read the same: a
   plan in which one instruction would stand for two different moves is
   refused (`ambiguous_instruction`; decision 2026-10-17, the whitelist names
   are not changed). The VLM's own `instruction` field is kept for the
   analysis and never sent. An id outside the whitelist, a malformed plan, an
   empty **forward** plan, an over-long one (`max_subtasks_per_loop`), a
   timeout or an exception: hold, no motion, `WAIT_HUMAN`
   (`subtask_plan_refused`). Every request record keeps this client's request
   id, the input frame refs, the timeout, whether the HTTP answer had the
   expected shape and why not. The bridge checks the prompt again
   before the policy accepts it (`prompt_allowed`: only template texts of the
   frozen whitelist).
4. Forward loop: each subtask is one forward episode of at most
   `subtask_max_steps` steps (default 200) with its own prompt, ended by the
   step budget or the operator, through the usual hold -> quiesce -> seal. No
   home between subtasks. Then the VLM answers the subtask's facts on still
   frames (`check`); the decision is derived in code: all facts true -> the
   next subtask; any false -> the same subtask again (at most
   `subtask_max_retries`, default 5, then `WAIT_HUMAN`
   `subtask_retry_limit`); null, malformed, timeout -> `WAIT_HUMAN`
   (`subtask_check_unavailable`). The VLM's answer only drives the flow: it is
   a model judgement in `subtask_check` notes, never an operator label, a
   truth or a success in the metrics (every subtask episode's result says
   `goal_verification: unavailable`).
5. The forward loop ends at home (the existing safe home). Then the start-pose
   check, the reverse plan (the current side frame and the round-start side
   frame, the same validation; its task name is made by code, `undo: <task>`)
   and the reverse subtasks as `reset` episodes (the same policy, the same
   per-subtask loop), and home again. An empty **reverse** plan means the
   scene is already as the round started: no reverse subtask, the arm stays
   home, and the next round still needs its start-pose check and its release.
   The forward end commits `subtask_forward_done`, the reverse end
   `subtask_reverse_done`.

**Reverse loop on the reset policy (`subtask.reverse_policy_role`, off by default).**
By default both loops run the evaluation policy (one service). With
`subtask.reverse_policy_role: reset` the reverse loop's episodes acquire the
`reset` policy role instead: the job gives `policies.reset.deployment`
(`checkpoint_dir` required; its `max_steps` is ignored, the subtask's own
governs) and `subtask.reset_prompts`, a list of entries
`<pick words>|<place words>|<task>`. The words are the whitelist ids without
their number (`pink_plate_2` is `pink plate`, the table is `table`), so
`purple eggplant|white plate|pick the eggplant into the blue plate` makes the
reverse subtask "eggplant into the white plate" send the policy
`Reset: pick the eggplant into the blue plate`. The reset model reads only its
training sentences (other wordings moved the arm 1 to 4 mm in ten steps,
2026-11-14), so nothing is composed from the template: a reverse plan with a
subtask the table does not cover is refused whole (`subtask_plan_refused`,
note reason `no_reset_prompt`, a person decides) before anything moves. The
forward role never receives a reset sentence. Both the role and the entries
are in the plan digest; a job without them keeps its digest byte for byte.
The reset service's own handshake check and warm-up prompt is the first of the
frozen sentences in sorted order (`fr3_run.policy_texts`), not the reverse
loop's `undo: <task>` name, which is no training sentence of the reset model.

With a `policy_swap` binding (both roles, two services, one running at a
time) the service is made ready where a switch is allowed: at home, with no
motion token, before the first episode of each loop (`ensure_role`, the
policy's call before `acquire`; the switch itself is `fr3_policy_swap`'s and
unchanged: it refuses unless the arm is at home and still, and a failure
latches and locks the run). The reverse loop's later episodes start where the
last one ended, away from home, and find the service already running. The
next round's forward loop switches back the same way. `subtask_policy_role`
notes record each ensure (`round`, `loop`, `role`, `switched`); the reverse
episodes' `subtask_started` note and rollout metadata carry `policy_role`
and `policy_prompt`. The service itself is `integrations/policy_loader`
([Policy loader service](POLICY_LOADER.md)). Without a `policy_swap` block the
binding must run both servers. The prepare form of workstation step 5 takes an
optional `reset_policy` and `early_check` (both off by default) that render
these job keys and the reset service block from the site's step-5 template; each
is refused as `form_invalid` (`unsupported`) unless the pinned AERI code
version's profile declares the capability (`capabilities.reset_policy`,
`early_check`), which none does for `reset_policy` yet
([the prepare card](MARVEL0_AERI_PREP.md)).

**Grasp takeover before the reset policy (`subtask.grasp_assist`, off by default).**
The reset policy starts from an object already in the gripper. With
`subtask.grasp_assist` (and `subtask.reverse_policy_role: reset`) a person puts
it there first: a bounded, human-confirmed takeover, the state `GRASP_ASSIST`.
Position: the forward loop ends, the arm homes, the reset service is made ready
(`ensure_role`), then `GRASP_ASSIST`, then the first reverse subtask's reset
episode starts **where the arm stands**: no home after the hand-back
(`subtask_continue` between subtasks already allows that), and
`fr3_bridge.HOME_GRIPPER_MIN` and the home semantics are untouched. It runs once
per reverse loop (not on a retry) and is unreachable with the defaults (a
journal without the job key never enters it). The goal is full auto, so the two
human jobs are slots of the job, enabled one at a time:

| Key | Default | Meaning |
| --- | --- | --- |
| `enabled` | false | the takeover is on |
| `grasp_source` | `operator` | where the grasp comes from: `operator` (a person's keys) or `auto` (the keys come from the wrist camera, see "Automatic grasp" below); `auto` is accepted only with `handoff: holding_fact` and a `grasp_height` |
| `handoff` | `operator` | who hands the arm to the reset policy: `operator` (the `g` key) or `holding_fact` (level H1: a `holding_verified` fact whose source is `verified_measurement`, `holding.require_real`, no person). Enabled since RELAXED[2026-11-19] (user: unlock `auto` and `holding_fact`; was: refused with `handoff_not_enabled` until the real-robot calibration V2); the switch `aeri.UNENABLED_HANDOFFS` stays and is empty |
| `step_m` | 0.01 | one move per axis per key, at most 0.05 (`GRASP_ASSIST_MAX_STEP_M`, not configurable beyond it; RELAXED[2026-11-19], was 0.02) |
| `max_steps` | 40 | executed keys (a refused key costs nothing; 1 to 400, RELAXED[2026-11-19], was 200) |
| `max_travel_m` | 0.35 | the target's distance from the entry point |
| `follow_error_m` | 0.008 | the tool is this close to its target after a move (uncalibrated, 8 mm; RELAXED[2026-11-17], was 5 mm; at most 0.03, RELAXED[2026-11-19], was 0.01) |
| `max_follow_misses` | 3 | moves in a row that did not arrive before the takeover ends with the arm held for a person (1 to 10, RELAXED[2026-11-19], was 1 to 5; uncalibrated; RELAXED[2026-11-17], was 2 and a lock) |
| `yaw_enabled` | false | the yaw keys `r` / `R` are on; without it a yaw key is refused (`yaw_not_enabled`) before anything is sent and the job behaves as it did before they existed (in the plan only when true) |
| `yaw_step_rad` | 0.15 | one yaw key (`r` / `R`) turns the tool this far about the vertical axis (above 0, at most `MAX_YAW_STEP_RAD` 0.35: the bridge refuses a command that turns more) |
| `max_yaw_rad` | 1.57 | the most the takeover turns the tool from the entry yaw in all (above 0, at most 1.6, a hard cap) |
| `grasp_height` | none | `grasp_source: auto` only, required: entries `<object words>\|<z>`, the tool height in metres (above 0, below 1) at which the gripper closes on that object, one entry per object; a missing entry for the subtask's object aborts the takeover before anything moves |
| `locator_coords` | `norm1000` | `grasp_source: auto` only: the scale the locator is asked in and its answer is read in, `norm1000` (a 0..1000 grid over the image) or `pixel`. The 2026-11-18 offline replay of real wrist frames: Qwen3-VL-4B answered on the grid in 11 of 11 frames even when asked for pixels |
| `grasp_pixel` | image centre | `grasp_source: auto` only: `[x, y]`, the pixel in the wrist image of the midpoint between the fingertips with the tool at the grasp height, measured offline (0 to 10000) |
| `auto_max_retries` | 2 | `grasp_source: auto` only: how many times a grasp that did not hold is retried (open, back up, look again) before the takeover is abandoned (0 to 10, RELAXED[2026-11-19], was 0 to 5); the one try over the release pose does not count |
| `holding_band` | required | entries `<object words>\|<lo>\|<hi>`, the measured opening band of a held object (by the words of its whitelist id, as `reset_prompts`); a list of strings because the contract allows no free-form mapping. A band the first reverse subtask's object lacks refuses the plan (`no_holding_band`) before anything moves |

**Keys** (terminal D; the page's buttons type the same bytes there): `x X y Y z Z`
move `step_m` along that axis (upper case: negative); `r R` (only in a job with
`yaw_enabled: true`) turn the tool about the vertical axis `yaw_step_rad` (the gripper's yaw,
`R` the negative direction; the terminal takes them, the page offers no yaw buttons until a new
AERI profile is pinned); `c` close; `u` lift 2 cm;
`o` open (retry); `g` hand back; `a` abort; `q` ends the run. The console shows
the target, the checks, the measured opening and the fact before and after each
key. This is not an emergency stop: keep a hand on the e-stop.

**On the page** (step 5, [autonomy](MARVEL0_AUTONOMY.md), [preparation](MARVEL0_AERI_PREP.md)):
the prepare form's `grasp_assist` switch (needs `reset_policy` and the profile
`main-ab38c7b1`, whose capability `grasp_assist` is true) renders this job key from
the `grasp_assist` block of the site's step-5 template, with `grasp_source` and
`handoff` always `operator`; while D waits for a key the autonomy card shows one
button per key above, each one click and one byte, hand back only on a holding fact.
The site must pin that profile (`[aeri] profile`, `pin_sha`, `worktree` in
`site.toml`): that is the operator's decision, not made by code.

**Limits** (a violation refuses the key before anything is sent, latches nothing,
and the takeover goes on): one move at most 0.05 m per axis (RELAXED[2026-11-19], was 0.02), sent as 4 small
steps; the orientation is the one measured at entry, except its yaw (rz), which
only a yaw key changes (rx and ry stay at their entry values; the server's
`pose[3:7]` is `(qx, qy, qz, qw)`, checked against the client's Euler angles:
a misread order is a fault); a yaw key turns `yaw_step_rad` (sent as the same 4
paced sub-steps) and is refused before anything is sent when the total turn from the
entry yaw would pass `max_yaw_rad` or rz would leave the binding's `rz_range` (compared
modulo 2 pi, as the binding's home check does), and it counts toward `max_steps`; a yaw that
did not arrive, or was stopped part-way, is held at the entry's rx and ry and the MEASURED rz
(never at the target it did not reach: the controller keeps the last setpoint, so the tool
would keep twisting against what blocked it), which becomes the session's target, while the
budget (the furthest rz ever sent) is kept apart and never lowered by a hold; the target at or above the binding's `min_z`,
inside its `max_xy`, within `max_travel_m` of the entry point; at most
`max_steps` executed keys. The 4 sub-steps of a move are sent 0.1 s apart (not
back to back: four at once are one 2 cm jump). After a move the tool must be
within `follow_error_m` (and not turned more than 0.05 rad from the CURRENT target
orientation, the entry's until a yaw key turns it; a yaw move waits for the orientation
as well): a move that did not
arrive is reported and one setpoint at the measured pose is sent in the same
window (never below the floor), so an obstacle is not leaned on at the old target;
nothing latches, and `max_follow_misses` such moves in a row end the takeover
(`follow_error_repeated`): the arm stays held where it is (the setpoint at the measured pose was sent), the run waits for a person like an abort (`WAIT_HUMAN`, `grasp_assist_aborted`, a `grasp_assist_held` note) and is not locked (RELAXED[2026-11-17], was `FAULT_LOCKED`). A move or a gripper waits at most 5 s to settle (was 3 s). **A stop stops the next key.** An operator's stop
registered by any route (the terminal, the page, the API, a signal) ends the key
wait, is checked again right before a key is carried out and before every command
of a key; what was not sent is not sent, and the takeover is abandoned as an abort
(hold, no home). A key stopped part-way, and a move that missed, end with one
setpoint at the measured pose whatever a stop says (it is the safe action; not under
the robot's own signal stop flag, where the bridge sends nothing by design), so the
tool never keeps pressing on a setpoint it did not reach. Keys typed ahead
(auto-repeat, a queue typed while a move ran) are discarded before each prompt and
never run; an `a` or `q` among them is acted on first. For that the terminal stays in
cbreak for the whole takeover, entered without a flush (restored when the takeover
ends and when the console closes): in canonical mode typed-ahead keys are not
readable before an Enter, and every re-entry of cbreak would flush them. A comms or measurement anomaly
(an unreadable or inconsistent observation, a robot that latched, a command the
server did not acknowledge) locks the run (`FAULT_LOCKED`, note
`grasp_assist_fault`, the gate stays closed).

**Automatic grasp (`grasp_source: auto`).** The system generates takeover keys from a recorded release
position or the wrist camera (`levi/automatic/auto_grasp.py`, `AutoGraspGate`, chosen by `fr3_run.auto_grasp_gate`
around terminal D); the session below it is unchanged, so every limit above, the holding
facts, the hand-back, the abort (`WAIT_HUMAN`, the arm held) and the stop are the same, and
nothing it decides can pass a limit a person's key could not. The terminal's banner says the
keys are generated automatically and that only `a` (abandon) and `q` (end the run) act.

*Enabling.* `auto` has its own switch, `aeri.UNENABLED_GRASP_SOURCES`, apart from
`aeri.UNENABLED_HANDOFFS` (`holding_fact`, which `auto` needs). Both are empty since
RELAXED[2026-11-19] (user: "auto 和 holding_fact 要你自动推进和解锁"; was `("auto",)` and
`("holding_fact",)`, refused with `grasp_source_not_enabled` / `handoff_not_enabled`); listing a
value again refuses it with its own code. **The VLM is woken for the takeover:** while the reset
policy runs the subtask VLM sleeps (R7), and the locator needs it awake, so with `grasp_source:
auto` the orchestrator wakes it (`_vlm_wake`, the same GPU-memory check as before every VLM
question; refused: the run waits, nothing moved) right before `GRASP_ASSIST`, and puts it back to
sleep after the hand-back is decided and before the reset episode starts (a VLM that will not
sleep: the takeover is abandoned with the arm holding where it is, `vlm_unavailable`).

*What it does.* The object is the subtask's (`view["object"]`, the words of its whitelist id, never
a hard-coded name). Per call, one key: **find** the object with the locator (`QwenLocator`: an
OpenAI-compatible chat call to the subtask VLM's own loopback endpoint and model, the frame as a
JPEG, strict JSON back `{found, center, endpoints}` on a 0..1000 grid, or in pixels when the job's
`locator_coords` says `pixel` (the question names the same scale); the site's `extra_body` is spread first and cannot replace the
model, the messages, the schema or the sampling; a timeout, an HTTP or a parse failure is "not
found" with its reason, never a guess; a locator that cannot answer aborts at once, an object that
is simply not in the image is looked for from higher: `z+`, up to four times, then abort); **calibrate** the
image axes with one `x+` and one `y+` (the target's pixel shift per metre of measured tool motion
is a 2x2 matrix; a shift under 4 px or parallel columns is a degenerate mapping: abort);
**translate** one key at a time until the target is within 25 px of the aim point (or half a step);
**yaw** (only when the job set `yaw_enabled`) until the long axis (the line through the two
endpoints) is vertical in the image within 15 degrees (the fingers close along the image
horizontal; skipped when the locator gives no endpoints or the object is not elongated; repeated
endpoints, an axis shorter than `MIN_AXIS_PX`, or a centre reused as an endpoint are invalid
answers and abort; only explicit null endpoints skip alignment; the key's
sign comes from the calibration and the first turn must not make the error grow, else abort), then
**calibrate again** (the camera turned with the gripper, so the matrix did) and re-centre;
**descend** `z-` while the next whole step stays within 5 mm of the object's `grasp_height` (never
more than 5 mm below it; the tool may stop up to a step above it, so register heights with the step
in mind); **close**, **lift** when the closed gripper reads `holding_candidate`, **hand back** on a
`holding_verified` lift fact (`handback_record.by` is `auto`). A failed close or a lift with a confirmed empty or open
gripper can be retried up to `auto_max_retries` times. If the lift was issued and holding
remains uncertain, the automatic sequence stops with the gripper as it is. A hand-back the
takeover refuses is an abort, not a retry: the object is lifted and opening would drop it.

*Where to re-grasp.* After the final forward subtask succeeds, its last observed opening
of the gripper can provide a starting position for the reverse grasp. Only a
committed close-to-open transition from the accepted attempt can supply a pose.
A new close invalidates that position. An early task check can split one attempt
into several episodes. An opening seen in an earlier episode of that same
attempt can remain valid, but a new episode starting open supplies no opening
event on its own. Recorded steps carry the command observed before the action.
After the final action, while the arm is held and before Home, the orchestrator
checks both the open command and a fresh measured aperture. For an FR3, the
automatic grasp uses the device reply from that observation's own thread.
A reported robot-state age counts towards the measurement time budget. The evidence and
decision are saved under `subtask_release_check`. If that confirmation is
unavailable, the wrist camera locates the object.
The reverse grasp checks measured XY and yaw before lowering towards that position
and again before closing. On an FR3 the same limits follow each descent or close
command into the bridge. It checks current tool feedback before sending a pose
or gripper request, including after each intervening acknowledgement. When a descent
has to stop partway through, a recovery hold also checks height and full orientation.
If a check fails after a write may already have reached the device, the bridge
records the outcome as unknown and locks motion.
A recorded opening is a gripper command. Only a fresh,
stable opening and sufficient measured rise can establish holding. If height alone
is still short, the lift can wait up to two seconds for fresh readings. Missing or
contradictory evidence ends the wait. At hand-back the arm must still meet the
original lift height, and the opening must stay within `max_drift` of the
pre-lift measurement. Before the reset policy acquires the episode, the orchestrator
checks that the hand-back observation is still fresh. After first inference, it
checks retention at the bridge, after any pending gripper acknowledgement and
before the first pose or gripper command. A slow policy can proceed if the
object is still held. After that first command is admitted, the policy can
lower the arm and release the object. The journal records the pending first step
and its delivery confirmation by episode and policy epoch. If the run ends
before confirmation, the gate closes and a new run is required, including
after a process restart.

*The aim point.* The target is brought to `grasp_pixel`, the midpoint between the fingertips in the
wrist image with the tool at the registered grasp height, **to be measured offline on real wrist
frames** (default the image centre, right only for a camera whose axis passes between the
fingertips). A camera off the tool axis sees that point move with the height, so the gate scales
its offset from the image centre by `z_grasp / z` of each look (the tool z standing for the camera's
height above the table plane: an approximation to check on those frames).

*Frames.* Auto needs frame timestamps (`image_meta`, the camera frame bus): without them the first
look aborts with `no_frame_bus` (a frozen camera cannot be told from a still scene, so there is no
blind wait). A frame is used only if it is at most 800 ms old, was captured after the last move
ended, and (after a move) has a higher `seq` than the previous one; otherwise it waits up to 1 s,
then aborts (`stale_frame`). Its age is checked again after locator inference, using the original
capture time; an answer older than 800 ms then aborts (`stale_frame_after_locate`) before any
key is sent. The final key return checks age again after frame retention, terminal polling
and decision logging (`stale_frame_before_key`), so those blocking operations cannot release
an expired observation's key. Terminal interruption is polled again after the decision write,
before that final age check. The log keeps both the input age and `age_at_decision_ms`.

*Stops and failures.* Any refusal by the takeover, any key that did not arrive, a lost target and
any unexpected error in the gate end in the abort path. A stop (the page, the API, a signal, or
an `a` / `q` typed at the terminal) is looked for before each decision and again after the locator
call (the same check both times), and the decided key is dropped, so no key is sent after it.
During hand-back the same terminal interruption is polled without advancing the completed
plan: after VLM sleep, after policy quiesce, after the port's hold returns, and after the final measurement, before reopening
the gate. Registered stops and robot health are checked there too. A terminal `a` or `q` is
acted on when consumed, rather than left for a different console mode.
Every decision is one line of `auto_grasp.jsonl` in the run directory (`.aeri/runs/<run id>/`), with
the frame it used (camera `seq`, age, hash, the JPEG kept in `auto_grasp/`), the locator's answer,
the reason, and an `outcome` line per key.

**Admission.** The policy admission gate stays closed (`stop_admission`) for the
whole takeover. Each key gets its own `assist` token with an expiry and, through
`Robot.assist_under_closed_gate` (modelled on `home_under_closed_gate`), exactly
four routes pass the gate (`pose`, `clearerr`, `open_gripper`, `close_gripper`),
only for that token and only from the thread that opened the window;
`move_gripper`, `close_gripper_slow` and policy steps stay refused. A gripper
command goes through the client's own step, so the policy's `state[6]` reports
it. The gate reopens only for a hand-back, and only as the closed interval the
takeover left: the port notes the closed interval (generation and closing time) at
`begin` and after each key window, and the bridge refuses to reopen any other (a gate
someone else closed afresh stays closed). A gripper command waits for the client's own
confirmation (a fresh observation whose `state[6]` is the command); one the client
dropped (its own rate limit) is sent again after 0.8 s, three times at most, and
otherwise the key is refused (`gripper_command_not_taken`) and the takeover does not
record a command that was never taken; moves are refused while the client's `state[6]`
is not the session's (`gripper_state_mismatch`). The server pose that fixes the
orientation is used only with its own `getstate` (same generation as the gripper
proof and the same position); otherwise it is left out, never paired with another
reader's.

**Holding facts** (`holding.py`, one `ObservationReader` per grasp). After `c` a
settled series of measured openings gives the close fact; `u` first re-measures
the closed gripper (the candidate is seconds old; it refuses to lift unless that is
a `holding_candidate`), lifts 2 cm and gives the lift fact from two readings
(`lift_min_m` is `max(1 cm, 2 cm - 2 * follow_error_m)`: the fact is about the
object staying in the gripper, not the exact height); `o` gives an `open` fact.
**`g`** re-measures at the key and is refused unless that is a
`holding_candidate` and the latest fact is neither `empty` nor `open` nor
unproven (fail closed; a person can still abort).

**Hand-back (`g`).** The old policy's chunk is cleared (`quiesce`), the gate
reopens, `policy_epoch` goes up by one, and the first reset episode starts from a
fresh observation. The policy's `state[6]` is the **commanded** gripper (0.0
after a close, as `fr3_env._pose_state` reports it), never the measured opening:
the hand-back reads a fresh observation and refuses unless its `state[6]` equals
the command the takeover issued. For automatic grasp, after VLM sleep, policy quiesce and
the port's potentially blocking hold, a new settled closed-gripper measurement must still give `holding_candidate`, and a fresh
observation must still report the issued command. Empty, unproven or inconsistent readings
leave the gate closed and hold for a person; observation or health faults lock the run. The
lift's `holding_verified` authorization is checked once by the proposal, not consumed again;
the final close measurement retains its actual stage, sequence and timestamp in the hand-back
record and is never relabelled as a freshly verified lift. The port must run its final-check
callback and explicitly return `True`; an omitted callback or an unconfirmed return closes
the gate and locks the run. The hand-back evidence write can itself block after reopening:
before releasing the terminal takeover mode, another health and interruption check withdraws
admission on a late stop; faults take priority over simultaneous abort/quit. No reset policy
is acquired after that withdrawal. No `env.reset()`, no home.

**Abort (`a`, `q`, or a stop).** Hold where the arm stands, no home, `WAIT_HUMAN`
(`grasp_assist_aborted`); the gate stays closed. **The run cannot be resumed**: nothing in
the subtask flow reopens that gate, so `resume` is refused
(`grasp_assist_new_run_required`, also after a fault or a failed start in the takeover)
and the terminal says so: handle the cell, end the run (`q`), start a new one. After a
hand-back whose first reset episode cannot start (a stop, the reset policy unavailable)
the run waits for a person from `GRASP_ASSIST` (`operator_stop` with the operator's
command, `policy_error`), the gate is closed again and the arm held first; every
wait that comes out of the takeover shows the same text ("this run cannot go on").

**Journal.** Transitions `SCENE_ASSESS -> GRASP_ASSIST` (`grasp_assist_started`),
`GRASP_ASSIST -> RESET_ACTIVE` (`subtask_dispatched`), `GRASP_ASSIST ->
WAIT_HUMAN` (`grasp_assist_aborted`) and `GRASP_ASSIST -> FAULT_LOCKED`; notes
`grasp_assist_step` (each key: executed or refused), `holding_fact` (the fact's
`record()`, whole in the sidecar) and `grasp_assist_handoff` (epoch before and
next, `state[6]`, the measured opening, the fact). **Metrics:** entering
`GRASP_ASSIST` is a *planned* human intervention: it ends the run without any human
(`longest_run_without_any_human`) and counts under `planned`; a journal that never
entered it has the metrics it always had. The measured numbers (band, `follow_error_m`,
the settle window, the lift) are defaults until the real-robot check V2.

**Early done check (`subtask.early_check`, off by default).** Without it
every forward and reverse subtask runs its whole step budget (200 steps, about
26 s on 2026-10-18) before the VLM is asked whether it is done. With it, a
running subtask stops for that same check when the subtask has probably
finished:

- **Trigger.** `on_events: true`: an event of `event_types` (default
  `gripper_open`, a release) from the binding's `signal_events` stream (the
  same frame-bearing stream the termination arbiter reads; a subtask_loop
  binding may declare it only for this, and `on_events: true` requires it)
  makes a check due `settle_steps` (default 8) steps later, so the object has
  dropped and the arm moved off. A retracted event makes nothing due.
  `every_steps: N` (N >= 40): a check is also due N steps after the attempt
  started or after its last check, the fallback without events. Both may be
  on; at least one must be. Never before `min_steps` (20) steps of the
  attempt, never within `cooldown_steps` (20) of the last check or of the
  budget's end (the ordinary check comes then anyway), at most `max_checks`
  (3) per attempt. `object_dropped` is a registered event type
  (see [Events](EVENTS.md)) but is refused in `event_types` until a binding
  wires its detector; the default stays `[gripper_open]`.
- **Stop.** The check point is taken at the top of a control step, after the
  operator's stop, the latch/red-health check and the operator's s/f/d (none
  loses its priority to it), before the next observation. The episode ends
  with stop reason `subtask_early_check` through the ordinary hold ->
  quiesce -> seal; no new motion path, token or guard exists. The VLM is
  woken (the usual GPU check) and asked the subtask's `done_when` with the
  same prompt and schema as at the budget's end, on still frames. External
  mode answers it like any other request.
- **Answer.** True: the subtask is done, the next subtask (or the loop's end
  and home) follows at once. False, null or no answer (the VLM could not be
  woken, a malformed reply): the same subtask, same attempt, continues in a
  new episode with the rest of its step budget (no home, no retry counted,
  transition `subtask_continue`); its ordinary check at the budget's end still
  decides, with the usual retry and person rules. A stop during the check
  wins as before (home, then a person); a latch or red health is caught
  before the continued episode's first step.
- **Records.** `subtask_early_check` note (what triggered it: `trigger`
  `event` with `event_type`, `event_id`, `event_step`, or `interval` with
  `every_steps`; the attempt `step`, `n`), the `subtask_check` note with
  `early: true`, `trigger` and `step`, and a `subtask_continued` note when the
  subtask goes on (`after`, `segment`, `used_steps`, `remaining_steps`).
  A continued episode's `subtask_started` note and rollout metadata carry
  `segment` and `continues` (the episode before); the metrics count it as the
  same subtask. Each part is its own sealed rollout. Terminal D prints which
  trigger paused the subtask, never the VLM's answer.

Why the episode ends instead of pausing inside it: an in-episode pause would
ask the VLM while the policy episode is still open (the state machine says a
policy may infer), would need a longer or a second motion token, and would
leave a time gap inside one rollout. Ending and continuing reuses only
transitions that already exist. Cost: a continued attempt is several shorter
rollouts. Not verified on the real robot.

**s / f / d.** During a forward subtask episode: `s` or `f` labels the
**round** and ends the forward loop. The verdict is about the round, not about
one subtask: it is one record in `<run_dir>/labels/round_label.jsonl`
(`metrics.label_round`: `round_id` as in the `subtask_round_released` note,
`success`/`failure`/`discarded`, `by`, the time, and the member episodes: the
round's forward subtask episodes that ran, then a `members` line with its
reverse episodes). No subtask episode gets a success/failure label of its own
(`label_operator` refuses every subtask_loop episode, whatever route asks), so
nothing per-episode reaches `levi export`, the training pool or curation, and
`raw.demo_outcome` (the robot flag they read) never gives a subtask rollout an
outcome. A round none of whose episodes ran keeps no record. Rates are per
round in the report's `rounds` section (`success_rate` over success and
failure; `discarded` is out of the denominator; there is no automatic round
verdict, so no agreement or early stop). The operator may also press no key
during the run and label each round afterwards: `levi automatic label
--run-dir RUN --list-rounds` shows each round's id, its subtasks (with
whether each episode ran) and the VLM's checks; `levi automatic label
--run-dir RUN --round ROUND_ID --value success|failure|discarded --by
PRINCIPAL [--note TEXT]` writes the same record (`source: post_run`) after
the value is typed again at a terminal. `--by` is required and recorded; a
later label of the same round supersedes the earlier one and both stay on
file; an unknown round, or one none of whose forward episodes ran a step, is
refused, and so is any episode-level outcome label in a subtask_loop run. It
is an operator's action: an agent never runs it on a person's behalf; the arm goes home and the reverse loop still restores the scene.
`d` discards the round: home, reverse loop, and the round is replaced (within
`max_discarded_rounds`). During the reverse loop `s`/`f`/`d` do nothing (the
terminal says "the reverse loop is restoring; this key does nothing here");
stop always works. A stop wins in every phase: before the inventory, at the
release, during planning, while the VLM wakes or sleeps, while the policy runs,
during a check, before a retry, in the reverse loop; once a stop is registered
no planned subtask is dispatched.

**The VLM and the policy never work at the same time.** Before every policy
episode the VLM is put to sleep; before every VLM request it is woken. A wake
needs `vlm_wake_min_free_gpu_mib` free GPU memory (`nvidia-smi --query-gpu`,
aggregate only); left unset it comes from the VLM profile the way `levi live`
computes a wake (`gpumgr.need_mib(wake=True)`: the budget less the 2200 MiB a
sleeping vLLM keeps, plus the 850 MiB wake margin; about 21.1 GB for 0.70 on a
32607 MiB card), and 23000 only when no profile or reading is there. The wake
threshold is that need plus `vlm_wake_headroom_mib` (default and minimum
1024). Short or unreadable: no wake, `vlm_wake_refused` with `free_mib`,
`need_mib`, `headroom_mib`, `threshold_mib` and `decision`, `WAIT_HUMAN`
(`vlm_unavailable`). Before every `/sleep` and `/wake_up` the listener on the
VLM port must be our own recorded unit (pid and starttime, R15); otherwise
nothing is sent (`not_our_unit`) and the run waits. A failed or timed-out
wake: `vlm_wake_failed`, `WAIT_HUMAN`, the policy does not move. A level-1
sleep moves the weights (about 18.5-20 GiB) into pinned host memory, so
MemAvailable must be at least `vlm_min_free_mem_gib` (default 28); below it
`vlm_sleep_fallback` decides: `wait_human` (default: `vlm_sleep_refused`,
`WAIT_HUMAN`), `level2` (the weights are dropped and reloaded at the next
wake; slower, wake time not measured) or `stay_awake` (the VLM stays up and
gets no request while the policy runs; only when the GPU has
`vlm_stay_awake_min_free_gpu_mib`). `vlm_alternation: co_resident` is for a
VLM small enough to stay beside the policy: never put to sleep, still no
request while the policy runs, and allowed only when the run's first check
finds `vlm_co_resident_headroom_mib` (default 2048) free with everything
loaded. The mode is journaled once (`subtask_alternation`). Every
`vlm_sleep`/`vlm_wake` note records MemAvailable before and after, the
nvidia-smi used/total before and after a wake, and the time it took.

**Recording.** Forward subtask episodes are recorded in
`<forward_folder>__subtask`, reverse ones in `<forward_folder>__reverse`
(`subtask.forward_folder` / `subtask.reverse_folder` override them); each
rollout's `metadata.json` has `eval.aeri.subtask` (round, loop, index,
attempt, instruction, task, done_when) and its `task_description` is the
subtask's instruction, so the live service and later datasets can tell
subtask rollouts from whole-task rollouts.

**Terminal D's waits in this mode.** Each subtask wait prints its own line
with the concrete cause from its note (the plan refused and why, the check
unreadable, the retry limit reached, the VLM not woken with free and threshold
MiB, the wake failed, the sleep refused with MemAvailable), then one line
saying where the run stopped: in the forward loop of round N or after it
("the reverse reset did not run: restore the scene by hand before Enter (q if
unsure)"), in the reverse loop ("the scene is only partly restored"), or
before anything of the round moved. `vlm_unavailable` (wake, sleep, memory)
and `subtask_retry_limit` need Enter and then `y` (Enter alone never
resumes them); a refused plan, an unreadable check, a rejected list and an
unreleased round take one Enter. The recent-notes lines show the `subtask_*`
and `vlm_*` notes, except `subtask_check` (the VLM's answer stays off the
screen until the round is labelled).

**A resume never continues a round** (`subtask_round_abandoned`): the next
round starts with the start-pose check and a new release. A restart reads back
the frozen whitelist and the rounds the forward loops ended; the run is
`FAULT_LOCKED` as after any crash.

**Journal notes** (each detail is JSON; a long one keeps its short fields and
names a sidecar file under `<run_dir>/subtasks/` with its sha256):

| Note | Detail |
| --- | --- |
| `subtask_alternation` | `mode` (`sleep` / `co_resident`), `ok`, co_resident's used/total/headroom MiB |
| `subtask_inventory` | `items` (ids), `frames` (ref, sha256); sidecar: the request record |
| `subtask_inventory_confirmed` | `items` (whitelist), `by: terminal`, `sha256`; sidecar: the objects |
| `subtask_inventory_rejected` | `by` (`terminal` / `validator`), `reason` |
| `subtask_round_released` | `round`, `by: terminal` |
| `subtask_plan` | `round`, `loop`, `task`, `n`, `plan_file`, `sha256` (the plan file: subtasks with their rendered instructions, the template, the reference frames, the request record) |
| `subtask_plan_refused` | `round`, `loop`, `reason` (`not_whitelisted`, `bad_json`, `empty_plan`, `timeout`, ...) |
| `subtask_started` | `round`, `loop`, `index`, `attempt`, `instruction`, `episode_id` |
| `subtask_check` | `round`, `loop`, `index`, `attempt`, `episode_id`, `value` (true/false/null), `frames`; sidecar: the request record |
| `subtask_early_check` | `round`, `loop`, `index`, `attempt`, `segment`, `episode_id`, `steps`, `n`, `trigger` (`event`: `event_type`, `event_id`, `event_step`; `interval`: `every_steps`), `step` |
| `subtask_continued` | `round`, `loop`, `index`, `attempt`, `segment`, `after`, `value`, `used_steps`, `remaining_steps` |
| `subtask_policy_role` | `round`, `loop`, `role`, `switched` |
| `subtask_retry` | `round`, `loop`, `index`, `attempt` |
| `subtask_loop_done` | `round`, `loop`, `subtasks`, `retries`, `checks`, `outcome` (`done` / `success` / `failure` / `discard` / `already_restored`) |
| `subtask_round_abandoned` | `round`, `phase`, `why` |
| `vlm_sleep` / `vlm_wake` | `ok`, `level`, `mem_available_gib`, `mem_after_gib`, `ms` (wake: `wake_s`, `free_mib`, `gpu_before`, `gpu_after`, `was`) |
| `vlm_wake_refused` / `vlm_wake_failed` / `vlm_sleep_refused` | `reason` and the readings |

A request record (sidecar) holds what the analysis needs (Lynx
AERI-VLM-ANALYSIS-PLAN-20261017.md): kind, round, index, attempt, frames,
prompt sha256, request and response times, latency, prompt and completion
tokens, the raw answer, the parsed answer, valid or not, whitelist violations,
the outcome and its reason, the VLM's state before the request and the wake
time. The page reads the loop phase from these notes (`GET
.../runs/{id}` snapshot: `subtask`, from `metrics.subtask_progress`); the
metrics report has `subtasks` (rounds, loops, subtasks, retries, check
answers; never a success).

**Job file** (`subtask:` section; every key optional):

| Key | Default | Meaning |
| --- | --- | --- |
| `max_steps` | 200 | steps of one subtask episode |
| `max_retries` | 5 | resends of a subtask whose check said false |
| `max_subtasks_per_loop` | none | cap on one plan's subtasks |
| `vlm_min_free_mem_gib` | 28 | MemAvailable before a level-1 sleep |
| `vlm_sleep_fallback` | `wait_human` | `wait_human`, `level2` or `stay_awake` |
| `vlm_wake_min_free_gpu_mib` | from the VLM profile (fallback 23000) | free GPU memory a wake needs |
| `vlm_wake_headroom_mib` | 1024 (minimum) | added to that need: the wake threshold |
| `vlm_stay_awake_min_free_gpu_mib` | 4096 | free GPU memory for `stay_awake` |
| `vlm_alternation` | `sleep` | `sleep` or `co_resident` |
| `vlm_co_resident_headroom_mib` | 2048 | co_resident's startup headroom |
| `home_after_loop` | true | must be true (each loop ends at home) |
| `forward_folder`, `reverse_folder` | `<forward_folder>__subtask`, `__reverse` | rollout folders |
| `early_check` | absent (off) | `on_events` (false), `event_types` (`[gripper_open]`), `settle_steps` (8), `every_steps` (none, >= 40), `min_steps` (20), `cooldown_steps` (20), `max_checks` (3): the early done check above; absent keeps the plan digest |
| `reverse_policy_role`, `reset_prompts` | `forward`, absent | the reverse loop on the reset policy service and its frozen training sentences: see "Reverse loop on the reset policy" above; absent keeps the plan digest |
| `grasp_assist` | absent (off) | `enabled` (false), `grasp_source` (`operator`, or `auto` with `handoff: holding_fact`), `handoff` (`operator`, or `holding_fact`), `step_m` (0.01, at most 0.05), `max_steps` (40, at most 400), `max_travel_m` (0.35), `follow_error_m` (0.008), `max_follow_misses` (3), `yaw_enabled` (false), `yaw_step_rad` (0.15, at most 0.35), `max_yaw_rad` (1.57, at most 1.6), `grasp_height` (entries `<object words>\|<z>`, required for `auto`), `auto_max_retries` (2), `locator_coords` (`norm1000`), `grasp_pixel` (image centre), `holding_band` (entries `<object words>\|<lo>\|<hi>`, required when enabled): the takeover before the reset policy, see "Grasp takeover before the reset policy" above; absent keeps the plan digest |
| `vlm` | | `model`, `served_name`, `port` (8100), `gpu_memory_utilization` (0.70), `max_model_len` / `min_model_len` (16384), `sleep_mode` (true), `prewarm` (true), `fallback_gpu_memory_utilization` (0.72), `request_timeout_s`, `wake_timeout_s` (60) |

`task.instruction` is required; `termination.allow_early_stop` defaults to
false here (nothing judges while the policy runs) and `true` is refused, as
are `event_pause_judge` and `home_after_loop: false`. Reset-policy keys are
ignored; `subtask:` keys are ignored by the other strategies (their plan
digests do not change). The plan keeps the task name, the template and the
VLM profile, never a subtask's text.

```yaml
schema_version: levi.aeri.job.v1
experiment:
  name: r20261017-plates-sub
  episodes: 5
  execution_mode: assisted
policies:
  forward:
    deployment:
      checkpoint_id: pi05_fr3_all_step49999
      config: pi05_fr3_all_state
      checkpoint_dir: /abs/path/to/checkpoints/pi05_fr3_all_step49999
task:
  instruction: stack the plates of same color together
reset:
  strategy: subtask_loop
subtask:
  max_steps: 200
  max_retries: 5
  vlm:
    model: RedHatAI/Qwen3.8-27B-INT4
    served_name: qwen3.8-27b
recording:
  rollout_root: /abs/path/to/online_rollout_data
```

The binding (`levi.aeri.fr3.binding.v1`) has `subtask_vlm` instead of
`providers`, and only the `forward` policy (both loops use it):
`"subtask_vlm": {"base_url": "http://127.0.0.1:8100", "model": "<served
name>", "service": {...}}` (optional `extra_body`, `gpu_index`, and the image
cap `max_images` 1–8, default 2, and `history_frames` 0–4, default 0: see the
camera frame bus below); the port must
be the job's `subtask.vlm.port`, and `service` is required (below). A
forward-only `policy_swap` block lets the run start and stop its policy
service itself. The operator runs the usual sequence in terminal
D: `python scripts/aeri.py check --config JOB --binding BINDING`, then
`python scripts/aeri.py execute --config JOB --binding BINDING
--expect-plan <plan sha256> --expect-binding <binding sha256>`.

**Terminal D runs the VLM service** from the binding's required
`subtask_vlm.service` block (`unit` a `levi-aeri-vlm-*` name, `argv` an
absolute program and plain arguments, optional `env`, `gpu_lock` LEVI's
absolute `.gpu.lock`, `need_policy_mib`, optional `ready_timeout_s`), and the
policy too with a forward-only `policy_swap` (`levi/automatic/subtask_units.py`).
The argv must match the job's `subtask.vlm`: the `model` (required here) as an
argument, `--port`, `--max-model-len`, `--gpu-memory-utilization` and, when
the job names one, `--served-model-name`; a mismatch refuses the run before
anything starts.
Each step prints `n/7 what happens / what to do / how to stop` with a pass or
fail line and goes to `<rollout_root>/.aeri/units/<run>-steps.jsonl` and, once
the run journal exists, to `subtask_service_step` notes:

1. preflight: LEVI's GPU flock (held to the end), free GPU memory for the
   policy plus the VLM (both numbers printed), MemAvailable, ports 8000 and
   8100; a leftover VLM unit of ours is stopped only when its recorded
   identity still matches. Every role the binding declares is covered: with
   the reset role the reset service's port must be free too, and the policy
   memory is the most any role's service takes (`need_policy_mib` is the
   forward service's need at its `mem_fraction`; another role's scales with
   its own fraction, never below it), so a busy reset port refuses before the
   forward loop starts;
2. the VLM as our unit (`systemd-run --user`), ready when the unit is active,
   listens from inside its own cgroup and answers `/health`; its identity
   (unit, pid, starttime) is recorded at once;
3. the VLM to sleep (MemAvailable checked first);
4. the policy service (the forward-only `policy_swap` unit), before any arm
   I/O as before;
5. the inventory and its confirmation; 6. the rounds;
7. shutdown: the policy unit and the VLM unit are stopped (the VLM only while
   its identity matches; otherwise it is left and the operator decides), then
   the release check (our pids gone from nvidia-smi, the memory back), and
   only then the lock is released; a failed check is reported.

The inventory comes after the policy start, not before it as first proposed:
it needs the cameras, which the bridge opens only after the policy service is
up and checked, and the peak is the same (the VLM sleeps while the policy
loads). A port held by anything that is not our recorded unit refuses the
start and stops nothing: this run and the product's `levi live` vLLM exclude
each other on :8100, and stopping the live service (`levi live stop`) is the
operator's step. A failure at any step stops only the units this run started
and prints which. The z floor is the binding's `safety.min_z` for every
subtask prompt (the AERI bridge does not use the client's per-task floor
table, and nothing the VLM answers reaches the clamp), as for whole-task runs.

### Rollout sets (`levi/automatic/rollouts.py`)

The policy runs only during each subtask episode, and each episode is its own
demo folder (`<forward_folder>__subtask/demo_NNNN` forward,
`<forward_folder>__reverse/demo_NNNN` reverse). A round is therefore a forward
set and a reverse set, each with one or more subtasks; a retried subtask has
several attempts, so several demos. `rollouts.json` in the run folder
(`levi.aeri.rollouts.v1`) organises them as rounds -> sets (`forward`,
`reverse`) -> subtasks (index, instruction, pick, place) -> attempts
(episode id, `demo` relative to the recording root, frames, start and end
time, seconds, stop reason, `check`). It is derived and can be deleted and
rebuilt at any time: no demo is copied or moved.

- Built only from what the run already wrote: the journal (read without its
  lock, never written), the `subtasks/` sidecars it names, `plan.json`,
  `labels/` and each demo's `metadata.json`. A recording segment is one
  `subtask_started` note; its demo is the folder whose
  `eval.aeri.episode_id` is that episode id, exactly (a value stored as a
  Python repr is read with `ast.literal_eval`, never `eval`). An attempt
  without a demo, or a demo that matches no attempt (`unmatched_demos`), is
  listed in `problems`; nothing is guessed. A demo still named
  `incomplete_*` (never sealed) is `demo: null` with an `incomplete` entry
  that says why.
- `attempts` remains the compatible array name, but each entry is a recording segment. `attempt` keeps its journal value; `segment` and `continues` come from the start note (including its named sidecar). Only newly generated first-segment notes that omit both fields default to segment 1. Old cached entries without these fields display “Segment not recorded”; repeated attempt numbers never imply continuation. The UI counts recording segments and displays the previous episode reference only when explicitly recorded. Both new fields use the existing projection validation and text scrubbing.
- `check` is the VLM's judgement of the subtask (`subtask_check`, `by:
  vlm`). It is never an operator label nor an outcome. A person's labels
  appear only where they exist: `operator_label` on a round from
  `labels/round_label.jsonl`, on an attempt from
  `labels/operator_label.jsonl`.
- A round's `outcome` is `forward_done`, `forward_failed`, `discarded`,
  `abandoned` (`subtask_round_abandoned`, e.g. after a resume), `locked`
  (the run went to `FAULT_LOCKED` during it) or `incomplete` (the journal
  ends before its forward loop did); each set has its own `outcome`.
  `motion_refused` and similar notes stay on the round they happened in.
- At run close (subtask_loop runs, `fr3_run`) the file is written once,
  best effort: a failure leaves a `rollouts_write_failed` journal note and
  changes no motion, state or exit code.
- `levi automatic rollouts --run-dir D [--rollout-root R] [--write]
  [--json]` (also `python scripts/aeri.py rollouts ...`) prints a summary
  (rounds, per set subtasks x recording segments, problems). It reads only; `--write`
  writes `rollouts.json` (temporary file, then rename) and nothing else.
  `--rollout-root` defaults to the run's `launch.json` or plan. Readers use
  `rollouts.load_or_build`: the file when it is newer than the journal, else
  a fresh build in memory.

### Rollout sets in the run window

A subtask-loop run records one demo per policy segment, so one round leaves
many demos: a forward set (one or more demos per subtask) and a reverse set
(the same, retries included). The run window of such a run has a
**Rollouts** section, closed until a person opens it, that shows them as
round -> forward set / reverse set -> subtask -> attempts. Each attempt shows
its instruction, frames, episode wall time (from dispatch to result, checks
included; not policy time), stop reason, the model's check (always named a
model judgement, never a success; for a forward attempt it, the stop reason
and the outcomes derived from it show only after the operator labels the
round), the operator's label when there is one,
and the two camera videos with the viewer's video player. The section only
reads: it has no control.

The data is `GET runs/{id}/rollouts` (below), the rollout manifest
`levi.aeri.rollouts.v1` that `levi.automatic.rollouts.load_or_build` returns
(the stored `rollouts.json` when it is newer than the journal, else built in
memory; nothing is written). Videos are never served by this route: an
attempt's demo is matched, by the episode id in its `metadata.json`, to a
dataset LEVI already serves (a raw capture of its own or a linked live
dataset `live.<group>__<task folder>` with a ready browsing view), and the
URLs go through the dataset file service (`/api/levi/files/<name>/videos/…`)
with its own checks. Without such a dataset the attempt keeps its demo path
and says "Video not available" with the reason.


## Reset-mode matrix (`levi/automatic/modes.py`)

The "policy evaluation only" mode (`reset.strategy: human_assisted`) is
the same pipeline as the mode with a reset policy, not a second one, and it
is kept that way by a registry. `MODE_MATRIX` maps each capability of a run
to one cell per reset mode: `same`, `differs:<one sentence>` or
`n/a:<reason>` (the reason is required). The capabilities are enumerated
from the code by the functions in `modes.SOURCES`: every transition of the
state machine (`transition:A->B`), the reset arbitration
(`arbitration:plan:<decision>`, `arbitration:after_reset:<outcome>`), every
top-level key of `metrics.report` (`metrics:<key>`) and every `levi
automatic` subcommand (`cli:<name>`). Not enumerated yet, to be appended to
`SOURCES` by the tasks that create them: the recorder's session roles and
manifest fields, the `/api/levi/automatic/*` routes and the job file's keys.

`modes.RESET_ONLY_TRANSITIONS` names the transitions `human_assisted` never
takes (into, within and out of `RESET_*`), written out rather than derived.
A fake-driven test runs the same scenarios in both modes (ready scenes,
scenes that are not ready, an exhausted or failing reset, a failed
preflight, a red light, operator stops, a crash after every prepared line
and inside resumes) and requires each mode to reach exactly the transitions
the matrix gives it: `human_assisted` reaches what `single_reset_policy`
reaches minus those transitions.

**The registration guard** (`tests/automatic/test_mode_matrix_guard.py`)
collects `tests/automatic` in a child pytest and reads the
`@pytest.mark.mode_matrix("<capability>", ...)` markers. It fails when a
capability the code has is not in the matrix (or the matrix names one the
code no longer has), when a `same` or `differs` cell has no collected test
in that mode, when a cell lacks its reason, or when a marker is wrong: no
capability, an unknown one, no mode, a claim on an `n/a` cell. A test's
mode is its `reset_mode` parameter (the fixture in `tests/conftest.py`
runs it once per mode) or, for a test written for one mode, `modes=(...)`
on the marker. A test that never runs (a skip, or a `skipif`/`xfail` whose
condition holds, as pytest evaluates it) covers nothing. Counter-example
tests prove each failure.

**Adding a capability** (a transition, a reason path, a metrics key, a
subcommand; later an API route or a job key):

1. add its row to `MODE_MATRIX`: `same`, `differs:<how>` or
   `n/a:<why>` for each mode; a new kind of capability also gets a source
   function in `SOURCES`;
2. mark a test that covers it in each mode where the cell is not `n/a`,
   with the `reset_mode` fixture where the test is the same for both;
3. regenerate the snapshot (`python -m levi.automatic.modes >
   tests/automatic/snapshots/mode_matrix.json`) and this table (`uv run
   levi docs sync`, which writes both language versions), then run
   `tests/automatic`.

The independent review of an AERI change checks that `MODE_MATRIX` was
updated and both modes have tests.

<!-- levi:generated aeri-reset-modes -->
| Capability | `single_reset_policy` | `human_assisted` |
| --- | --- | --- |
| `arbitration:after_reset:action_refused` | differs: only this mode runs reset episodes | n/a: no reset policy runs: a scene that is not ready waits for a person |
| `arbitration:after_reset:camera_stale` | differs: only this mode runs reset episodes | n/a: no reset policy runs: a scene that is not ready waits for a person |
| `arbitration:after_reset:operator_stop` | differs: only this mode runs reset episodes | n/a: no reset policy runs: a scene that is not ready waits for a person |
| `arbitration:after_reset:policy_error` | differs: only this mode runs reset episodes | n/a: no reset policy runs: a scene that is not ready waits for a person |
| `arbitration:after_reset:reset_horizon_exhausted` | differs: only this mode runs reset episodes | n/a: no reset policy runs: a scene that is not ready waits for a person |
| `arbitration:after_reset:reset_verified` | differs: only this mode runs reset episodes | n/a: no reset policy runs: a scene that is not ready waits for a person |
| `arbitration:after_reset:scene_reset_required` | differs: only this mode runs reset episodes | n/a: no reset policy runs: a scene that is not ready waits for a person |
| `arbitration:after_reset:scene_unknown` | differs: only this mode runs reset episodes | n/a: no reset policy runs: a scene that is not ready waits for a person |
| `arbitration:after_reset:watchdog_timeout` | differs: only this mode runs reset episodes | n/a: no reset policy runs: a scene that is not ready waits for a person |
| `arbitration:plan:ready` | same | same |
| `arbitration:plan:reset_required` | differs: runs the reset policy while attempts remain, then asks a person | differs: asks a person (scene_reset_required) |
| `arbitration:plan:unavailable` | differs: as unknown: never skips the reset | differs: asks a person (scene_unknown) |
| `arbitration:plan:unknown` | differs: runs the reset policy, or asks a person with on_unknown wait_human | differs: asks a person (scene_unknown) |
| `cli:attach` | same | same |
| `cli:doctor` | same | differs: the launch check fails without a scene provider that can answer |
| `cli:label` | same | same |
| `cli:plan` | same | differs: a real mode is refused for want of a scene provider that can answer too; a dry run plans the same way |
| `cli:report` | same | same |
| `cli:resume` | same | same |
| `cli:rollouts` | same | same |
| `cli:run` | same | differs: a dry-run scene that is not ready ends the run in WAIT_HUMAN |
| `cli:runs` | same | same |
| `cli:scene-answer` | differs: no person is asked about the scene: the runner answers not_supported | differs: relayed to the person's scene check with scene_check operator_attested (not_supported with a machine provider) |
| `cli:status` | same | same |
| `cli:stop` | same | same |
| `cli:validate` | same | differs: a real run is refused without a scene provider that can answer; --dry-run validates |
| `metrics:agreement` | same | same |
| `metrics:automation` | differs: every intervention is unplanned | differs: a scene check sending the run to a person is planned |
| `metrics:autonomous` | same | same |
| `metrics:comparable` | same | same |
| `metrics:discarded_beyond_limit` | same | same |
| `metrics:early_termination` | same | same |
| `metrics:human_minutes_per_valid_episode` | same | same |
| `metrics:mode_source` | same | same |
| `metrics:mode_specific` | same | same |
| `metrics:note` | same | same |
| `metrics:operator_verdicts` | same | same |
| `metrics:reset` | same | differs: no reset episodes: resets and their durations stay 0; skip decisions count forward starts only |
| `metrics:reset_mode` | same | same |
| `metrics:rounds` | same | same |
| `metrics:scene_check` | same | same |
| `metrics:scene_decisions_by_human` | same | same |
| `metrics:schema` | same | same |
| `metrics:subtasks` | same | same |
| `metrics:time_per_valid_episode_ms` | same | same |
| `metrics:truth` | same | same |
| `metrics:truth_labels` | same | same |
| `metrics:turnaround` | differs: human_reset_ms only when the reset policy gave up | differs: reset_policy_ms is always 0 |
| `transition:FAULT_LOCKED->FAULT_LOCKED` | same | same |
| `transition:FAULT_LOCKED->PREFLIGHT` | same | same |
| `transition:FORWARD_ACTIVE->FAULT_LOCKED` | same | same |
| `transition:FORWARD_ACTIVE->FORWARD_JUDGING` | same | same |
| `transition:FORWARD_ACTIVE->FORWARD_STOPPING` | same | same |
| `transition:FORWARD_FINALIZE->FAULT_LOCKED` | same | same |
| `transition:FORWARD_FINALIZE->ROBOT_HOME` | same | same |
| `transition:FORWARD_JUDGING->FAULT_LOCKED` | same | same |
| `transition:FORWARD_JUDGING->FORWARD_ACTIVE` | same | same |
| `transition:FORWARD_JUDGING->FORWARD_FINALIZE` | same | same |
| `transition:FORWARD_JUDGING->WAIT_HUMAN` | same | same |
| `transition:FORWARD_STOPPING->FAULT_LOCKED` | same | same |
| `transition:FORWARD_STOPPING->FORWARD_FINALIZE` | same | same |
| `transition:GRASP_ASSIST->FAULT_LOCKED` | n/a: only the subtask_loop strategy (outside this matrix) has it | n/a: only the subtask_loop strategy (outside this matrix) has it |
| `transition:GRASP_ASSIST->RESET_ACTIVE` | n/a: only the subtask_loop strategy (outside this matrix) has it | n/a: only the subtask_loop strategy (outside this matrix) has it |
| `transition:GRASP_ASSIST->WAIT_HUMAN` | n/a: only the subtask_loop strategy (outside this matrix) has it | n/a: only the subtask_loop strategy (outside this matrix) has it |
| `transition:PREFLIGHT->FAULT_LOCKED` | same | same |
| `transition:PREFLIGHT->PREFLIGHT` | n/a: only the subtask_loop strategy (outside this matrix) has it | n/a: only the subtask_loop strategy (outside this matrix) has it |
| `transition:PREFLIGHT->VERIFY_INITIAL` | same | same |
| `transition:PREFLIGHT->WAIT_HUMAN` | same | same |
| `transition:RESET_ACTIVE->FAULT_LOCKED` | differs: only this mode runs reset episodes | n/a: no reset policy runs: a scene that is not ready waits for a person |
| `transition:RESET_ACTIVE->RESET_JUDGING` | differs: only this mode runs reset episodes | n/a: no reset policy runs: a scene that is not ready waits for a person |
| `transition:RESET_ACTIVE->RESET_VERIFY` | differs: only this mode runs reset episodes | n/a: no reset policy runs: a scene that is not ready waits for a person |
| `transition:RESET_FINALIZE->FAULT_LOCKED` | differs: only this mode runs reset episodes | n/a: no reset policy runs: a scene that is not ready waits for a person |
| `transition:RESET_FINALIZE->SCENE_ASSESS` | n/a: only the subtask_loop strategy (outside this matrix) has it | n/a: only the subtask_loop strategy (outside this matrix) has it |
| `transition:RESET_FINALIZE->VERIFY_INITIAL` | differs: only this mode runs reset episodes | n/a: no reset policy runs: a scene that is not ready waits for a person |
| `transition:RESET_FINALIZE->WAIT_HUMAN` | differs: only this mode runs reset episodes | n/a: no reset policy runs: a scene that is not ready waits for a person |
| `transition:RESET_JUDGING->FAULT_LOCKED` | differs: only this mode runs reset episodes | n/a: no reset policy runs: a scene that is not ready waits for a person |
| `transition:RESET_JUDGING->RESET_ACTIVE` | differs: only this mode runs reset episodes | n/a: no reset policy runs: a scene that is not ready waits for a person |
| `transition:RESET_JUDGING->WAIT_HUMAN` | differs: only this mode runs reset episodes | n/a: no reset policy runs: a scene that is not ready waits for a person |
| `transition:RESET_VERIFY->FAULT_LOCKED` | differs: only this mode runs reset episodes | n/a: no reset policy runs: a scene that is not ready waits for a person |
| `transition:RESET_VERIFY->RESET_FINALIZE` | differs: only this mode runs reset episodes | n/a: no reset policy runs: a scene that is not ready waits for a person |
| `transition:ROBOT_HOME->FAULT_LOCKED` | same | same |
| `transition:ROBOT_HOME->SCENE_ASSESS` | same | same |
| `transition:ROBOT_HOME->WAIT_HUMAN` | same | same |
| `transition:SCENE_ASSESS->COMPLETED` | same | same |
| `transition:SCENE_ASSESS->FAULT_LOCKED` | same | same |
| `transition:SCENE_ASSESS->FORWARD_ACTIVE` | same | same |
| `transition:SCENE_ASSESS->GRASP_ASSIST` | n/a: only the subtask_loop strategy (outside this matrix) has it | n/a: only the subtask_loop strategy (outside this matrix) has it |
| `transition:SCENE_ASSESS->RESET_ACTIVE` | differs: only this mode runs reset episodes | n/a: no reset policy runs: a scene that is not ready waits for a person |
| `transition:SCENE_ASSESS->WAIT_HUMAN` | differs: only when the reset policy is disabled, out of attempts, or on_unknown is wait_human (an unplanned intervention) | differs: the normal path of a scene that is not ready: a person resets it (a planned intervention) |
| `transition:VERIFY_INITIAL->COMPLETED` | same | same |
| `transition:VERIFY_INITIAL->FAULT_LOCKED` | same | same |
| `transition:VERIFY_INITIAL->FORWARD_ACTIVE` | same | same |
| `transition:VERIFY_INITIAL->GRASP_ASSIST` | n/a: only the subtask_loop strategy (outside this matrix) has it | n/a: only the subtask_loop strategy (outside this matrix) has it |
| `transition:VERIFY_INITIAL->RESET_ACTIVE` | differs: only this mode runs reset episodes | n/a: no reset policy runs: a scene that is not ready waits for a person |
| `transition:VERIFY_INITIAL->WAIT_HUMAN` | differs: only when the reset policy is disabled, out of attempts, or on_unknown is wait_human (an unplanned intervention) | differs: the normal path of a scene that is not ready: a person resets it (a planned intervention) |
| `transition:WAIT_HUMAN->COMPLETED` | same | same |
| `transition:WAIT_HUMAN->FAULT_LOCKED` | same | same |
| `transition:WAIT_HUMAN->PREFLIGHT` | same | same |
<!-- /levi:generated aeri-reset-modes -->

## Command line (`levi/automatic/cli.py`)

```
levi automatic doctor   [--config F] [--json]
levi automatic validate --config F [--json]
levi automatic run      --config F --dry-run [--episodes N] [--scenes S] [--keep DIR] [--json]
levi automatic status   --run-dir D [--json]
levi automatic report   --run-dir D [--config F] [--truth T] [--format md|json]
levi automatic label    --run-dir D --episode ID --value success|failure|discarded|unclear [--principal P] [--note N] [--json]
levi automatic rollouts --run-dir D [--rollout-root R] [--write] [--json]
levi automatic plan     --config F [--mode M] [--episodes N] [--scenes S] [--keep DIR] [--json]
levi automatic run      --config F --mode M --detach|--foreground [--expect-plan SHA] [--wait S]
levi automatic runs     [--json]
levi automatic stop     --run R | --run-dir D [--principal P] [--command-id C] [--wait S]
levi automatic resume   --run R | --run-dir D [--expected-seq N] [--principal P] [--command-id C]
levi automatic scene-answer --run R --request-id Q --predicates a=true,b=null
levi automatic attach   --run R | --run-dir D --detach|--foreground
```

`levi automatic …` runs the same command. Every option's help is in
English and Chinese. `plan`, `run --mode`, `runs`, `stop`, `resume`,
`scene-answer` and `attach` belong to launched runs: see
[Launching runs](#launching-runs-launchpy-runnerpy-controlpy) below.

- `doctor` is read-only: the contract snapshots, the fakes, the job file,
  whether the rollout root is writable. It says that a real robot adapter
  is not in this version (not required, so the exit code stays 0).
- `validate` reads the job file and prints the plan and its `plan_sha256`
  (the journal's plan hash); exit 2 with the reason when it is refused. It
  checks a real run unless `--dry-run` is given: a job without
  `task.initial_state_spec` is refused (no scene is ever ready, so no
  forward episode could start; the error says how to fix it), and so is the
  human-assisted mode without a scene provider (none can be configured for
  a real run yet). With `--dry-run` the same job passes with a warning;
  `doctor` reports the same as its `launch` check.
- `run` **refuses without `--dry-run` or `--mode dry_run`** (exit 2): there
  is no real run in this version (`--mode shadow|assisted|autonomous` exits
  2 too). A dry run drives the in-process fakes only, in a temporary
  folder (deleted afterwards; `--keep DIR` keeps it in a new or empty
  folder), never in the job's `rollout_root`, with every socket connection
  refused while it lasts. Nothing real has motion authority: the only
  robot is `FakeRobot`. `--scenes reset_required,ready` sets the first scene
  decisions of the fake.
- `status` reads a run's journal without its lock and without writing
  (a torn tail is reported, not cut; a corrupt journal is `FAULT_LOCKED`).
- `report` prints the metrics (above) as Markdown or JSON.
- `label` appends an operator's label for an ended forward episode (see
  "Operator labels and the dual-label comparison"). It checks the episode
  first, then asks at a terminal: outside one it is refused (exit 2,
  nothing written); the operator types the value to confirm. The question
  goes to stderr and names the current label, never the automatic
  verdict nor how the episode ended; the write checks again that the episode has ended.
  `--principal` (default `operator`) is an opaque id.

**The job file** (`levi.aeri.job.v1`, a draft like the contract, HA-23)
uses the same strict YAML subset; unknown sections and keys are refused,
and only these are read in v1:

```yaml
schema_version: levi.aeri.job.v1
experiment:
  name: r20261010-a           # the run id (no dots)
  episodes: 30
  random_seed: 42
  execution_mode: shadow      # shadow | assisted | autonomous (checked only)
policies:
  forward:
    max_steps: 120
  reset:
    max_steps: 80
task:
  instruction: stack the plates
  reset_instruction: "Reset: stack the plates"
  success_condition: "All plates of one colour are stacked."   # optional
  initial_state_spec: initial-state.yaml   # relative to this file
termination:                  # TerminationConfig fields
  min_steps: 10
reset:
  strategy: single_reset_policy   # single_policy is accepted too; human_assisted
  max_attempts: 1
  on_unknown: reset               # or wait_human
recording:
  rollout_root: /data/rollouts
  group: aeri
  forward_folder: stack_plates__r20261010-a
  reset_folder: reset_stack_plates__r20261010-a
```

**Success condition.** `task.success_condition` is optional: one paragraph of at most 500
characters (no line break). It is written into the frozen plan (`plan.success_condition`,
so it changes `plan_sha256`) only when given; a job without it has exactly the plan and the
digest it had before the field existed (a test pins that). **It is only recorded and shown**
(plan card, run window): no verdict reads it. `human_assisted` keeps it (a person resetting by hand still has
a condition for success).

## Launching runs (`launch.py`, `runner.py`, `control.py`)

T-CL-07..09, design X2 §3–§5. One launch core serves the command line and,
later, the HTTP API: both call `launch.plan()` and `launch.launch()`, so the
same job file gives the same `plan_sha256` on both (a test asserts it for
every entry point). **Only `dry_run` launches in this version**: the
in-process fakes, no network, no motion authority over anything real.

**The plan** (`levi automatic plan --config F [--mode M] --json`, exit 0
when launchable). It names the execution mode, the reset mode and scene
check, the roles, the adapters, the run folder, the Initial State Contract
(`id@version`, status, sha256), whether it moves the robot, every check and
the refusals. `plan_sha256` is the sha256 of the normalised plan: the job
loader's plan (sorted keys, defaults filled in, the rollout root an
absolute real path, the contract file's byte hash, the keys the reset mode
ignores left out) with the execution mode and the allowed overrides
(`episodes`; `scenes` for a dry run's fake) applied. Who asks, from where
(command line or API) and how the run is hosted are not in it. Without
`--mode` and overrides it is `validate`'s digest. Planning writes nothing
but the core key, once.

**Checks and refusals.** `E_NO_ROBOT_ADAPTER` (any mode but `dry_run`;
`launch()` checks again whatever the plan said), `E_JOB_INVALID`,
`E_OVERRIDE`, `E_RUN_EXISTS` (the run id is the experiment name and is used
once: its folder or its index entry exists), `E_ROLLOUT_ROOT`, `E_KEEP_DIR`,
`E_NO_CONTRACT`, `E_SCENE_PROVIDER_MISSING` (the human-assisted mode, as
before), `E_ROBOT_BUSY` (another run holds
`$LEVI_AERI_HOME/robot-<adapter>.lock`) and `E_ROBOT_BUSY_CLIENT` (a live
evaluation session that is not AERI's under the rollout root: not ended,
not crashed; read from the session files only, no port). The last two
apply to the real robot only; a dry run's fake robot is its own. A draft
contract is a warning (`W_CONTRACT_DRAFT`). For the API, job files must lie
under `LEVI_AERI_JOB_ROOTS` (`E_JOB_OUTSIDE_ROOTS`).

**The launch token** (against an edit between reading a plan and starting
it): `v1.<expires>.<hmac>`, an HMAC-SHA256 under the core key
(`$LEVI_AERI_HOME/core.key`, 0600, made once, never printed) of the plan
digest, the job file's identity (device, inode, size, modification and
change times, sha256) and a ten-minute expiry. `launch()` plans again: an
edited or merely touched job file, an edited contract or another digest is
`E_PLAN_CHANGED`, an old token `E_TOKEN_EXPIRED`. `run --mode M
--expect-plan SHA` refuses unless the plan is still the one you read.

**Hosting.** `run --mode dry_run --detach` starts the runner in its own
systemd user unit: `systemd-run --user --unit=levi-aeri-<run_id> --collect
-p KillMode=control-group -p TimeoutStopSec=120 <python> -m
levi.automatic.runner --run-dir D --plan-sha256 X`, **without `Restart`**: a
runner that crashed is brought back by a person (`attach`). It never lives
in the product's cgroup and is never recorded in the product's
`processes.json`, so stopping or restarting LEVI does not stop a run.
`--foreground` runs it in this terminal. A runner that owns its process
(systemd or `--foreground`) drives the dry run with every socket connection
refused (`cli.no_network`, as `run --dry-run` does); the `inprocess` backend
(the runner in a thread of another program) cannot guard the whole process
and does not. A launched dry run writes into
`$LEVI_AERI_HOME/dry-runs/<run_id>/` (or `--keep DIR`), never into the job's
rollout root.

**The runner** reads the job file again and recomputes the digest; another
digest is refused before anything is written (exit 2). It names itself in
`<run_dir>/runner.json` and in the index `$LEVI_AERI_HOME/runs/<run_id>.json`
(pid, process identity, state); `levi automatic runs` lists the index with
whether each runner still lives. It drives the run until it needs a person
or completes, then waits for commands; it exits when the run completes, or
on SIGTERM.

**SIGTERM and Ctrl+C** (`systemctl --user stop levi-aeri-<run_id>`, Ctrl+C
under `--foreground`, a logout: with `Linger=no` the user manager stops
every unit of the user, so a logout is a SIGTERM to the runner). While the
run is under way (an episode, a scene check, a reset), it is a controlled
stop by `system:sigterm`: the episode ends at its boundary (stopping,
finalize, home), the run waits for a person (`WAIT_HUMAN`,
`operator_stop`), no new episode starts, and the runner exits. While the
run already holds (`WAIT_HUMAN`, `FAULT_LOCKED`) no stop is registered and
the run is **not** ended: the runner exits and leaves it as it is (result
`exited_without_stop`). Only a typed `stop` ends a run. A run left this way
is brought back with `attach`, which locks it (`FAULT_LOCKED`,
`recovery_ambiguous`) until a person resumes it. The signal handler only
sets a flag; the command thread registers the stop.

**The command channel.** `stop`, `resume` and `scene-answer` write
`<run_dir>/control/inbox/<command_id>.json` (written whole and synced, then
linked into place: never half a command, never replaced; folders 0700). The
runner polls every 50 ms, calls the orchestrator's thread-safe
`stop()`/`resume()` and writes `control/results/<command_id>.json`. A
command id acts once: the same command again (a second click, a retry with
`--command-id`) is `already_queued` and gets the first result; the
orchestrator answers a resume it already did with `repeated`; another
command under a used id is `command_used`. A resume names the journal line
it applies at (`--expected-seq`, default the next one); a stale one is
`stale_sequence`. Command files survive a crashed runner and are judged by
the next one. A runner takes each command file once: when its result cannot
be written (disk full, read-only), the write is retried with back-off and
then given up (`result_write_failed` in `control.jsonl`, a
`command_result_lost` note); the command is not carried out again. Commands
still queued when the runner's loop ends are answered `E_RUNNER_EXITING` and
not carried out (nothing would drive the run after them): send them again
with a new id once a runner serves the run. Every command is audited twice: an `operator_command` note in
the run's journal (who, the command id, the result, when) and a line in
`$LEVI_AERI_HOME/control.jsonl` (issued and result). Ids, names and files
are checked before use (the id pattern, no symbolic link, at most 64 KiB,
strict JSON, exact keys).

**Typed confirmation.** `stop` asks you to type `stop <run_id>`; `resume`
asks for both confirmations (environment handled, health checked again)
and `resume <run_id>`; `scene-answer` asks for `answer <request_id>`.
Without a terminal (standard input not a TTY) they refuse and write
nothing; there is no option that skips the question. They also need a live
runner (`E_NO_RUNNER`: attach first). A scene answer reaches only a
person's scene check (`scene_check: operator_attested`); a machine provider
answers `not_supported`.

**Attach.** `levi automatic attach --run R --detach|--foreground` starts a
new runner on a run whose runner is gone: `Orchestrator.restore` runs the
journal's recovery, so the run is `FAULT_LOCKED` (`recovery_ambiguous`),
nothing is replayed and no motion is authorised until an operator's
`resume` leads it through `PREFLIGHT` and a fresh initial-state check.
Refused while a runner of the run lives (`E_RUNNER_ALIVE`) and for a
completed run (`E_RUN_COMPLETED`). A dry run restored this way starts its
fakes again from their scripts.

**Settings.** `LEVI_AERI_HOME` (default `~/.levi-aeri`, created 0700): the
core key, robot locks, run index, command audit and launched dry runs.
`LEVI_AERI_JOB_ROOTS`: folders separated by `:` under which the API may
pick job files (the command line takes any path). Unset, it is the one
folder `<LEVI_AERI_HOME>/jobs`, created when the launch wizard writes its first job.

## HTTP interface (`levi/automatic/api.py`)

The product page reaches the pipeline through routes under
`/api/levi/automatic` (the front end proxies them with the person's token).
They only **read** run folders and **call** the layers above: nothing here
moves a robot. Only `dry_run` launches in this version; every other
execution mode answers `501 no_robot_adapter`. Errors are
`{"detail": {"code", "message", ...}}`; request bodies are strict (`"yes"`
is not `true`, `"3"` is not `3`, unknown fields are refused). Times are epoch
milliseconds. Ids (run, command, request, evidence) match
`[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}` before they touch a path; absolute paths
are scrubbed from every text that leaves.

| Route | Who | What |
| --- | --- | --- |
| `GET capabilities` | read | adapters, execution modes (only `dry_run` is available), reset modes, scene checks, defaults |
| `GET policies` | read | deployable checkpoints from `LEVI_AERI_POLICY_ROOT` (directory listings only; weights are never read or hashed): `id`, `role`, `config`, `sha256_status` (`verified`: a hash list naming the weight files exists on disk, LEVI does not recompute it; `recorded`; `none`), `notes`; `reset_available` is false unless a checkpoint is *stated* to be a reset policy (the page then offers a person's reset only) |
| `GET jobs` | read | job files under `LEVI_AERI_JOB_ROOTS`: opaque `id` (no path), `name`, `valid`, `reset_mode`, `errors` |
| `POST jobs` | person | the wizard form becomes a **new** job file in `<first job root>/wizard/` (never overwrites: `409 job_exists`; the same form again is the same file). Checkpoints must come from `GET policies`; `human_assisted` takes no reset policy; `422 job_invalid` lists `errors: [{field, message}]`. The selected checkpoint, serving config and discovered directory are frozen in each policy's `deployment` block and included in the plan digest. A scene check by a person (`operator_attested`) needs an Initial State Contract the form cannot name yet |
| `POST plan` | read | the launch plan (`launchable`, `refusals`, `checks`, `launch_token`, `token_expires_at`) and `requirements` (below); the mode defaults to `dry_run` |
| `POST runs` | person | launch the plan that was read (`plan_sha256`, `launch_token`, `confirm: "launch"`, `request_id`): `412 plan_changed`/`token_expired`, `409 run_exists`/`robot_busy`, `501 no_robot_adapter`, `503 systemd_unavailable`. The same `request_id` returns the same run, also after a restart |
| `GET runs`, `GET runs/{id}` | read | summaries; the snapshot: state, `seq`, episodes, counters, the waiting card, the open scene question, a one-time `challenge` (bound to `seq`, 60 s, memory only), the runner, `requirements`, `progress` and `revisions` (below) |
| `GET runs/{id}/events?after=&limit=` | read | journal transitions and notes after a sequence |
| `GET runs/{id}/metrics` | read | `metrics.report` |
| `GET runs/{id}/subtasks` | read | a `subtask_loop` run's notes (`subtask_*`, `vlm_*`) with their detail parsed: a detail that names a `subtasks/…-detail.json` sidecar is read whole from it when the sidecar is below the run folder and matches its SHA-256 (else `sidecar_problem`); a detail that does not parse is `null` with `unparsed`. Each frame is `{ref, sha256, stored}` (`stored`: under `evidence/frames/`, so `GET frames/{sha256}` serves it). The plan files the `subtask_plan` notes name are checked against their SHA-256 (`plans[sha256].ok`, else `problem`: `bad_path`, `missing`, `sha256_mismatch`, `bad_shape`). Empty for any other run. Read-only: the page shows a round, the operator releases it at the terminal |
| `GET runs/{id}/rollouts` | read | the run's rollout sets (`levi.aeri.rollouts.v1` from `levi.automatic.rollouts.load_or_build`; nothing is written): rounds (`outcome`, `notes`, `abandoned`, `locked`, round `operator_label`), each with `sets.forward` / `sets.reverse` (`null` when that side never ran; `plan_file`, `task`, `outcome`, `subtasks`), each subtask with its `attempts` (`episode_id`, `demo`, `instruction`, `frames`, `seconds`, `started_at`, `ended_at`, `stop_reason`, `check`, `sealed`, `incomplete`, `operator_label`, `media`). Only these fields leave: a `check` keeps its `value` (the model's judgement); private request-evidence names become `<private>`; texts are path-scrubbed. Checks, stop reasons and outcomes are shown before the round is labelled: the maintainer turned the rollout-set blind rule (L2-AERI-SUBTASK-CHECK-BLIND) off on 2026-10-18, so this route passes no `blind` to `rollout_view.project` (which still hides them for a caller that does: `check: {hidden_until_labelled: true}` and the blind stop reasons, with the forward outcomes). `media` is `{available: true, dataset, episode_index, viewer, videos: [{camera, url}]}` with file-service URLs, or `{available: false, reason}` (`no_demo`, `no_episode_id`, `no_dataset`, `no_browsing_view`, `not_in_view`, `no_video`). `404` for an unknown run, `503 rollouts_unavailable` without the generator, `409 rollouts_unreadable` when it fails |
| `POST runs/{id}/stop` | person | `{command_id, confirm: "stop"}` through the command channel: `result` is `applied`, `repeated` or `refused` (`queued`, 202, when the runner has not answered within three seconds); `409 not_running`; `423` while another operation on the run is in progress |
| `POST runs/{id}/resume` | person | `{command_id, expected_seq, environment_handled, health_rechecked, challenge}`: `409 not_waiting`/`confirmations_missing`/`stale_sequence` (also for a wrong or expired challenge); `403 terminal_resume_required` for a registered standalone real run (see below) |
| `POST runs/{id}/labels` | person | the operator's blind label of an ended forward episode: `{label, revealed, card}` |
| `POST runs/{id}/scene-answer` | person | the answer to the open scene question (file protocol of `adapters.human`; request id, nonce and frames must match: `409 unsolicited`); `409 scene_answer_terminal_only` for a registered standalone real run (see below) |
| `POST runs/{id}/attach` | person | `{request_id, confirm: "attach"}`: a runner for a run whose runner is gone (`409 runner_alive`, `409 run_completed`); `arm`/`disarm` answer `501` |
| `GET runs/{id}/evidence/{eid}`, `GET runs/{id}/frames/{sha256}` | read | a scene assessment record, a captured frame (below `evidence/` only; links are never followed) |
| `GET setup-guide` | read | the ordered `SetupStep` list from the operator guide's recipes and the read-only probes (`LEVI_SETUP_RECIPES`, `LEVI_SETUP_DOC`); nothing is executed, a recipe marked `execute` is shown as `copy`, and a command is shown only while the guide still hashes as recorded |

**Who may write.** A write route refuses any Bearer credential (an agent can
never launch, stop, resume, label or answer) and needs the UI token. Every
write has a `request_id` or `command_id`: the same one again returns the
first answer, another body under a used id is `409 request_id_used`. One
operation at a time per run (`423 busy`). Writes are audited in
`$LEVI_AERI_HOME/control.jsonl` (`api_*` lines).

**Blind labels.** Until the operator labels an episode success or failure
nothing shows how the automatic system judged it or how it ended: the card's
`automatic_verdict` is `null` (`hidden_until_labelled`), the events replace
`goal_verified`, `horizon_exhausted` and `operator_stop` with
`hidden_until_labelled`, and the metrics withhold `autonomous`,
`early_termination` and `agreement.by_ended_by` (`null`, listed in
`withheld`) while any ended episode lacks a label. `discarded` and `unclear`
reveal nothing.

**`requirements` and `progress`.** The plan answer and the run snapshot carry `requirements`,
read only from the frozen plan: `task` (`instruction`, `reset_instruction`, `success_condition`),
`episodes`, `max_steps` (`forward`, `reset`), `allow_early_stop`, `reset_mode`, `policies`
(`forward` / `reset`: `checkpoint_id`, `config`; no directory is echoed) and `inference`
(`mode`: `legacy_async` or `event_pause_judge`; `physical_hold`). A key an older plan lacks is
`null`; a run without a plan has `requirements: null`. The run snapshot also carries
`progress`: the step of the forward episode being run, counted from the committed rows of its
`aeri_steps.csv`. That file is written in blocks, so `step` is a **lower bound**
(`lower_bound: true`); when it cannot be read `step` is `null` and `reason` says why
(`no_open_episode`, `runner_not_alive`, `unreadable`). Nothing is estimated. Both fields are
optional for clients: the pages leave out what an older server does not send. The AERI run has
no separate event-intelligence setting; the event mode is `termination.inference_mode`.

**`revisions` (display versions).** An operator label is written beside the journal
(`labels/operator_label.jsonl`), not into it, so adding or correcting a label leaves `seq`
where it was. The run snapshot therefore also carries
`revisions: {journal_seq, labels, manifest, visibility}`. `journal_seq` equals `seq`;
`labels` and `manifest` are short opaque digests of the identity (inode, size, modification
time) of the run's stored label files and of `manifest.json`, read from the run's own folder
without following links; `visibility` is a digest of the set of episodes whose ending the
events route shows (success or failure labelled). They carry no path and no verdict. The run
window reads the metrics again when `journal_seq`, `labels` or `manifest` changes; the event
list appends from its cursor when the journal grows and reads the window on screen again (and
replaces it) when `visibility` changes. Polling is unchanged. These versions are for display
only: a control (resume's `expected_seq` and its `challenge`) still uses the journal `seq`.
An older server sends no `revisions`; the page then follows `seq` alone.

**Settings.** `LEVI_AERI_POLICY_ROOT`: the folder of policy checkpoints that
`GET policies` lists and `POST jobs` accepts (unset: no checkpoints, a
person resets the scene). Tests: `tests/automatic/test_api_*.py`.

## Fakes (`integrations/fr3_automatic/fake.py`)

`FakeClock` (moves only when advanced), `FakeRobot` (moves only under the
fence's token; scripted 503s that latch after three, stale states that
latch after six, frozen poses, red lights, latches, lost replies, a crash
after a command was sent, a home outside its tolerance, camera stalls),
`FakePolicy` (fixed latency on the fake clock; timeouts, server errors,
NaN, wrong dimensions or epoch, early `valid_from`, failing acquire or
quiesce, a crashed server) and `FakeRecorder` (a writer thread; a failed
write surfaces at the next commit or at the seal, `.complete` only after
every write, `abort` gives `incomplete_*`). The module imports no network,
process or LEVI code.

**How the fakes differ from the real robot** (`fake.FIDELITY`): no
dynamics or stopping distance; the home always ends in tolerance unless
scripted (the real `_go_home` does not check); an e-stop is visible to the
fake, while on the real FR3 the software staleness interlock does not see
it; the latch counters imitate `Fr3Guard` only in part; health is read in
the same step (the real C3 file is written at 2 Hz); no GPU contention or
cold start; `FakeRecorder` writes no files (`RolloutRecorder` does, but its
default media sink writes no video); camera frames are counters; the scene
and goal fakes answer by script (nothing about a real model's accuracy);
session files change only at state changes, with no 2 s heartbeat during
a long wait; there is no network. **Passing these tests proves the
state-machine logic only, never behaviour on the robot.**

**Tests** (`tests/automatic/test_aeri_*.py`): the state table and the fence;
the fakes; the C5 mapping table and the C2 gate truthfulness; the arbiter;
the orchestrator on the fault list of the design (wrong success, unknown,
judge timeout or offline, flapping events, a late forward chunk in the reset
phase, a crashed policy server, camera stalls, no policy resources, a reset
at its horizon, a failed home, e-stop or FR3 fault, recorder write and seal
failures, restarts at every stage of every transaction and under SIGKILL,
a double resume), and 150 seeded random runs with crashes and resumes.

**End to end** (`test_aeri_e2e.py`, the whole fake world of
`aeri_world.py`: orchestrator, recorder layer, manifest, session files, an
Initial State Contract): N rounds of forward -> home -> scene -> reset ->
next, every rollout read back with `levi.live.criteria`; a seeded run
writes the same bytes twice (journal, rollouts, manifest, session files,
with the wall clock and the process identity taken out) and another seed
other bytes; the orchestrator dies at every stage of every transaction of
a two-round run (every site counted) and a new one takes over: always
`FAULT_LOCKED` (or `COMPLETED`), nothing replayed, every home sent once,
the disk agreeing with the journal, both session files `fault`, and on
every ninth site an operator's resume finishes the run without reusing a
folder; a child process is SIGKILLed at each stage of the seal and just
before and after `.complete`. The fault list (the 12 rows a fake can
test: wrong success, unknown, judge timeout, flapping events, a late
forward chunk in a reset, a crashed policy server, camera stall, no policy
resources, a reset at its horizon, a full disk, a restart, a double
resume) asserts for each row the final state, the recorded degradation and
that no motion ran or was even tried without a token.

**Live compatibility** (`test_aeri_live_compat.py`): the rollouts and
session files of a fake AERI run are taken in by the real live service (its
controller and worker in `once` mode, against the fake model server): the
forward episodes are labelled, the reset folder excluded with
`watch.exclude` is not (without the exclusion it becomes a dataset of its
own, which is why it should be excluded). Nothing in `levi/live` or its
tests is changed.

**Not yet:** `atomic_skill_sequence` and `scripted_safe_reset`. The explicit
FR3 software bridge and page are implemented; supervised hardware acceptance
remains pending.


## Evaluation policy discovery (`levi/automatic/policies.py`)

`discover(policy_root)` lists the checkpoint directories under a policy root
(on the maintainer's machine `openpi/checkpoints`) so a launch page can offer
"which policy to deploy" and "which reset policy, if any". It is read only: it
lists directories and reads a few small metadata files, and it never imports
openpi, loads weights, recomputes a hash, opens a port or follows a symbolic
link. `discover_report` also returns what was skipped, whether the entry cap
cut the list, and root-level problems; `select(entries, role)` keeps the
deployable entries of one role.

| Field | Where it comes from |
| --- | --- |
| `kind`, `deployable`, `is_jax` | A deployable JAX directory has `params/`, an `assets/` directory (where openpi's loader reads) and `norm_stats.json` (at the top, or in `assets/`, directly or one level down); a missing piece is named in `problems` (`assets:missing`, `norm_stats.json:<reason>`). `actor/` means a PyTorch source (listed, not deployable); anything else is `unknown` with `layout_not_recognised`. |
| `config`, `config_source` | `VERSION.json` `config`, else the `--policy.config` in `README_DEPLOY.md`, else a recipe (`DEFAULT_RECIPE`, or the `recipe=` argument), else `none`. The README's training-machine config name is kept apart as `training_config_name` and never used to serve. |
| `role`, `role_source` | Only an explicit statement gives `reset`: `VERSION.json` `policy_role` or `role` equal to `reset` after trimming and case folding, or the recipe. `forward` comes from the same explicit statements or, by convention (`convention:config`), from a config in the known forward family. Anything reset-like (`reset`, `recovery`, `recover`, `return`, `home` in the directory name, README title, config name, or any key or short string of `VERSION.json`), an unrecognised `policy_role`, or contradictory statements gives `unknown` (reason in `problems` or `warnings`). A `role` such as `best` is a variant, not a role statement. `select(entries, "forward")` never returns `unknown` entries unless called with `include_unknown=True`. |
| `variant`, `version`, `model`, `step`, `version_note`, `siblings`, `verified`, `not_verified` | `VERSION.json`, verbatim (`parallel_to` becomes `version_note`). |
| `sha256_state`, `params_hashed`, `sha256_records` | Hashes already on disk: `*.sha256` lists in the directory or at the root (attributed by the first component of their relative paths; absolute, `..` and hidden paths are ignored), and the hashes in `CONVERSION.json`. `recorded`: a list of this directory's files exists. `indirect`: only `CONVERSION.json` hashes, which belong to the PyTorch source and to the directory `norm_stats_from` (see each record's `subject`), not to `params/`. `missing`: none. `params_hashed` is true only when a list names weight files. **A page must not show `indirect` (or `recorded` with `params_hashed` false) as "verified"**; a claim in `VERSION.json` is not a hash. `covers` says what a record covers. |
| `converted`, `size_bytes` | `CONVERSION.json` present and readable; summed `lstat` sizes, capped at `MAX_FILES_PER_ENTRY` directory entries of any kind (then `size_truncated`). |

A bad `VERSION.json` or `CONVERSION.json` (not JSON, too large, not an
object, a symbolic link, a pipe) is recorded in `problems` and the directory
is still listed. Two directories with the same name after case and Unicode
folding, or with the same `(model, version, variant, step)`, are flagged on
both. Hidden entries, plain files and symbolic links in the root are listed
in `skipped` and not read. A root that is `None`, empty or contains a NUL byte gives an empty result with `root_invalid`. When `VERSION.json` and the README name different configs, `config_sources_disagree` is warned. When no entry has role `reset`, `select(entries,
"reset")` is empty and the caller offers human reset only. Roles by
convention and recipe configs are guesses about this machine, not facts about
the checkpoints; the page should show `role_source`. Tests:
`tests/automatic/test_policies.py`.

### Guided execution settings and layout answers

Guided campaigns use the existing dual-label client and support `human_assisted` resets only. A `single_reset_policy` guided plan reports `guided_reset_policy_unsupported` and cannot start; dry runs still exercise both reset strategies. The HTTP runner still refuses real modes; the explicit FR3 entry described below is separately gated by operator confirmation.

The copied command now passes the frozen forward step budget as `--max-timesteps`, the early-key setting as `--dual-early-key` or `--no-dual-early-key`, and the collected data root as `--rollout-root`. An existing flag is replaced once; duplicate flags are refused. These values remain in the saved command configuration, while the original operator-guide excerpt is retained for drift detection. Step budgets are included in the shared-settings digest. The client may let an operator change a budget at a terminal gate; such a change deviates from the frozen plan and must not be treated as the planned experiment.

Wizard job policies record `deployment.checkpoint_id`, `deployment.config`, and the discovery's `deployment.checkpoint_dir`. These identities enter the normalized plan digest. Campaign child jobs use each group's own deployment identity. Old jobs without deployment fields remain readable; a recorded identity does not prove that a server is actually serving it.

`GET /api/levi/automatic/campaigns/<id>/cards` includes `candidate_cards` for each pending episode, containing every layout card in that episode's segment. Confirmation is checked against that segment. `POST .../cards` accepts `decision: confirm | no_card | withdraw`: `confirm` requires a card; `no_card` and `withdraw` require null. An explicit `no_card` survives a restart, leaves the pending list and never enters paired analysis. Withdrawing reopens confirmation. For old clients and old logs, null without an explicit decision continues to mean withdrawal.

These guarantees are verified with synthetic files and fake I/O. They are not a real-robot acceptance result.

The guided campaign snapshot includes `live_session`, also available from
`GET /api/levi/automatic/campaigns/{id}/live-session?segment=N`. Its status is
`waiting`, `linked`, `ended`, `ambiguous`, `mismatch` or `unavailable`; a unique
match includes the existing public `session` object. Matching first requires a
completed rollout with the exact campaign, segment and arm code, then compares
root, group, task folder, run/session identity, full policy path, config, task
instruction, dual-label mode and the segment start boundary. No newest-session
fallback is used. Multiple current matches remain ambiguous. The public object
omits the private checkpoint path and sets `dataset` to null until the live
service resolves its mirror. This association is covered by synthetic I/O tests;
it has not been verified on hardware.


## Explicit FR3 execution bridge


The operator entry is `python -B -m levi.automatic.fr3_run`. It supports
`human_assisted` and `single_reset_policy` in the AERI state machine. The HTTP
runner still refuses real modes. Guided legacy commands remain a separate
human-reset workflow. No physical run of either bridge mode has been accepted.

From an online job, read `GET /api/levi/automatic/jobs/{job_id}/fr3-bridge`;
from a campaign, read `GET /api/levi/automatic/campaigns/{id}/fr3-bridge?segment=N`.
The response contains `entrypoint`, `check_command`, `execute_command_template`,
`plan_sha256`, `hardware_verified: false`, `manual_review_required: true`,
`requires_new_plan` and machine-readable `blockers`. This endpoint reads the
retained job and never executes a command. The command template has explicit
binding-file and binding-digest placeholders. Unknown jobs/segments return 404;
invalid retained jobs return 422 `job_invalid`.

If the recipe requires a new plan, create a new job under a configured job root
using the job format above, with the operator-confirmed `task.initial_state_spec`,
an absolute `recording.rollout_root`, and each discovered policy's frozen
`deployment.config` and full `deployment.checkpoint_dir`. Use a new `run_id`.
Do not edit an already frozen job or declare its draft contract confirmed on
behalf of the operator. The bridge refuses shadow mode and existing run folders.

The operator prepares a JSON binding file outside the frozen job. Required keys
are below; the additional top-level `policy_warmup_timeout_s` is optional:

| Key | Actual source |
| --- | --- |
| `schema` | `levi.aeri.fr3.binding.v1` |
| `openpi_root` | Absolute existing openpi checkout; uses its FR3 client, health guard and environment through lazy imports |
| `robot_url` | Reviewed loopback robot endpoint, `http://127.0.0.1:5000/` or `:5001/`; used only after terminal confirmation |
| `health_file` | Absolute current C3 monitor file; a fresh green guard reading is mandatory before creating the environment. The guard is built with `health_max_age_s` 10 s and `camera_timeouts` 4 (RELAXED[2026-11-17], was openpi's 3 s and 2); its other defaults are unchanged |
| `cameras` | Exactly `side` and `wrist`, distinct actual numeric serial strings |
| `safety` | Required: `min_z`, `max_xy`, `max_step_m`, `max_step_rad`, `home_pose` (six metres/radians), `home_duration_s`, `home_tolerance_mm`, `rx_range`, `ry_range`, `rz_range` (each a two-value increasing interval of at most 2π), `binarize_gripper` (explicit boolean); use reviewed site limits, not guessed values. Home duration plus the settle budget must fit the frozen home timeout. Optional positive finite `home_settle_timeout_s` (default 5 s), `settle_poll_s` (default 0.1 s, at most 1 s), and `gripper_confirm_timeout_s` (default 2 s) bound waits without changing thresholds. Optional `home_rotation_rad` (default 0.05, the former constant; positive, at most 0.1, else refused) is the rotation tolerance of the home and start-pose checks and the upper bound of the policy swap's `still_tolerance_rad`, and the swap's arm-at-home check uses it too (RELAXED[2026-11-17], was: the 0.05 constant, no key); a binding without it behaves as before. The takeover's own orientation limit (0.05 rad from its entry orientation) is not the home tolerance and stays. Optional camera frame bus keys (below): `max_frame_age_ms` (positive, at most 10000; copied into every camera's openpi `camera_kwargs`) and `camera_stale_steps` (whole number 2–100, default 3) |
| `policies` | Exactly `forward`, plus `reset` for policy reset; each is `{"host":"127.0.0.1","port": PORT}` for an already running, independently reviewed server (or, with the optional `policy_swap` below, a server this run starts itself) |
| `providers` | `{"online_url":"http://127.0.0.1:7882","file_root":"/absolute/provider-directory"}` |

**Camera frame bus** (`levi/automatic/camera_meta.py`). An openpi whose
`RobotEnv.get_observation()` returns `image_meta` (per camera `seq`,
`t_capture_ns`, `t_arrival_ns`, `age_ms`) lets AERI tell which camera frame
each step, recording and VLM request used. Without it everything behaves as
before. With it:

- the bridge passes `image_meta` through under the views `side`/`wrist`;
- the same `seq` of one camera on `camera_stale_steps` consecutive control
  steps (default 3) is only recorded: one note `camera_seq_repeat` per run of
  repeats names the camera, its `seq` and age, and the episode goes on (a
  dropped frame under CPU/GPU load is normal; maintainer decision
  2026-10-18);
- openpi's `StaleFrameError`, raised only when `max_frame_age_ms` is set (no
  AERI job sets it), ends the episode before any action is taken on that
  observation. The episode is sealed and the run waits for a person **where
  the arm stands** (no home), reason `camera_stale` (note `camera_stale`
  names the camera, its `seq` and age). The terminal asks for `y` before
  resuming;
- with `max_frame_age_ms` set, an observation without `image_meta` is refused
  (an older openpi would silently ignore the limit);
- with `max_frame_age_ms` set, the read-only startup pose gate validates
  `image_meta` before policy warm-up and again afterwards, before recording
  or any startup home. Missing or malformed metadata refuses the start even
  when startup home is enabled (an older openpi would silently ignore the
  limit). Without that setting, the old metadata-optional startup is unchanged;
- if the extra observation inside a motion step raises a stale-frame error,
  no motion POST is sent and the existing fault latch is retained; this is
  `FAULT_LOCKED`, not the control-loop `camera_stale` wait described above;
- `frames.csv` and `aeri_steps.csv` get the columns `side_seq`,
  `side_t_capture_ns`, `side_age_ms`, `wrist_seq`, `wrist_t_capture_ns`,
  `wrist_age_ms` after all old columns (empty without `image_meta`);
- the VLM (`subtask_vlm`) and the file providers encode one JPEG per
  `(view, seq)` and record `seq`/`t_capture_ns` with each frame of the
  request evidence (`image_meta` in the request record). A request sends at
  most `max_images` images; `history_frames` > 0 adds up to that many earlier
  frames per sent view from openpi's `frame_history`, within the same cap
  (local and external mode use the same code).

`t_capture_ns` is in the host's wall-clock domain and is compared only with
other `t_capture_ns`; `t_arrival_ns` and `age_ms` are monotonic. openpi now
shares one read-only array per frame (`flags.writeable` false): LEVI's AERI
paths only read or encode it.

Run the copied `--check` command in the existing openpi-capable Python environment
(with LEVI, OpenCV, NumPy and SciPy available). It reads files and validates the
binding only; it does not import the SDK, connect to devices/policies/C5, start a
service, or claim physical readiness. Save its two digests. After the operator
has reviewed the running robot/health monitor, both cameras, policy metadata,
limits and providers, fill the copied `--execute` template with those exact
digests. Each invocation requires a real terminal and the typed phrase
`execute <run_id>`. Configuration is re-read after confirmation. Neither a
configuration flag nor a previous run's journal can replace this confirmation.
The bridge does not launch robot, policy, health, or judge services, except the
policy services of an optional `policy_swap` block ("Policy switching" below).

Before creating the run journal or recorder, execution reads the bound home pose
and measured open gripper, then warms the same validated forward policy client
and rechecks the initial pose and gripper after that wait.
**Unattended run (default off).** Job `subtask.unattended: true` (`subtask_loop` only; RELAXED[2026-11-19], user: "不要involve很多human effort在auto模式里"): the inventory is taken as the VLM read it and every round is released, without terminal D's `y` or Enter; `subtask_inventory_confirmed` and `subtask_round_released` say `by: unattended`. Stops, waits (WAIT_HUMAN) and fault locks are unchanged. The step-5 page's form field `unattended` writes the key, only for a profile with the `auto_grasp` capability. Off, it stays out of the plan digest.

**Candidate opt-in startup home (software only).** Job `subtask.start_home: true`
is supported only with `reset.strategy: subtask_loop`; other strategies reject
the setting. Omitted, null and false preserve existing plan hashes and the
ordinary read-only startup refusal. The enabled setting is frozen in the plan;
the FR3 entry rejects a config/plan mismatch before taking the robot lock. The
binding still authorizes the same frozen plan and safety limits; no binding-only
flag can enable this path. Job schema minor 2 adds the optional field.

A readable off-home pose may enter PREFLIGHT, but cannot advance without a fresh
terminal confirmation: `o` after handling any held object safely, `p` after
checking the entire return path, then `h` acknowledging the gripper will open
and authorizing this home. Each prompt clears stale keys; Enter and resume's
`y` do not confirm. The terminal, installed signal handlers, stop probe and a
successful live heartbeat must be ready first; a timeout is not readiness.
The command checks its id and expected journal sequence before any token. A
PREFLIGHT-to-PREFLIGHT non-idempotent transaction is prepared before motion,
uses no episode/result/rollout, and calls only `home_under_closed_gate` with a
startup token revoked on exit. During the startup lifecycle, stop registration permanently flags its stop
probe and revokes the token, including during the home. Successful independent
release, or finding the arm already home without startup motion, ends this
lifecycle without clearing a cancelled startup flag. Later rounds retain their
existing stop/resume and recovery behavior; any episode history marks startup
finished on recovery. Health and pose reads happen outside the stop registry
lock, followed by a check against the original stop generation.

Only an atomically claimed OPEN-to-CLOSED gate belongs to this request. On
success the same home closure remains closed; a separate `release_round`
confirmation consumes it once using its generation/time and unchanged stop
generation, with fresh pose, stop, latch and health checks. Changed closure,
stop, resume or recovery cannot refresh this permission. A proven zero-send
refusal enters WAIT_HUMAN with admission closed; this candidate requires ending
the run, manual handling and a new run, and offers no same-run retry/resume.
Partial/unknown delivery or a crash after prepare/execute/ack locks the run;
recovery never replays startup home, even after a generic resume. No fault latch
is cleared, no red-health home is allowed, and no low-pose recovery policy is
added. This candidate has only static review until tests and separately approved
real deployment/robot acceptance are completed.

`Robot.start_pose()` also returns read-only diagnostics from that same observation:
`target_pose`, `measured_pose`, `error_mm`, `rotation_rad`, `gripper`, the three
thresholds (`tolerance_mm`, `rotation_tol_rad`, `gripper_min`), `unmet` and
`unreadable_reason`. Unavailable/non-finite diagnostic values are null; the
existing acceptance thresholds and `ok` decision are unchanged. Startup refusal
happens before a journal/session is created and consumes no run ID. Its message
states that no motion was sent and that homing opens the gripper: a person must
first handle any held object safely and check the return path. No automatic
home or latch clearing is introduced. Home settling checks stop, latch, health
and the current unexpired home token before returning success, even when the
same observation is already within all pose and gripper thresholds.

Optional top-level `policy_warmup_timeout_s` is a positive finite number of seconds
(default 30); booleans, zero and non-finite values are refused. Warm-up actions
are discarded and no motion is sent. A failure or timeout closes the environment
without using the run id. The outstanding query keeps its slot until it actually
ends: timeout is neither backend cancellation nor permission to retry or infer
with another role. This bridge checks frozen deployment identity; it does not
own or start the existing policy server.

With `policy_swap` the forward service is one this run started, and its start-up
warm-up is the switcher's: the service is queried once, before any session
exists, and the switcher also checks the actions, the motion count and the
motion fence. A refusal there is a start refusal like the one above (the unit
is stopped, the run id stays unused). `policy_warmup_timeout_s` does not apply
and the binding is refused when both are given; use `policy_swap.warmup_timeout_s`.

Initial and final home checks retain the bound position tolerance, 0.05 rad
rotation tolerance and normalized measured gripper threshold >= 0.9; non-finite
or out-of-range measured values are refused. Observed and resolved home poses
must contain six or seven finite components, checked individually before
aggregation; the JSON home-pose binding remains six components. After the last
home command,
read-only polling stops at the settle budget, stop request or red health.
A queued gripper reply is not delivery proof: its exact reviewed queue text
must be confirmed by stable measured position before another motion and, after
hold plus policy quiescence, before final judgement or sealing. Confirmation
never sends motion; unknown delivery locks closure and its original reply and
measured values reach the journal and terminal. A retained target already on
the target side requires measured movement before confirmation. Fault output
includes the reason, recent note details and journal path. The confirmation budget remains 2 s by default. A stable target sample confirms whenever it was taken, also when its read finishes after the deadline (RELAXED[2026-11-17], was: refused after the deadline). Stop, latch, red health and invalid readings take precedence, including at the deadline. When the budget ends without a steady sample and the last reading is already on the target side (at least 0.9 for open, below 0.9 for closed) the confirmation passes with a `gripper_confirm_unsteady` note and no further poll (RELAXED[2026-11-17], was: locked); it still fails, and locks, when the gripper never reached the target side, or when a retained target has not moved off the opposite side.
Action guard refusals keep the original, reviewed-normalized and clamped vectors, changed component indices (zero-based), and the client's clamp notes in `action_guard_detail_NNNN` journal notes. Concatenate those ordered chunks for the JSON diagnostic. At most eight chunks of 240 characters and one refusal note bypass the ordinary episode note budget through a finite allowlist. Diagnostic inputs are bounded before serialization; oversized or non-JSON inputs produce an explicit JSON omission summary instead of a full diagnostic. `action_guard_refused` carries the refusal reason. A diagnostic serialization failure records an unavailable marker and still refuses. A refusal of a policy step before anything is sent does not lock motion (RELAXED[2026-11-17], was: latched and `FAULT_LOCKED`): `step` returns `no` with the notes (`action_guard_refused`), and the episode ends with the stop reason `action_refused`: the arm is held where it is and is **not** homed (a home's first step opens the gripper, which would drop a held object, and a refusal that repeats would otherwise home and start the next episode for ever), and the run waits in `WAIT_HUMAN` for a person, as after frozen cameras. This holds in every reset strategy; other refused steps (stop, token, admission) keep `policy_error`. Because the arm was not homed (a person may have moved it), a resume after this wait, and after the frozen-camera wait, first verifies the start pose read-only (`start_pose_checked`; a refusal waits again as `home_pose_not_reached`), also after a restart (the journal's last wait says so). A policy step whose clamp only moved position or rotation by a little (each of x, y, z by at most 0.005 m and each rotation by at most 0.05 rad) and produced only workspace notes (z floor, xy limit, rx/ry/rz range) is sent clamped, with an `action_clamped` journal note (RELAXED[2026-11-17], was: refused); differences of at most 1e-6 are float rounding and count as unchanged. A `STEP` or `ROT` note, an unknown note, a larger move or any change of the gripper component is still refused, and home and takeover steps keep the exact-target rule. The gripper value the policy emits may lie in [-0.05, 1.05] (RELAXED[2026-11-17], was: exactly [0, 1]). With `binarize_gripper` true the binarized 0/1 is what is sent; with it false the original value is sent unchanged and the env clips it to [0, 1] (openpi `fr3_env.py`, `np.clip(action[6], 0, 1)`). A measured gripper opening within [-0.02, 1.02] is clipped to [0, 1] before every comparison (queued-reply confirmation, home and start-pose verification, the takeover's observation, the measurement proof); NaN, inf and anything beyond stay invalid and lock or refuse as before (RELAXED[2026-11-17], was: exactly [0, 1]).
Journal notes keep their existing 300-character limit. A forward policy query
that raises a real `policy_error` before the first executed action is asked once
more (note `chunk_retry_first`; RELAXED[2026-11-17], was: the first one ended the
episode). A second one holds and quiesces, then enters `FAULT_LOCKED` without
homing or further retry.
A concurrent operator stop keeps the existing human-review path; normal
judgement failures, unknown visual outcomes and errors after executed actions
retain their existing handling.

For forward goal judgement, the existing C5 endpoint and online client must be
available. The adapter submits actual recorded frames plus a fresh terminal
observation after quiescence; operator outcome labels are not model inputs.
Policy metadata must exactly match the frozen serving config and full resolved
checkpoint directory for every role before any robot environment is created.

For `scene_check: provider`, connect a real external provider to `file_root`:

1. The provider maintains `READY.json`: schema `levi.aeri.provider_ready.v1`,
   `contract_id`, string `contract_version`, `capabilities` (`scene`; for policy
   reset also `events` and `reset_judgement`), and integer `updated_wall_ns`.
   Refresh before ten seconds elapse. Missing/stale/mismatched readiness is refused.
2. Watch `<kind>/requests/<sha256(request_id)>.json`, where kind is `scene` or
   `reset_judgement`. Each `levi.aeri.provider_request.v1` envelope contains the
   exact AERI `request`, local `clock_domain`/`observed_ns`, kept current JPEG
   `frames`, `evidence_root`, and required/optional contract predicates. Read
   those actual evidence files and assess that request, rather than a prior scene.
3. Atomically write a fresh AERI `levi.aeri.scene.v1` or
   `levi.aeri.judgement.v1` response into `<kind>/responses/<same hash>.json`.
   Follow the contracts above: matching run/request/episode/role/contract, clock
   domain, observed step/time, predicates, and retained evidence references.
   Unavailable or unclear assessments must say so. The orchestrator validates
   replies; no response is manufactured by this bridge. Prewritten responses,
   symlinks and invalid/stale replies cannot establish readiness.
4. The event provider reads `events/<sha256(episode_id)>/request.json` with
   run/episode/role/clock identity, then writes unique `event-*.json` AERI event
   proposals there. Respect `<kind>/cancelled/` notices. Events only propose
   termination; the independent final/reset judge still must verify the result.

The repository supplies this transport, not an external scene/reset model
process. Without that real provider, policy-reset execution is blocked; copying
an example readiness file does not implement a provider. For human reset,
`scene_check: operator_attested` instead uses captured questions under
`<rollout_root>/.aeri/runs/<run_id>/scene/questions/`. In a second terminal the
operator reads each question and its current frames, then answers with
`python -B -m levi.automatic.fr3_run --scene-question <question.json> --predicates
'{"required_predicate":true}'` using the actual contract's predicate names.
An uncertain predicate stays null. A `WAIT_HUMAN` terminal prompt resumes only
when the operator explicitly types `resume` after handling the scene.

Acknowledged steps alone commit video/CSV media. Homing uses the existing guarded
Cartesian `_go_home` path, checks the final pose and open gripper, and cannot call
joint reset. Every motion HTTP call checks the current fence and stop request.
A health fault, failed home or unknown acknowledgement locks motion without
retrying it. SIGINT/SIGTERM cease new commands and stop the orchestrator; this is
not a hardware emergency-stop replacement. Fake-I/O tests cover both reset
modes, reset failure, metadata mismatch, stop/fault fences, uncertain ack,
provider freshness and no-connection `--check`. Camera codecs, server timing,
physical stop behaviour and reset reliability remain for supervised acceptance.


The binding freezes the rotation ranges and gripper normalization as well as the
position limits. `--check` refuses a home rotation outside those ranges. Only the
explicitly reviewed binary gripper normalization may change an action; any other
silent clamp is refused. Tests evaluate the deployed client's three pure clamp
functions from its AST when `LEVI_TEST_FR3_CLIENT_SOURCE` names that source file;
they never import its hardware modules.

Before any SDK import or connection, execution holds the host's single physical
arm lock `/tmp/levi-aeri-fr3-arm.lock` across all run ids, rollout roots, worktrees
and both ports 5000/5001. The file is intentionally retained; closing its file
descriptor releases the kernel lock. This coordinates bridge processes only.
The operator must independently confirm that legacy clients and external robot
controllers are stopped; the lock cannot govern those processes.

Every motion HTTP response must be a known route-specific acknowledgement
(`Clear`, `Moved`, `Opened`, `Closed`, `Moved Gripper`, or an explicit successful
JSON response). A negative, empty, or unknown response immediately prevents the
next route and locks uncertain delivery, without replay. The nested step result
must also match the acknowledged pose and any sent gripper command. A gripper
`None` is accepted only when no new gripper command was sent.

Scene and reset-goal replies now cite only frames durably retained by their own
request ticket: exact reference, SHA256 and captured observation time. Every
read required predicate needs current frame evidence. All cited frames must
still exist with the same hash. Encoding/storage failure, old references,
missing predicate evidence, or altered files yield an unavailable result. The
reset-goal reply must also match the exact confirmed initial-state contract id
and version, report its complete required and optional predicate list, and keep
those required/optional flags unchanged. Optional false or unknown values do
not decide reset success. A generic forward-goal spec or a shortened reset
checklist is unavailable. Such reset replies cannot contribute judgement IDs or
start forward execution: this run waits for a person. A separate post-reset
scene check may still record `goal_verification: verified` and
`task_outcome: success` when it observes the initial state restored; those fields
retain that scene observation, not acceptance of the reset reply or completion
of the run. The transport does not infer model truth; the scene/reset model
worker must be explicitly configured and matched to the approved specification.
An event producer is separate; file transport alone does not make a hardware run ready.
Events beyond 1000 consumed files remain readable. Media shutdown attempts every
writer/file before reporting the first error. `--scene-question` cannot be mixed
with `--check`, `--execute`, job or binding options, so `--check` stays read-only.

### Policy switching (optional `policy_swap`)

A forward and a reset policy server at the reviewed memory fraction `.22`
need about 15 GB together, and the awake vision model of the live service
about 24 GB, which exceeds one 32 GB GPU. With `single_reset_policy` the
binding may therefore declare an optional `policy_swap` block. The run then
keeps at most one policy service running: it starts the forward service
itself and, inside the move into `FORWARD_ACTIVE` or `RESET_ACTIVE`, stops the
running service and starts the other one. The vision model is not touched.
A binding without the key keeps the contract above unchanged: the same
accepted keys, the same `--check` output and both servers already running.

Every field is required; none has a default (the values below are examples,
not measured or approved settings):

```json
"policy_swap": {
  "schema": "levi.aeri.fr3.policy_swap.v1",
  "services": {
    "forward": {"unit": "levi-aeri-policy-forward",
                "argv": ["/abs/openpi/.venv/bin/python", "scripts/serve_policy.py", "--port", "8000",
                         "policy:checkpoint", "--policy.config", "<frozen config>",
                         "--policy.dir", "<frozen absolute checkpoint_dir>"],
                "working_directory": "/abs/openpi", "mem_fraction": 0.22},
    "reset": {"unit": "levi-aeri-policy-reset", "argv": ["..."],
              "working_directory": "/abs/openpi", "mem_fraction": 0.22}
  },
  "vision_mem_fraction": 0.74, "max_total_fraction": 0.98, "gpu_margin_mib": 1024,
  "stop_timeout_s": 60, "start_timeout_s": 300, "handshake_timeout_s": 30,
  "warmup_timeout_s": 120, "start_retries": 1,
  "still_window_ms": 500, "still_tolerance_mm": 1.0, "still_tolerance_rad": 0.01
}
```

`--check` validates the block from files only: unit names start with
`levi-aeri-policy-` and differ; `argv[0]` is an absolute executable;
`working_directory` exists; the argv passes `--port` of that role's endpoint,
the role's frozen `deployment.config` and its absolute `checkpoint_dir`, and
contains no `$`, `%` or control characters (systemd expands nothing);
`mem_fraction + vision_mem_fraction <= max_total_fraction <= 1` for each role;
`start_retries` is 0 or 1; the stillness tolerances are within the home
tolerance. Its output then has one more key, `policy_swap`, with the units,
ports, memory fractions and timeouts. It runs no `systemctl`, `systemd-run`
or `nvidia-smi` and connects to nothing.

One switch, in order (`levi/automatic/fr3_policy_swap.py`):

1. No motion token exists (the transaction revoked it; the episode's token is
   issued only after the switch); the bridge stops issuing new pose commands
   (this sends nothing to the robot); the arm is at the reviewed home pose and
   still across `still_window_ms`. Otherwise the switch is refused before any
   service is touched.
2. `prepared` is written to `<rollout_root>/.aeri/policy-swap/<run_id>.jsonl`.
3. `systemctl --user stop` of the old unit; the run waits until the unit is
   inactive, nothing listens on its port, its processes (read from
   `/proc/*/cgroup` beforehand) are gone, and `nvidia-smi --query-compute-apps`
   lists none of them. Only the binding's own units are stopped; no process is
   signalled by PID.
4. `nvidia-smi --query-gpu=memory.total,memory.free`: free memory must cover
   `mem_fraction * total + gpu_margin_mib`.
5. `systemd-run --user --unit=<unit> --collect --property=KillMode=control-group
   --property=TimeoutStopSec=<stop timeout> --working-directory=<dir>
   --setenv=XLA_PYTHON_CLIENT_MEM_FRACTION=<fraction> -- <argv>`; a start that
   definitely failed is retried at most `start_retries` times.
6. Passive readiness from `/proc` only: the unit is active and every listener
   on the port is in the unit's cgroup and runs the frozen config and
   checkpoint. Only then is the client built (the openpi client connects in
   its constructor) and the metadata, identity and client contract checked.
7. One warm-up inference on the current observation, its actions dropped: a
   cold JAX server compiles on its first query, which is longer than the
   default 500 ms chunk timeout.
8. No motion step was counted and the arm did not move; `committed`.

A refusal, timeout, operator stop or any uncertainty stops the unit the
switch started, records whether the service state is known, and moves the
run to `FAULT_LOCKED` (`policy_error`, note `policy_switch_fault`); the
switcher refuses every later switch in this process. Nothing retries motion.
At the end of the run the units this run started are stopped and the release
confirmed. A leftover unit or a held port at startup is refused with the
`systemctl --user stop` command for the operator; the run does not stop it.
A switch log whose transaction never ended (crash, power loss), with a torn
line, or whose last service state is not `none` is listed before the next
`--execute` in the same rollout root, and the confirmation phrase becomes
`execute <run_id> after policy switch check`; those logs are then marked as
acknowledged. A start refused before any arm I/O keeps the run id usable.

The scene is judged before a switch and not judged again after it; the switch
checks that the arm did not move, not that nobody moved an object. The live
service treats processes listening on `[gpu] policy_ports` as policies: add
the reset port there when it differs from the forward port. A unit started by
`systemd-run --user` has the user manager's environment, not the terminal's:
name an absolute interpreter (not `uv run`). Fake-I/O tests cover the switch
order, at most one policy listener at every unit call, no token during a
switch, idempotence, unreleased ports and GPU memory, budget, foreign
listeners, wrong command lines and metadata, retries, timeouts, stops,
interrupted switches and the unchanged contract without the key. Switch
times, memory use and the units themselves have not run on this machine.

## Bounded reset with final verification

`reset.horizon_completion: wait_human` remains the default. Reaching the reset
step limit still records `stop_reason: horizon_exhausted`; it is never success
proof. An operator may approve a **new plan** with
`reset.horizon_completion: verify_final` for an enabled `single_reset_policy`,
a confirmed Initial State Contract, provider scene checks and
`termination.allow_early_stop: false`. The option and all stability parameters
enter the plan digest: approval of the previous plan cannot launch this plan.
The existing runner still refuses real hardware; use the reviewed FR3 bridge
recipe, its connection-free `--check`, then a separately supervised `--execute`.

This mode requires an explicit `reset.settle` block containing all six fields:
`sample_interval_ns`, `stable_window_ns`, `max_wait_ns`,
`position_tolerance_m`, `rotation_tolerance_rad`, and `gripper_tolerance`.
Times must be positive and satisfy interval <= window <= maximum wait; the
budget allows at most 1000 observations. Tolerances must be finite and positive;
the gripper tolerance uses the measured normalized 0..1 opening. There are no
default physical thresholds. The operator must freeze them in a new approved
plan after reviewing the position measurement capability. Synthetic values in
tests are not recommended physical settings; these thresholds and observation
sources await supervised acceptance in HA-23.

After the natural step limit, the policy must quiesce successfully, then fresh
observations must span a continuous stable window. Every pair in that window
must satisfy the frozen XYZ distance, wrapped Euler-angle distance and measured
gripper opening tolerances. At least two observations must have strictly
increasing timestamps in the current host clock domain, captured during their
read. `pose[6]` is the SDK's gripper **command**, so it cannot prove stability:
`robot_state.gripper_position` is required separately, with provenance from an
explicit `gripper_pos` field in this observation's existing `getstate` response.
The bridge retains the read generation and host timestamps, and compares the
SDK's value with that response. A missing field followed by the SDK's fallback
zero has no proof; an explicitly measured zero can be valid. No extra device
read is added. Missing, nonfinite,
stale or out-of-order measurements do not grant continuation. This checks
observed Cartesian/gripper stability and absence of new policy commands; it
makes no claim about joint stability, velocity or mechanical safety.

Only the complete chain may continue: bounded stable observations retained with
plan parameters and timestamps; an actual `reset_final` judgement confirming
the exact complete Initial State Contract with current frame evidence; an
independent `post_reset` scene reporting ready; successful recording seal and
home; and the existing `VERIFY_INITIAL` scene reporting ready again. Final
proof is retained separately from scene proof. Both ready scene gates must
retain their assessment record and every cited frame: write refusal, an I/O
failure, missing or changed frame content, or unsaved frames blocks forward.
The post-home initial-state check enforces this again after operator resume;
other reset modes retain their existing evidence-note behavior. The model deadlines remain
unchanged (3 seconds active judgement, 5 seconds final/scene). Stop and fault are
checked before and after sampling and blocking judgements; policy errors,
timeouts, unknown answers, missing proof, contract violations and seal/home
failures keep the human or fault path. The raw horizon arbitration rule remains
unchanged.

The offline regression uses the real host clock, FileEvents with **no event
files**, file providers, model worker, OnlineVerifier and journal, with SDK I/O
and model responses injected. It validates software gates, not model accuracy
or physical readiness. A real worker must be configured and identity-matched;
the file transport alone is insufficient. Actual hardware execution still
requires the operator's fresh terminal confirmation and supervised acceptance.

## Standalone operator script and shared tracking

`python scripts/aeri.py check --config JOB --binding BINDING` uses the same
read-only FR3 check as `python -m levi.automatic.fr3_run --check`.
`execute` forwards to its existing operator-terminal confirmation and reviewed
`--expect-plan` / `--expect-binding` checks. `plan`, `runs`, `stop`, `resume`,
and other commands use `levi automatic` directly; there is one execution and
command core. This script does not deploy models or start services.

An operator-authorized standalone run registers in `LEVI_AERI_HOME` with
`origin: operator_terminal`, its actual execution mode, immutable input hashes,
canonical recording location, journal header, retained plan and process identity.
The existing page and CLI read the same authenticated registration and journal.
Closing the page does not own or stop the runner; reconnecting reads its current
state. Stop and scene answers use the existing command inbox, sequence
checks, human confirmations and idempotency. Resume of such a run is not
available over HTTP: `POST runs/{id}/resume` answers `403
terminal_resume_required` (before the challenge, the command file or the journal
is touched; the run stays in `WAIT_HUMAN`, and the snapshot carries
`resume_terminal_only: true`, on which the page shows the instruction instead of
the resume form). It is resumed at the terminal: type `resume` at the
`scripts/aeri.py` process (the driver rechecks `robot.health()` itself). The
`levi automatic resume` command is not offered for it, because it confirms only
with typed words and does not recheck `robot.health()` (issue L2-SCRIPT-CLIRESUME).
Its scene questions are not answered over HTTP either (decision UI-2): `POST
runs/{id}/scene-answer` answers `409 scene_answer_terminal_only` before any
answer file is written, and the snapshot carries `scene_answer_terminal_only:
true`, on which the page shows the question without an answer form. They are
answered with `y`/`n`/`u` at the terminal.
The rule keys on the
authenticated registration (`backend: standalone`, `origin: operator_terminal`),
not on names or paths; dry runs and HTTP-launched runs resume as before. Real replay/attach remains refused;
a fault still requires the existing human review. HTTP real launch stays refused.

CPU SDK mocks validate this wiring, not hardware readiness or exclusive model
activation. Forward/VLM/reset model handoff still depends on the reviewed
Performance Architecture integration. Freeze the success judgement provider
specification and physical binding before any real execution; the ordinary
wizard alone does not establish those facts.

A damaged or incomplete on-disk journal cannot resume. Both the shared control pump and terminal resume recheck it against the active writer; corruption locks that writer and leaves stop available. Legacy unsigned dry-run lookup requires a retained plan and matching valid journal header. New dry launches sign their frozen plan under the existing core key, so a genuine starting run remains visible before its first header exists.

## Operator terminal for real runs (`levi/automatic/console.py`)

One terminal runs a whole real session: `python scripts/aeri.py execute ...`
(the `fr3_run --execute` path) with stdin and stdout on a terminal. It prints a
start summary, then asks for the usual `execute <run id>` phrase; Ctrl+C or
end-of-input there cancels before anything connects (exit code 130). From then
on every prompt is one line: `[Round 2/5] The arm is home. Reset the
environment, then press [Enter] (q ends)` (the round, what just happened, what
to do now). The line comes from one table of states and committed reasons
(`STATUS`, `WAIT_REASONS`), so the reasons of the home-verification branch
(`robot_home_reached`, `robot_homed`, a run that completes right after a
single segment, `scene_reset_required` in a multi-segment run) and any new one
are a row, not new logic. In the mode without a reset policy a round needs one
Enter and one `y`: reset the environment, press Enter (the evidence frames are
taken after it), answer the scene question.

| Key | Where | Effect |
| --- | --- | --- |
| `Enter` | reset prompt | The environment is reset; the evidence frames are taken now. A journal note `operator_reset_confirmed` (operator authority, names the round's episode) records it, because `y` goes straight to the next round and no `WAIT_HUMAN` remains to say a person reset the scene. |
| `Enter` | `WAIT_HUMAN` | Resume, after a fresh health check; a red monitor never resumes (the line says why and the run keeps waiting). For the reasons `operator_stop`, `contract_violation_limit`, `policy_error` and `action_refused` one `Enter` is not enough, see the next row. |
| `Enter`, then `y` | `WAIT_HUMAN` for `operator_stop`, `contract_violation_limit`, `policy_error`, `action_refused` | The first `Enter` empties the keyboard buffer (`keys.flush()`), then the line says to confirm. Only `y` confirms (`Enter` and any other key are ignored; `n` cancels and the run keeps waiting, `q` ends). So a double press, or an `y` typed together with the `Enter`, does not resume. The confirmed resume is the normal one (`resume_checked`, then `PREFLIGHT`). Other wait reasons keep the single key. |
| `y` `n` `u` | scene question | The condition holds / does not hold / cannot be told, one key per required condition, `b` goes back. `Enter` never answers it. `y` releases the next round, `n` or `u` ends in `WAIT_HUMAN` (reset, then `Enter`). Only these keys answer it (decision UI-2): the page shows the question and its frames, but an answer sent there is moved away, noted `scene_answer_page_ignored` and never releases motion, and the terminal says so. This holds for the first round's `initial_state` question too. |
| `s` `f` `d` | while a forward round runs (`FORWARD_ACTIVE`) | The operator's verdict on the round under way: success, failure or discard. It ends **this round only** early, the run goes on with the next one (see "Ending a round early with a verdict" below). Always on; keys typed before the round, other keys and keys typed while homing, resetting or waiting do nothing. |
| `s` `f` `u` `d` | reset prompt, `WAIT_HUMAN` | Only with `LEVI_AERI_CONSOLE_LABELS=1`: the optional operator label of the round that just ended (success, failure, unclear, discarded), written before `Enter`. |
| `q` | prompts | End the run (a stop, not a fault). |
| Ctrl+C | anywhere | The entry holds the arm and registers the stop; no further motion command is sent. The console prints one line and writes an `operator_interrupt` note (signal, where the person was, state, round); the exit status is 128 + the signal number. At a prompt the run ends in `WAIT_HUMAN` or `COMPLETED` (`operator_stop`). While the policy runs, the motion refused under the stop flag locks the run with `safety_stop` today (the screen says the lock came from Ctrl+C); a locked run needs a new run id. |

What `Enter` declares (for the three reasons above, `Enter` then `y`): on a real run the key at `WAIT_HUMAN` always calls the
resume with `environment_handled=True` and `health_rechecked=True`, so pressing
it states that the scene has been put back; the person at the robot answers for
that statement and AERI does not verify it. The resume still goes through
`PREFLIGHT`, which rechecks the health monitor and the latches and refuses to
start motion when either fails (the run returns to `WAIT_HUMAN`
`preflight_failed`, or locks with `safety_stop` if the robot is latched; the
journal keeps the resume and the refusal), but `PREFLIGHT` does not check that
the scene was really reset. The same holds for the `Enter` at the reset prompt:
the evidence frames and the scene question that follow are the check of the
scene, and `y` is the person's answer.

**Ending a round early with a verdict** (L2-AERI-OPERATOR-EARLY-STOP, as the
old evaluation client's `s`/`f`/`d`). While a forward round runs the console
reads single keys (cbreak, `os.read` on the descriptor, a non-blocking
`select` every 50 ms from the entry's heartbeat). When the round starts
(`FORWARD_ACTIVE` committed) the keys typed before it are flushed and a line
says which keys count; when the run leaves `FORWARD_ACTIVE` the terminal leaves
cbreak and the keys are flushed again, so a key typed while the arm homes, a
reset runs or the run waits never ends a round. `s`, `f` or `d` calls
`Orchestrator.episode_verdict` (label `success`, `failure` or `discard`, source
`terminal`); it only registers, like a stop. At its next step the loop, after
the stop check and the latch and health check (both keep their priority), ends
the round with the stop reason `operator_verdict` through the ordinary
`FORWARD_STOPPING` hold, quiesce, seal and home: no new motion permission and no
skipped check. The run then goes on to the next round as after an early stop by
the judge; it does not enter `WAIT_HUMAN` or `COMPLETED`. A stop still ends the
whole run and wins over a pending verdict (`stop_pending`, or the verdict is
dropped with a note `operator_verdict_dropped`); a key that comes after the
round's last step is dropped the same way. One verdict per round; event-pause
runs (`event_pause_judge`) take none (`not_supported`).

The verdict is kept apart from the model's judgement. The journal gets a note
`operator_verdict` whose detail is JSON: `label`, `source`, `episode_id`, `step`
and `frame_index` (the control step and the last recorded frame when the key
came), `taken_step`, `wall_ns`, `command_id`. The episode result keeps the run's
own verdict (`label_kind: autonomous_verdict`, the final judgement still runs)
with `stop_reason: operator_verdict`. Once the result is committed the verdict
also becomes the operator's label of the round (`labels/operator_label.jsonl`:
`success`, `failure`, or `discarded` for `d`); a discarded round has no truth
and is left out of every rate, and the metrics report lists the verdicts with
`excluded: true` for a discard (`operator_verdicts`). A discarded round does
not count towards the run's number of rounds and one more round replaces it
(user decision 2026-10-16); a verdict before the first step ends a round that never
ran; it is not counted and the run goes on; it takes no operator label (note
`operator_verdict_not_labelled`); it is also left out of the autonomous rate, the
agreement and the truth. The replacements are capped by `max_discarded_rounds`
(run configuration, default: the run's number of rounds; the job file does not
set it yet, and the default leaves the plan digest unchanged). A discard is
never a truth and never in any denominator; beyond the cap a discarded round is
only not replaced: it uses up one of the run's rounds, a note
`discard_limit_reached` says "not replaced (limit X); the run ends with fewer
valid rounds", the run ends as usual with fewer than N valid rounds, and the
metrics report gives the number as `discarded_beyond_limit`. A runner killed or
crashed during a round can leave the terminal in cbreak (keys not echoed, no
line editing): run `stty sane` in it. In the dual-label comparison
`operator_verdict` counts with `operator_stop` (a person ended the round). The
page shows the note and the stop reason but cannot send a verdict: there is no
route for it, and the command channel refuses the kind `episode_verdict`
(`terminal_only`) for every run, as for the scene answer of decision UI-2.

Blindness: the automatic verdict and how an episode ended are not shown before
the operator's label of that episode exists. With an early stop allowed, the
round line shows neither steps nor reason until then, and it never shows
internal state names (`ROBOT_HOME`, `FINALIZE`). Without an early stop it shows
the step count and how the episode ended, as the old client did.

While an early stop is allowed, the progress line of a running round says only
`round n/N running` (no step count, which would show an early end) until the
label of that episode exists. The notes printed under a `WAIT_HUMAN` line and in
the fault summary come from a whitelist of operational codes (`DISPLAY_NOTES` in
`console.py`: robot, recorder, policy-chunk and session-file facts); judgement
notes such as `early_stop_disputed` (which carries the final judgement) stay in
the journal and on the page, and a new note code is hidden until it is listed.
The error text the policy adapter or service gave (`policy_unavailable`, for
example `websocket closed (1011)`) is a separate class (`POLICY_ERROR_NOTES`):
it is printed, with control characters (0x00-0x1f, 0x7f) replaced by spaces and
cut to 300 characters (`POLICY_ERROR_LIMIT`), in the console fault
summary, under `WAIT_HUMAN` and in the plain `print_fault` of the old typed path.

**Exit status of `scripts/aeri.py execute` / `fr3_run --execute`** (behaviour
change: a run stopped by Ctrl+C or SIGTERM used to exit with 1 like any other
unfinished run):

| Status | Meaning |
| --- | --- |
| 0 | The run ended `COMPLETED`, including a run a person stopped at a wait (`COMPLETED` `operator_stop`; there is no separate stopped state). **Exit status 0 does not mean every episode ran**: a wrong answer at a wait (not `resume`, or not `y` at the confirmation) also stops the run with 0; check whether the final reason is `operator_stop` |
| 1 | The run ended in another state (`WAIT_HUMAN`, `FAULT_LOCKED`) without a signal |
| 2 | Refused or failed before or outside the run (digest mismatch, no terminal, wrong phrase, bad job) |
| 130 | Ctrl+C or end-of-input at the `execute <run id>` phrase: cancelled before anything connected |
| 128 + n | The run was stopped safely by signal n (`130` for SIGINT, `143` for SIGTERM); stderr says `Stopped by signal n; final state S` (in the console language: `LEVI_AERI_CONSOLE_LANG`, default Chinese) |

Order of the cleanup when the run ends: the heartbeat is told to stop and the
arm is held (`emergency_hold`) first; then a `FAULT_LOCKED` run prints its
fault summary to stderr, and a failure of that print (a dead stderr, `EIO`) is
ignored; then the heartbeat is joined, the console closes, and the fence, the
orchestrator and the recorder are released, each attempted even if an earlier
one failed, and the SIGINT/SIGTERM handlers are restored. If closing the
console fails (a dead terminal), the rest is still released, a
`console_close_failed` journal note is written first if possible, then a
warning goes to stderr; when stderr is gone as well the warning is dropped.
Neither failure changes the run's state or its exit status (`0` for a
`COMPLETED` run).

**The old typed path.** Without a console (stdout or stdin not a terminal, for
example `... | tee run.log`, or `LEVI_AERI_CONSOLE=0`) a real run is refused
before anything is loaded or connected, whatever its scene check: an
`operator_attested` run's questions would otherwise be answered on the page only
(decision UI-2), and a `provider` run's scene would be released by the
provider's answer alone (L2-UI2-PROVIDER-RELEASE, decision 2026-10-15). The
path below is therefore no longer reached by a real run; its code remains and
is still tested. Its `WAIT_HUMAN` prints one
line and reads a typed line; with stdin not a terminal it returns at once. On a
terminal, stdin is flushed first (`termios.tcflush(TCIFLUSH)`), so lines typed
while the run moved (a `resume` typed ahead) do not answer the wait, and the
journal sequence of the wait is taken right then. `resume` resumes
(`resume_checked` with that sequence, then `PREFLIGHT`); any other line, an
empty line or end-of-input stops the run (`terminal-stop`: `COMPLETED`
`operator_stop`). For the reasons of `CONFIRM_REASONS` in `console.py`
(`operator_stop`, `contract_violation_limit`, `policy_error`, `action_refused`, among others) `resume` is not
enough: the line asks for a second confirmation, stdin is flushed again, and
only a line `y` (or `Y`, `CONFIRM_KEYS`) resumes; any other line, an empty line
or end-of-input stops the run. Other reasons keep the single `resume`. A run
started by `main()` is always registered, so both lines are awaited with
`select` rather than a blocking `input()`: when the page resumes the run, the
state or the journal moves on (a fault locks the run, a line is written), the
stop probe or a signal stops the robot, the wait ends without a resume from
this terminal, and a `y` typed after the journal moved on is refused as
`stale_sequence`. The flush relies on the terminal's canonical (line) mode
(ICANON): there the lines typed ahead are still in the kernel queue it empties.
A terminal without ICANON gets a warning on stderr, because Python may already
have buffered those lines; type only after the prompt then.

Settings: `LEVI_AERI_CONSOLE=0` turns the console off (the old typed path above),
`LEVI_AERI_CONSOLE_LABELS=1` enables the optional label keys,
`LEVI_AERI_CONSOLE_PRINCIPAL` names the labeller (default `operator`),
`LEVI_AERI_CONSOLE_LANG=en` switches the whole terminal to English (default
`zh`). Without a terminal there is no console. Known limit: the recorder's
`preceded_by` / `after_human_resets` metadata still read only `WAIT_HUMAN`
lines, so the `operator_reset_confirmed` notes are the record of resets
confirmed with `Enter` until the recorder reads them.

## Explicit event-pause judging (off by default)

`termination.inference_mode` defaults to `legacy_async`, preserving the existing asynchronous judgement/action loop. Explicit `event_pause_judge` and every `termination.physical_hold` condition enter the normalized plan digest; an old approval digest cannot authorize the new mode. Sampling interval, stable window, maximum wait and position/rotation/gripper tolerances must be supplied explicitly. This mode requires `confirmations: 1`, early stopping, no control group and at most 400 acknowledged executed actions per episode. `on_unknown: continue_to_horizon` applies only to the legacy mode. Unknown, timeout or unproven evidence/hold locks the new mode; it never treats uncertainty as failure and continues motion.

The coordinator uses the ORIGINAL `RuntimeOwnership` and `WorkloadBroker` role request slot, with no additional scheduler. Initial scene assessment, forward/reset inference and goal judgement share that authority. Each scene assessment reserves and durably journals its own policy epoch before a role grant; starting a policy episode allocates a strictly newer epoch, including an initial scene that requires reset. Restart reconstructs the counter from these journal entries. As soon as a candidate appears (`max_requests` caps pauses per episode in this mode, default 20 (legacy default 6); after it the policy runs on to its natural end or `max_steps` and then gets the final judgement; `min_steps`, `settle_steps` and `cooldown_steps` are ignored here, and a new candidate must be at a step later than the last judged one), no new policy request or action is issued; a rejected candidate is spent and only a newer event can pause again; old action buffers are discarded, the policy epoch advances, admission closes and a journal transaction enters `FORWARD_JUDGING` or `RESET_JUDGING`. Before VLM inference, independent frozen-condition physical hold proof and all-owned-backend idle proof are both required. Publication requires backend request stop, exit of all local request workers and a fresh complete group idle barrier. Hold and judgement evidence must be retained. An operator's stop latches the inference cycle; `resume` reopens it only when no proof failed and the request slot is confirmed released, otherwise it is refused with `intervention_latched`; a failed proof stays latched (resume is accepted, the next run faults again without motion). Evidence preparation, retained evidence, post-judge observations and policy admission share the irreversible proof latch. A concurrent operator stop cannot turn any of these failures into a recoverable stop.

The committed pause's existing `policy_quiesce` action also reuses `_quiesce` to confirm policy quiescence and the final pending gripper acknowledgement before goal judgement or recording seal. An unknown quiesce or unproven final acknowledgement aborts that prepared pause with unknown execution and locks the cycle; no goal request, seal or home is authorized. Adapter quiesce is not the native model/backend idle barrier: the original `InferenceCycle` authority still requires its independent request-stop and worker/group proofs.

**Terminal Home (software only).** A forward episode that its paused judgement ended (confirmed, or the action limit reached) now takes the edge `FORWARD_JUDGING -> FORWARD_FINALIZE` (a `policy_quiesce` that checks the final gripper acknowledgement again), then `FORWARD_FINALIZE -> ROBOT_HOME` (recorder seal; the episode result is written here from the retained paused judgement, with `robot_home: not_attempted` because the home has not run yet), then `ROBOT_HOME -> SCENE_ASSESS` (the home, run under the closed gate by `Robot.home_under_closed_gate`). No second goal request is made: legacy `_verification` is not called. Once the arm is home the journal holds the note `robot_homed` (episode, `sealed`, and, without any verdict (the verdict is only in the episode result, so it is not shown before the operator labels the episode), when the robot has an `admission_snapshot`, the gate facts `gate`, `home_only_from_ns` and this window's `home_pose_released`, `home_gripper_released`, `home_gate_rejected` (increments of the window, not the robot's running totals; `gate=unreadable` if the snapshot fails); otherwise just `gate=closed`; then `next=scene_assess`) and the committed reason `robot_home_reached`; the ordinary scene assessment then decides what follows: a ready scene starts the next episode (the resume hook reopens admission with a newer generation), a scene that needs a reset goes to the reset policy or to a person (`WAIT_HUMAN`, `scene_reset_required`), and enough episodes end the run (`COMPLETED`). A stop registered after the seal leaves the arm where it stands (`ROBOT_HOME -> WAIT_HUMAN`, `operator_stop`), whatever `home_after_operator_stop` says. A home that fails or is unknown locks the run with `home_failed`, keeps the sealed result and is never retried; the one exception is a home the robot refused before its first command, which waits (`home_not_executed`, see the resume hook below). Unknown, timed-out or unproven judgements are unchanged: `FAULT_LOCKED` (`judgement_unproven`), no seal, no home. The reset role is unchanged too: a paused reset judgement still seals into `WAIT_HUMAN` without a home. The orchestrator refuses (`ConfigError`) a robot without a callable `home_under_closed_gate`. The older edge `FORWARD_JUDGING -> WAIT_HUMAN` stays legal for journals written before, but nothing takes it any more. Real event-mode entry is still refused (`test_real_binding_refuses_mode_before_reading_binding_or_robot`): none of this has run on a robot.

What this does not establish:

1. "Admission was closed continuously since the pause" holds only up to `home_only_from_ns`; after the home the gate is closed again as a new interval (a new generation and closure time).
2. The physical hold proof holds only for the frame that was judged. The home moves the arm, so there is no proof that the arm stayed still after the event.
3. The home counters record that a command started through the gate, not that it was delivered or that the arm arrived; arrival rests only on the measured `_settle_home` check.
4. The local gate constrains only this process's `env._post` (inside the window only the thread that opened it passes); it does not exclude another process talking to the robot service directly (a limit that already existed).
5. It does not prove the backend is quiet, and the home-only window adds no backend proof.
6. The paused judgement was made on the frame before the home; the home may disturb the scene, and the scene assessment afterwards is a new request.
7. Which routes the real client's `_go_home` sends: read from the checked-out client source only (`examples/fr3_local/run_robotiq_client.py` `_go_home` steps through `RobotEnv.step`, which posts `clearerr`, `pose` and, only when the gripper is not already measured open, `open_gripper`; `close_gripper` and `move_gripper` are not reached because the home pose commands an open gripper). Not run against a robot, and a different client revision may differ; a route outside `pose`/`clearerr`/`open_gripper` is refused at the gate, which locks the run with `home_failed`.
8. The real `stop_admission`/`resume_admission` hook binding now exists as software (`levi/automatic/fr3_intervention.py`, section below) but is assembled only by tests; nothing real uses it. The hold hook of the scene assessment after a home needs a witness built from the new closed interval, because a witness made before the home fails for good; the binding adopts that interval only when exactly one closed-gate home window has happened since.
9. `Robot._sending` and `Robot._step_notes` are instance fields shared by `step()` and the home. There is a single caller today (the orchestrator thread); two concurrent callers of the robot adapter are not supported and are not guarded.
10. After a crash during the home, recovery locks the run as `FAULT_LOCKED` (`recovery_ambiguous`) and the episode keeps its one result with `robot_home: not_attempted`, as on the older path; it is not rewritten to `failed`. The unfinished home transaction is visible in the journal.
11. A stop that revokes the home token before the gated home sent its first command is reported as `no` and does not latch the robot, so the person's `PREFLIGHT` after the stop can pass. A revoke after a command went out is `unknown`, latches and is not retried. The older `Robot.home()` keeps latching on any revoke. A second `home_under_closed_gate` call made while a window is open (same thread or not) is refused before any other check and changes nothing (no fence check, no health read). Whether the home sent a command is judged by a counter of POSTs that passed the fence, not by the `_sending` flag, which `step()` on another thread can clear.
12. Behaviour change to know: after a stop that revokes the token before the first command, the robot is not locked, so after the person resumes the arm may stand off the home pose. `robot.start_pose()` is called once (`fr3_run.py`), `VERIFY_INITIAL` does not re-check it, so this relies on the person's `environment_handled` declaration. An expired or revoked token with no operator stop registered, refused before the first command by the robot's own counters, now waits (`home_not_executed`, see the resume hook below) instead of locking; after a command it is still `home_failed` and a lock. In that wait the arm did not go home: it stands where the last episode ended. The resume therefore checks the start pose once, read-only (`Robot.start_pose`, the start gate's check and tolerance), and goes back to waiting (`home_pose_not_reached`) unless the arm is home; the terminal asks the person to home the arm by hand as `setup.md` says.
13. `Robot.stop_admission()` itself is not exception-safe (it changes the mode and generation first and reads the clock last). This is existing code and is unchanged. If the clock cannot be read when a home-only window closes, the gate is closed with no closure time, so no witness can be built on that interval. The window closes the gate and clears its state even if it is interrupted (for example by `KeyboardInterrupt`) and raises the interrupt only afterwards, and `hold()` runs in that case too. An interrupt that is not an `Exception` makes the cleanup run again, at most three times; an ordinary `Exception` from the cleanup is not retried, so the caller's `hold()` is always reached. Opening the window clears `closed_from`, so a `stop_admission()` inside the window whose clock read fails leaves no time (not the closure time from before the window) and leaving the window then writes the current time; a witness cannot start before the home commands. If the retries are used up, the gate keeps refusing policy commands (fail-closed): `reopen_admission()` stays refused while the window flag is set and a new `home_under_closed_gate` is refused, so only a process restart recovers.
14. After that clock failure the gate is already `closed`, so `stop_admission()` is a no-op and cannot start a new interval: the closure time stays `None` and no witness can be built until `reopen_admission()` and a new `stop_admission()` give a new interval. This is the current behaviour, pinned by a test; a different rule needs the author's decision.
15. `self._motion_posts += 1` is not made under the admission lock. A concurrent `step()` can make the count lag behind, or make a home look as if it had sent a command when only that step did (the conservative direction: the call then ends in `unknown` and a lock, never in a wrongly clean `no`).

Confirmed success seals the episode and homes it as described above. An explicit rejection below the action limit requires a new observation/stage, a new policy epoch/acquisition and a new journal `policy_steps` transaction with reason `inference_resumed`; only that transaction issues its new motion token. No old buffer, ticket or late epoch response is reused. Judgement waits count no actions. The horizon is judged while held, then sealed and homed like a confirmed success (a reset episode is sealed for a person instead). Stop registration revokes motion and model-result authority immediately without waiting for a model or drainer; unproven backend ownership remains retained.

Proof-hook exceptions and escaped orchestrator exceptions irreversibly fail the injected cycle and revoke any active request result without a backend wait. The owner and an unproven request slot remain retained. Human resume may arrange the environment but cannot reuse that failed cycle or restore its old model authority; a fresh frozen run or newly established real authority is required. A prepared pause/resume transaction is acknowledged unknown and aborted before faulting. For the legacy C2 timeshare gate, both judging states map conservatively to `running` (the reset role for `RESET_JUDGING`), keeping background annotation closed while the original role authority runs the judge. This legacy value represents a closed gate during judging.

The injected `MeasuredPhysicalHold` observer samples fresh `Robot.observe` XYZ/Euler values and independently measured gripper position over the complete frozen `SettleConfig` window. Every pair must meet the position, wrapped Euler rotation and gripper tolerances; sample starts and measured timestamps cannot exceed the frozen interval. It checks monotonic `getstate/gripper_pos` route/generation/read-time provenance, equality with measured robot state, finite non-boolean values, clock identity and continuous admission/motion closure on every sample and again at publication. Its `AdmissionClosedProof` callback is an explicit injection contract, never proof merely because a receipt was constructed. Missing, stale, interrupted or exceptional observations irreversibly fail the observer. The existing FR3 code exposes measured gripper provenance, but a separately reviewed pose-route and continuous closure binding still needs to establish trust in the actual `cartesian_position` source. No such binding is installed by this adapter.

**Implementation boundary:** this is injected software coordination with in-process fake regressions. Actual FR3 factories supply no owned-policy group, real backend barrier, independent physical stability observer or trusted paused-frame binding to the FileEvents/OnlineVerifier event window. Missing injection refuses the new mode BEFORE journal creation. `Robot.held`, `Policy.ticket.done`, HTTP success and client return are not proofs. Actual paused frames must enter the current retained episode evidence window instead of reusing pre-trigger frames. No actual configuration, real HTTP launch, GPU model or robot has been enabled or validated. Real adapters and a combined regression with the separately developed shared authority still require independent acceptance.

A stale resume sequence never rearms the cycle: rearm follows the journal prepare compare-and-set and durable resume commit, under the stop generation check. A later stop keeps its latch; a proof failure discovered at rearm returns the run to fault containment without motion. Post-commit event-mode resume acceptance and refusal are durably noted against the exact transaction and command before returning. Retries, including after journal reopen, preserve the recorded outcome independently of later cycle state. A missing outcome (including accepted/refused marker write failure or an older unmarked event-mode log) returns `command_used`: the ID was used but its result is unknown, and no action is replayed. Legacy resumes retain their existing unmarked repeat contract. Storage failure still raises and may prevent further journal writes; containment revokes motion, but cannot guarantee an outcome was saved.

The injected `PausedFrames` adapter reuses `EventObserver` and the existing event `Ledger`; it does not allocate another frame history or submit HTTP. After a committed pause, `stage_paused` replaces only the current control-step endpoint with a strictly newer observation and serial. A fresh resume observation remains paused; after the committed resume reserves a new policy epoch, `stage_resumed` replaces that same endpoint with a new pre-action observation. Waiting never advances the control step. Every refresh retains the pinned start, contiguous-window checks and the existing 16 MiB total JPEG budget; previously frozen payload bytes and provenance remain unchanged. `Media.use_event_source(..., stage_adapter=...)` is explicit and propagates proof failures to containment; its default remains legacy behavior. The injected journal, clock, episode, role and revoked motion fence are checked before paused evidence is frozen for an already granted owned worker. This is a CPU software contract: real camera/physical bindings and borrowed worker dispatch are not installed by this adapter, and the FR3 mode remains refused.

Measured-hold scheduling targets an earlier cadence inside the frozen maximum sample interval, allowing bounded clock, admission-observer, measurement and sleep overhead. Actual capture-start and measurement-stamp gaps still must both stay within that unchanged maximum; deadline, complete stable window, all-pair tolerances and the 1000-observation bound remain strict. The internal cadence uses exact integer arithmetic and allows long windows to span the bounded sample count. It cannot guarantee success with arbitrarily slow I/O or a window with no time for proof overhead. A config accepted by `SettleConfig` can still be unreachable: with interval 1 ms and stable window / maximum wait 999.5 ms, 1000 observations have at most 999 gaps and can span only 999 ms. This observer explicitly refuses that boundary without changing frozen fields or the plan digest. Real FR3 entry remains refused.

**Admission gate and `AdmissionClosedProof` source (software only).** `fr3_bridge.Robot.stop_admission()` closes an opt-in local gate: afterwards every `pose`, `clearerr`, `open_gripper`, `close_gripper`, `close_gripper_slow` and `move_gripper` POST is refused with `AdmissionRefused` before any HTTP, `Robot.step` returns `executed="no"` without latching, and `Robot.home` likewise reports `no` when nothing was sent. Pose (with `clearerr`) and gripper commands have separate monotonic counters of attempts and gate rejections; `admission_snapshot()` reads gate state, generation and counters atomically, and `reopen_admission()` reopens the gate and changes the generation. The gate is open by default, so the legacy path is unchanged. `RobotAdmissionWitness` / `assemble_measured_hold` (in `adapters/physical_hold.py`) issue an `AdmissionClosedProof` only if the gate is still the closure named by the mark `stop_admission` returned (never reopened, not even reopened and re-closed), the released-command counters equal the mark's, the `MotionFence` holds no current token, the clock domain matches and time never goes backwards, and the episode and policy epoch do not change. Any failure raises `InterventionUnproven` and stays failed. Validity and every `SettleConfig` limit are caller-injected with no defaults. Limits: the counters record when a command started through the gate, so the witness proves no NEW command started; it cannot prove that the last released action finished or that the arm is still. `Robot.hold()` only sets a flag, and `Robot.observe()["observed_ns"]` is when the host finished reading, not the physical capture time. `MotionFence` records no revocation time, so its revoked state is a point-in-time fact. Stillness comes only from the `MeasuredPhysicalHold` window. No real robot, port or binding was used or reviewed.

**Home-only admission (software only).** The gate has three modes: `open` (default), `closed` (`stop_admission()`) and `home_only`, which exists only inside `Robot.home_under_closed_gate(*, token)`. Entry needs the `closed` mode, a `kind="home"` token that the `MotionFence` accepts and holds as its current token, no stop, no latch and green health; otherwise it returns `executed="no"` before any HTTP and without latching, and an open gate is refused. Inside the window the gate lets through only `pose`, `clearerr` and `open_gripper`, only from the home's own send path, under that token and from the thread that opened the window (a command from any other thread in this process is refused and counted); `Robot.step` (policy steps), `close_gripper`, `close_gripper_slow`, `move_gripper` and the recovery routes are refused, and the old `Robot.home()` still reports `no` on a closed gate. The window counts its commands apart (`home_pose_released`, `home_gripper_released`, `home_gate_rejected`) and never touches the pose/gripper counters; `AdmissionSnapshot` gains `mode` and `home_only_from_ns`, and `closed` is false inside a window. `reopen_admission()` is refused for as long as a `home_under_closed_gate` call is in progress (even after a `stop_admission()` inside it), and `stop_admission()` inside the window closes the gate at once. Whatever happens (success, failure, exception, stop), a `finally` returns the gate to `closed`, forcing it shut as a new interval if its mode is anything else by then, with a new generation, a new `closed_from_ns` and `hold()`. Entering and leaving each change the generation, so a `RobotAdmissionWitness` made before a window fails for good, and the witness also checks `mode == "closed"` and the home counters. Closure proof for the scene assessment after a home has to start from a new `stop_admission()` mark. `MotionFence`, `stop_admission` on an open or closed gate and the `legacy_async` path are unchanged.

**FR3 intervention hooks (slice D, software only).** `levi/automatic/fr3_intervention.py` puts FR3 objects behind the seven `InterventionHooks` of `InferenceCycle`; it adds no scheduler or authority. `Fr3InterventionHooks(...).as_hooks()` returns the dataclass; `bindings()` names what each hook is bound to.

| Hook | Bound to | Fails (raises `InterventionUnproven`) when |
| --- | --- | --- |
| `stop_admission` | `Robot.stop_admission()` (closure mark), `Policy.quiesce` of the old epoch, sole-client proof | the mark is not a closed snapshot of this clock, a motion token is current, the old epoch is not fenced, the proof fails, the arguments are bad. The gate is closed first (before the arguments are checked) and stays closed on failure |
| `resume_admission` | `Robot.reopen_admission_if(generation, closed_from_ns)` only | a role request holds the slot, the proof fails, the gate is closed by someone else, a policy command was released inside the interval, the interval differs from the one this intervention closed (reopened and closed again; or not exactly one closed-gate home window since), the observation predates the interval, the run differs. A closed-gate home that sent no command raises `InterventionStopped` instead (no latch, see below) |
| `observe_hold` | `MeasuredPhysicalHold` over `RobotAdmissionWitness`, one observer per closure (`hold_factory`; `measured_hold_factory` builds the real one) | the observer fails or returns no `PhysicalHoldProof`, the hold ran past its deadline. A hold under a gate that is open with no closure closes it first; a closed gate this intervention does not own is refused |
| `observe_runtime` | `runtime_probe` (trusted `RuntimeObservation`), sole-client proof | the observation is not of the `RuntimeOwnership` runtime token's lease and worker, the probe fails |
| `role_window` | a `RoleWindow` for `RuntimeOwnership.begin_role_request` | unknown role, `judge` on an open gate or `forward`/`reset` on a closed one, the window would outlive the lease, the proof fails |
| `stop_proof` | `stop_probe` and a `RequestStopProof` of the exact request in the slot | the request is not the slot's, the probe does not answer exactly `(True, True)` (a false flag is never returned), past the deadline |
| `prepare_evidence` | `PausedFrames.prepare_evidence` (the `signal_events` ledger) | anything but `True` |

`physical_hold` is the `termination.physical_hold` limits plus the `MeasuredPhysicalHold`/`RobotAdmissionWitness` pair; `signal_events` is `SignalEvents` through `event_window.Ledger` into `PausedFrames`.

`resume_admission` is a specific reopen. `Robot.reopen_admission_if` reopens only when the gate is still the closed interval named by generation and closing time; the generic `reopen_admission()` is never called by the binding (a test makes it raise). An open gate with nothing closed by this intervention is simply allowed to start. After the closed-gate home the gate is a new interval (generation +2); the binding follows it only when a home-only window opened after the closure (`home_only_from_ns` not earlier than the closure), the home pose counter grew and the generation moved by exactly 2. A home refused before its first command (executed=no, the arm did not move; decision 2026-10-14 21:1x) is told apart by the bridge's own home-only counters alone: generation exactly +2, `home_pose_released` and `home_gripper_released` unchanged, and a home-only window opened after the closure (a generic reopen followed by a stop is also +2 without a home POST, but has no window, and latches). Then `resume_admission` and `observe_hold` raise `InterventionStopped`: the binding does not latch, does not follow and reopens nothing, and the gate stays closed. Every other difference latches, also a window that passed a gripper command but no pose. The bound interval is not changed, so a resume through the same binding is refused the same way until the binding adopts the new interval (`adopt_unexecuted_home`, below) or a new run starts. The orchestrator (L2-HOME-EXECNO-ORCH) acts on the same facts: after an operator stop it waits as before (`ROBOT_HOME -> WAIT_HUMAN`, `operator_stop`); without one, when the robot's home ran and returned executed=no, and the robot's own home-only counters (`home_pose_released`, `home_gripper_released`, `home_gate_rejected`, read before and after the home) are readable integers that did not change, the gate is closed again, there is no fault latch, red light or robot stop/signal (`Robot.stopped()`), and the cycle is not latched and holds no request, it waits too (`ROBOT_HOME -> WAIT_HUMAN`, reason `home_not_executed`, terminal: "Home was refused before its first command: the arm did not go home and stands where the last episode ended", and the person is told that the resume checks automatically that the arm is home, to home it by hand as `setup.md` says, then Enter and `y`), with the refusal in the note `home_failed_detail`. Nothing reopens the gate while it waits. After the operator's resume the first hook use (the scene check of `VERIFY_INITIAL`, or the start of the next episode) first asks the binding to adopt the gate's current closed interval (`adopt_unexecuted_home`, an extra entry of the FR3 binding, not an eighth hook): it accepts only the unchanged interval or the one home window that sent nothing, with the pose and gripper released counters equal to the closure mark's, and otherwise closes the gate and latches; then the scene hold or `resume_admission` follows the adopted interval. A binding without the entry, an exception, or any answer but `True` locks the run (`FAULT_LOCKED`) with the gate closed. The rebuild in the episode start is not reached in the current flow (every start follows a scene check, which rebuilds first) and is tested directly. Before any of this, the first `PREFLIGHT` after such a wait checks the start pose once, read-only, with `Robot.start_pose` (the check and tolerance the start gate of `fr3_run` uses: bound home pose, home position and rotation tolerance, measured open gripper; it sends nothing). The measurement goes to the note `start_pose_checked`. Only `ok` exactly `True` lets the run go on (`VERIFY_INITIAL`); off home, an unreadable pose, an exception, a robot without `start_pose` or any other answer is `PREFLIGHT -> WAIT_HUMAN`, reason `home_pose_not_reached` (terminal: "The arm is not at the home pose (the error is in start_pose_checked below); not resumed", Enter then `y`), and the next resume checks again. After a restart (which locks first, `recovery_ambiguous`), `Orchestrator.restore` sets both again when the last committed move into `WAIT_HUMAN` was `home_not_executed` or `home_pose_not_reached` and no episode started after it, so the resume still checks the pose and rebuilds the interval. A home whose counters grew, an unknown result, a robot latch, or counters that cannot be read or do not agree are taken as executed: `home_failed`, `FAULT_LOCKED`, as before. The rebuild flag and the pose check are restored from the journal after a restart (below).

Probes. `runtime_probe` and `stop_probe` are called in a daemon thread that holds no lock of the binding, the robot or the kernel and sends nothing to the robot. If the probe has not returned within `probe_wait_s` (default `budget_ns`; for `stop_probe` at most the time to its deadline) the binding latches; an operator stop ends the wait at once as `InterventionStopped` (no latch), so the orchestrator loop and the stop path are never blocked by a hung probe. A Python thread cannot be killed: a late answer lands in a one-shot per-call slot that nobody reads any more and changes no state. The binding remembers, per hook, the thread of a probe it abandoned; if the next call of that hook finds it still running, the call is refused and latches without starting another one, inside the probe's wait as well as after it (past the wait the probe is hung, decision 4). Once that thread has ended, the next call runs its own probe.

Failure direction. A hook that raises, runs past its time bound (`budget_ns`, or its own deadline), or finds its fact unproven first calls `robot.stop_admission()` (so any refusal that saw the gate open leaves it closed; idempotent on a closed gate) and latches the binding: every later hook closes the gate again and raises too. If `stop_admission` itself fails (also with a `BaseException`), the refusal is still the error raised and its text ends with "the gate could not be closed: <type>". `InferenceCycle` turns that into its irreversible latch, the orchestrator into `FAULT_LOCKED` with the fence revoked and the arm held, and no further step is sent (one test per hook, plus a kernel-rejected window, a hook past its budget and a proof lost mid-run). An operator stop (`InterventionStopped`) does not latch; `stop_admission` still closes the gate during a stop and nothing reopens it.

Sole client (G1), by counting. The account is shared with other people, so the guard never looks at other processes. `N` is the number of connections to the policy port in the kernel-wide `/proc/net/tcp{,6}`; `M` is how many of those client ends are open in this run's own processes (this process and its descendants; only their `/proc/<pid>/fd` are read). `N != M` means a foreign client and the proof fails. Also required: the port is not a shared one (8000, 5000, 5001, 5100, 7470, 8100 and the LEVI ports are refused at construction); every listener is bound to loopback only; the listener and every accepted socket are open in a process of the unit this run started (`policy_swap` unit; read from that unit's `cgroup.procs`); every connection is a loopback connection with a local client end. Only client ends whose peer is a loopback address are counted (a connection to the same port number on another host is not a client); an orphan socket (inode 0 in FIN_WAIT1, FIN_WAIT2, LAST_ACK or CLOSING, left after the last descriptor was closed) is not counted and not taken for a server end outside the unit, so a normal close by either side does not fail the proof (an orphan in FIN_WAIT1 or CLOSING only with an empty send queue, `tx_queue` = 0: with bytes still queued it is counted); IPv4-mapped addresses from `tcp6` compare as IPv4. The unit must be named `levi-aeri-policy-<name>` (the `policy_swap` pattern); from a session scope, where the unit's `cgroup.procs` cannot be located, the proof says so and asks for `unit_procs_file`. No `/proc` listing and no other `/proc/<pid>/` is opened (the test records every pid it touches). An unreadable table, `cgroup.procs` or own pid fails the proof. `SlotBoundPolicy` wraps the policy so that `request` runs only with the proof and a granted, unrevoked `RuntimeOwnership` slot of the request's own role, episode and epoch. The proof is repeated by `stop_admission`, `observe_runtime`, `role_window` and `stop_proof`. It is a point-in-time proof: a process that connects between two checks is caught by the next check, not prevented, and it does not prove the server behaves. A server started by hand cannot be proven private. Known limitation: the guard does not check the unit's `InvocationID`, so a unit of the same name restarted outside this run is not told apart; that needs `policy_swap` to hand over the invocation it started.

`--check --hooks` stays a separate switch (plain `--check` output is a byte-for-byte contract and does not change). `observe_hold` closes an open gate before holding when no closure exists (the first scene check happens before `resume_admission`, so closure cannot be proven earlier; this is the safe direction). `fr3_run.py --check --hooks` first prints this report as JSON (`hooks_report`: the seven hooks, `implemented`, `bound_to`, what each needs and whether the job/binding declares it, `physical_hold`, `signal_events`, `sole_client`, `complete`, `real_entry`). It connects to nothing. The real entry is unchanged: `load_binding` still refuses `event_pause_judge`, so `--check --hooks` on an event-mode job prints the report and then exits 2 with the refusal. The hooks are assembled only by tests, with `GateFakeRobot` (the fake with the gate record).

`InferenceCycle.invoke` accepts exactly one explicit execution entry: the compatible zero-argument `call()` or `request_call(request)`. For forward, reset and judge, invalid, missing or dual callbacks are refused before a model grant. After the original `RuntimeOwnership.begin_role_request` grants permission, `request_call` receives that exact `RequestToken` object with its role, episode and policy epoch; it must borrow this request without another begin or finish. Cycle alone retains ownership of begin, stop proof and finish. Callback errors, including `TypeError`, revoke publication and retain any unproven original request slot through the existing irreversible containment; they never cause signature inference or retry. This interface prepares CPU payload dispatch for a reviewed owned worker. It does not install an SDK worker, transport or real FR3 binding, and the real entry gate remains closed.

An optional explicit `completion_adapter(request, returned_completion)` belongs only to `request_call`; invalid combinations fail before authorization. It must return frozen `CompletionEvidence(request, result, stop_proof, observation)` with the exact granted request object in both receipt and stop proof. Cycle alone passes these proofs to the original authority for final lease, role, group, clock and fresh-idle validation before publishing the result. Without this adapter the original proof hooks remain unchanged. Callback or adapter errors retain the revoked request slot through existing containment; tuples, booleans, implicit receipt detection and fallback are not accepted. SDK ACK authenticity must be established by the injected borrowed executor, not inferred from HTTP or client completion.

Explicit `Orchestrator(owned_calls=OwnedCalls(...))` injection routes scene, paused goal and policy chunks through `request_call` and the same original Cycle authority/runtime/lease. Required CPU preparers return immutable `PreparedCall` bytes with the exact AERI request, observed source time, episode/role/epoch/clock binding and payload hash. Scene capture runs after hold and grant and retains its JPEG evidence before dispatch; goal preparation must use the existing `PausedFrames.freeze` window; policy receives the actual newly staged observation instead of reading a later `robot.raw`. The injected borrowed executor validates SDK ACK provenance. CPU decoders run only after Cycle finishes and return scene/goal bytes or a chunk dict for the original AERI parsers, arbiter, notes and action checks. An explicit invalid binding, preparation, completion or codec never falls back to old providers or HTTP. No injection preserves the previous path. Production frozen prompt/spec/scene/paused-window/policy codecs and SDK factories remain uninstalled: injectable contracts and CPU fakes do not establish real hardware support; real FR3 stays closed.

`levi/automatic/adapters/vlm_codec.py` provides the judge-role scene and paused-goal callbacks (`VlmCodec.prepare_scene/prepare_goal/decode_scene/decode_goal`) over the same frozen contract as the external C5 and file providers: `FrozenSpec`, `question`, `model_result` and `validate_result` from `provider_model`. The caller injects the frozen spec, the clock (this host's clock domain), the scene views, the longest image side, the JPEG quality and the `PausedFrames.freeze` callable; none has a default and a missing or invalid value is refused at construction (the spec hash and canonical form are re-verified). Scene frames are shrunk (never enlarged) and JPEG-encoded from the freshly observed BGR arrays; goal frames are the retained paused-window pictures, checked against the freeze proof hashes and the pause binding (run, episode, role, policy epoch, clock domain, commit time). Across IPC the call is one `bytes` envelope (canonical header plus the JPEG bytes; `unpack_payload` is what a worker-side factory reads) and `PreparedCall` carries the exact request, a `SourceBinding` and the retained frames. Decoding re-derives the question, schema, spec hash, request identity, frames and source from the payload, accepts one text answer, and returns only what `model_result` and `validate_result` accept: an unreadable predicate stays `unknown` (`model_undecided`), while a malformed, extra or missing field, a foreign spec, model, observation time or frame, an expired deadline or a stale observation raise `InterventionUnproven` and are never turned into success or failure. The codec holds no state, writes nothing and logs nothing, so an automatic judgement is returned only to the orchestrator. The frozen reset spec judges the reset goal only; a forward goal is refused. Forward judgement is an explicit opt-in: `provider_model.freeze_forward(job, settings)` consumes the actual `cli.load_job` result and creates `levi.aeri.forward_goal_model_spec.v1` in the same `FrozenSpec` type. It freezes the full job plan and its exact digest, the forward task text and the operator's `task.success_condition` as one required `task_success_condition` predicate. Missing or blank source text is refused; no instruction, policy-folder name or ISC predicate substitutes for the success condition. Explicit `forward_final` and `forward_active` deadlines must equal both the frozen plan and actual `RunConfig` limits. Only `forward_goal` for the current forward episode is supported by this spec; scene and reset requests are refused. The existing paused evidence, original owned request, model/frame/time checks and three-way answer are retained. This codec supplies a judgement, not a state transition, operator label or physical proof. This is CPU-only and exercised with fake execution and workers: the real worker-side VLM factory, a real frozen spec and the physical bindings are not installed, and real FR3 stays closed.

Paused goal capture starts only after the pause transaction commits. Its integer observation timestamp must fall between the original run clock readings immediately before and after Robot.observe; equality at the capture start is valid. Old, replayed, future, missing or boolean timestamps fail before recorder staging, evidence preparation or judge authorization. The owned goal source uses that independently recorded capture start as its lower bound; a frame timestamp cannot certify its own freshness.

## Measured holding fact (`levi/automatic/holding.py`)

`regrasp_gate` never infers holding from a width, so a real gripper needs a
separate producer of measured facts. `holding.py` is that producer: pure
functions and a small observation reader, no network, no robot, no model. It
reads the **measured** opening (robot-server `gripper_pos`, 1.0 = open); the
policy's `state[6]` is the commanded value and can notice neither an empty grasp
nor a drop. On 2026-11-14 an eggplant held measured 0.2986 and an empty close is
expected near 0.01 (a design estimate until the V2 calibration), so the synthetic
harness thresholds (open >= 0.9, closed <= 0.3; 0.0014 from the held reading)
must never be used on a real robot.

- **What counts as measured.** `ObservationReader(observe, clock).read()` gives
  an opening only with the proof the bridge and `SignalEvents` already demand:
  the observation is `state_fresh`, and its `gripper_measurement` is this call's
  `getstate` `gripper_pos` read (route, field, a strictly advancing generation,
  a read window inside the call and not after the observation time, the clock's
  domain, a value equal to `robot_state.gripper_position`). Anything else (no
  proof, an SDK-filled zero, a stale state, a repeated generation, a cached
  observation) is `gripper=None`: `unknown`, never `empty`. A reading's capture
  time is the proof's `read_through_ns`, and its `generation` makes two readings
  distinct measurements. It also reads the measured tool height `pose[2]`.
- **Band.** `HoldingConfig(object_id, lo, hi, synthetic, open_min, stable_delta,
  max_drift, lift_min_m, max_age_ms, min_interval_ms, max_gap_ms, settle_ms)`;
  `parse_holding_bands({"object": [lo, hi]})` reads a job or site mapping. No
  object's numbers are built in. A real configuration needs
  `0 < lo < hi < open_min` (default `open_min` is the bridge's home-open limit
  0.9) and no band edge closer than 0.02 to the synthetic closed limit 0.3 (compared
  with a 1e-9 tolerance, so 0.28 is accepted). The
  synthetic thresholds exist only in `synthetic_config()` (`synthetic=True` is
  valid only with exactly those numbers).
- **Close.** `assess_close(readings, config, ..., after_seq, after_ms)`
  takes at least two readings after a confirmed close (`fr3_bridge._confirm_gripper`);
  `after_seq`/`after_ms` (the last reading before the close command was
  confirmed, and when) are required and every reading must be newer and strictly
  advancing, the latest at most `max_age_ms` (at most 250 ms; RELAXED[2026-11-17], was
  100 ms, the offline handoff contract's age, which keeps its own 100 ms) before use, else the fact is `refused` and `gate_observation()`
  returns None. The readings must show a **settled** gripper: they span at least
  `settle_ms` (200 ms) and at most `settle_ms + max_age_ms` (450 ms at most; an old first
  reading cannot stretch the window), and max - min is at most
  `GRIPPER_STABLE_DELTA` (0.02), so a gripper still closing is `unknown`. A missing value, a repeated measurement,
  adjacent readings closer than `min_interval_ms` (30) or readings on two sides of
  a band edge are `unknown` too. Steady and inside the band
  is `holding_candidate`; below `lo` is `empty`; at or above `open_min` is `open`;
  between `hi` and `open_min` is `unknown`.
- **Lift.** `assess_lift(candidate, first, second, config, now_ms=...)` takes TWO
  newer fresh readings after the lift: distinct, steady, the first at most
  `max_gap_ms` (5 s) after the candidate (so a release and regrasp in between is
  not bridged), the measured tool height of both at least `lift_min_m` (0.02 m)
  above the candidate's, and both openings inside the band **and within
  `max_drift` (0.02) of the candidate's**. `max_drift` only bounds how much the
  object compresses during the lift; that the gripper had stopped is the settle
  window's job at the close stage, so a slow close on air (still closing, say
  0.40 to 0.395, and 0.20 after the
  lift, inside the band) from verifying. Two readings below the band are `empty`
  (the object fell out), at or above `open_min` `open`, at any height. A close
  alone never verifies holding.
- **Evidence and source.** `HoldingFact.record()` is JSON with the schema
  `levi.holding_fact.v1`, the identity, `source`, band, thresholds, every reading
  (sequence, capture time, opening, height, generation) and the status;
  `gate_observation(approach_verified=..., at_grasp_pose=...)` returns a
  `regrasp_gate.GateObservation` with the same source; the gate is unchanged and
  still checks freshness and sequence itself. The source is not chosen by the
  caller: `verified_measurement` only when every reading carries the reader's
  proof, `recorded_measurement` otherwise, `synthetic_measurement` only for the
  synthetic configuration; the lift stage must have the candidate's source. Only
  `ObservationReader` sets `Reading.generation`; building a `Reading` with a
  generation by hand is a caller error, and the `verified_measurement` trust
  rests on it. `seq` is per reader: use one reader for a whole grasp (close and
  lift); a new reader restarts `seq` and its readings are `observation_not_new`.
  `require_real(fact)` is for a gate that hands authority to the fact (full-auto
  level H1). The fact is signal-level evidence: it does not see the object, and
  until the real calibration shows two non-overlapping groups (held >= 10 times,
  empty >= 5 times, margin >= 0.05) a person still confirms the hand back.
- **Drop.** `DropDetector`/`DropConfig` back the `object_dropped` event
  ([Events](EVENTS.md)): command closed, measured opening held steady inside the
  band (`arm_samples` steps whose window max - min is within `stable_delta`, so a
  scan sweeping down through the band never arms, even slowly) and then below it
  for N steps. It never triggers motion. No binding or job key builds a
  `DropConfig` for a run yet, so `subtask.early_check.event_types` refuses
  `object_dropped` until that wiring exists.

**Old observation.** An observation of the new control step that is valid but older than the stream's `max_age_ns` is no longer an error that stops the run (RELAXED[2026-11-17], was: `ValueError` "timestamp is not from this observation call"): the poll records the stream as degraded with `state_unavailable` and `observation_gap`, the detector is not fed that step (it sees the step gap on the next sample and resets its states), and no candidate is made from the old data. A future or non-advancing time, a wrong clock, epoch or step, and a repeated serial still raise.

**Uncalibrated.** `max_drift` (0.02), `min_interval_ms` (30), `max_gap_ms`
(5000), `settle_ms` (200), the 0.02 margin around the synthetic limit and the drop
detector's arming window are defaults, not measured values (the Robotiq's slowest
close is about 0.016 per step at 15 Hz, also an estimate); they must be measured
in real-robot check V2.

Tests (`tests/automatic/test_holding.py`, `test_signal_events_drop.py`) are
table-driven on fakes; nothing here has run on the real robot.

## Fresh-capture source contract (`adapters/fresh_capture.py`)

`fr3_bridge.Robot.observe` takes its images from `env.get_observation()`. The reader thread under it caches only the latest frame and `read()` returns no frame number, hardware timestamp or arrival time, so a local read time or an image hash cannot prove the image was captured after a grant. `levi.automatic.adapters.fresh_capture` defines what a source must deliver to prove it, and refuses everything else. It imports no camera SDK, opens no device and uses no robot port; `fr3_run` does not use it yet.

- `CapturedFrame`: camera id (serial), monotonic `frame_number`, integer `device_timestamp_ns` (None = not provided), `timestamp_domain`, `host_clock_domain`, `host_arrival_ns` (host monotonic clock when the frame reached the process), `image_sha256` and optional `image_bytes` (which must hash to it).
- `FreshCaptureBinding`: camera serial set, host clock domain, timestamp domain, timestamp semantics (only the exact value `start_of_exposure` is supported), `max_latency_ns`, `max_frame_interval_ns`, `min_frames_per_camera` and a `DeviceClockAlignment` (offset, offset uncertainty, drift bound in ppm, reference device instant). Every field is injected by the caller and has no default; a missing or invalid field, or an undeclared alignment, is rejected at construction.
- `FreshCaptureVerifier(binding).verify(grant_ns, host_clock_domain, frames, previous=None)` returns a `FreshCaptureProof` or raises `FreshCaptureUnproven`. It rejects a missing or non-integer device timestamp, a timestamp or host clock domain different from the binding, a missing or unbound camera, too few frames, a non-increasing frame number or device timestamp, a gap above `max_frame_interval_ns`, a frame that arrived before the grant, a frame whose earliest possible capture time (`device_ns + offset - uncertainty`) is before the grant, a capture that appears to follow arrival, latency above `max_latency_ns`, and an image hash equal to the previous frame (stall). `previous` is an optional last pre-grant frame per camera, used as a baseline for the sequence checks only. The proof lists, per camera, the frame numbers, device timestamps, arrival times and image hashes, plus the binding hash.
- `FakeCamera` is a deterministic in-memory source for tests. It proves nothing about hardware.

Exposure-end, mid-exposure, readout, arrival and unknown timestamp semantics are refused at binding construction. A timestamp after a grant cannot certify an exposure that began before the grant. Supporting another semantic requires a separately reviewed lower-bound mapping; this contract supplies none.

RealSense mapping (a table only; nothing here imports `pyrealsense2`):

| `CapturedFrame` field | RealSense source | Note |
| --- | --- | --- |
| `camera_id` | `device.get_info(camera_info.serial_number)` | Never a USB path or enumeration index |
| `frame_number` | `frame.get_frame_number()` | Per stream; gaps mean dropped frames; resets when the pipeline restarts, so a restart needs a new baseline |
| `device_timestamp_ns` | `round(frame.get_timestamp() * 1e6)` | `get_timestamp()` is a float in milliseconds; None when unavailable |
| `timestamp_domain` | `frame.get_frame_timestamp_domain()` (`hardware_clock`, `system_time`, `global_time`) | Recorded with the serial; only the domain the binding names is accepted |
| `host_arrival_ns` | host monotonic clock read when the frame reaches the process | Not `get_timestamp()`; must use the clock named by `host_clock_domain` |
| `image_sha256` / `image_bytes` | hash of the `get_data()` buffer | |

Measured and reviewed on site, never assumed: the serial of every camera and its place in the rig; which timestamp domain the deployed firmware and driver report, and what instant (start of exposure, mid-exposure, readout) it marks; the offset, its uncertainty and the drift bound between the device clock and the host monotonic clock (with `global_time`, whether device-host sync is on); the maximum latency and frame interval under real load; and that the capture path delivers every frame with metadata instead of a cached latest frame. A person reviews the binding before anything uses it; the module only refuses what the declaration contradicts and does not validate the declaration itself.

The forward (policy) codec for `OwnedCalls` is `levi/automatic/adapters/forward_codec.py`: `ForwardCodec(ForwardCodecConfig(...)).prepare_chunk` / `.decode_chunk` and `make_completion_adapter(verify_ack=..., roles=...)`. It is CPU and NumPy only and has no default for any physical or model parameter: image shape, state and action dimensions, horizon bound, prompt, `model_version`, `action_contract` and the wall clock must be injected, and a missing or malformed value is refused. `prepare_chunk` builds the same infer input as `_query_policy` in the evaluation client (BGR `view1` and `hand` reversed to RGB, `observation/state` from `robot_state.cartesian_position`, `prompt`) from the newly staged observation, and returns a `PreparedCall` whose payload is bytes (`decode_infer_input` rebuilds the dict inside the worker) with a `SourceBinding` of kind `policy`. It refuses a non-forward episode, an `obs_ns` that is not this observation, a state not proven current, wrong image size or dtype, a non-finite state and any prefix conditioning. `decode_chunk` turns the worker result into a `chunk_response` like `fr3_bridge.Policy.request` and refuses `unavailable`, a wrong shape, a horizon above the bound, a non-numeric, NaN or infinite action, a differing `action_contract` or `model_version`, and an answer at or after the request deadline. The adapter returns `CompletionEvidence` only when the result is the same request object that `InferenceCycle.invoke` passed (identity, not equality), the injected `verify_ack` accepts the SDK ack, the stop proof names the same request and the result is CPU data. This is a software contract tested with a fake worker. The prompt, deployment values, a real JAX or Torch worker, camera timestamp semantics and binding review are not installed or proven, and real FR3 entry stays closed.

### Explicit request for human reset during a reverse subtask

In a `subtask_loop` terminal, **m** requests stopping automatic reverse reset
and waiting for human intervention. It is available during the current reverse
episode's actions, quiescence, sealing and VLM check. Enter and s/f/d do not
request human reset. Each request binds the run, round, episode and policy epoch;
a closed or old window cannot stop the next episode. Repeating the same command
and payload returns its original acceptance without registering another stop.

This is an ordinary stop, not an emergency stop. A step already admitted may
finish, including multiple robot POSTs; no next step is admitted after the
request. Acceptance is **not permission to approach the arm**. The existing
quiesce/seal chain and `home_after_operator_stop` setting determine the subsequent
hold/home; safety or acknowledgement failures lock the run. The episode keeps
`scene_reset=unknown` and receives no success/failure label. After handling the
scene and checking safety, resume abandons the interrupted round, enters PREFLIGHT
and still requires an independent round release. No automatic progress heuristic,
retry change, automatic unlatch or new motion path is introduced.
