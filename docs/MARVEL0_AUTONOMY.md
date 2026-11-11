# The autonomy system of the marvel0 page (Step 5)

English first, Chinese after the line below. This page is the whole-feature overview and the front end. The two backend
halves have their own documents: `docs/MARVEL0_AERI_PREP.md` (readiness rows, preparing a run, the site and control
file sections, the live service and leftovers buttons) and `docs/MARVEL0_AERI_RUN.md` (hosting terminal D, the state
machine, the keys, Stop, End, adoption after a restart). Front end: `src/components/marvel0/autonomy-*.ts(x)` and
`use-autonomy.ts`, mounted by one line in `src/app/marvel_workstation/page.tsx`. Design record (binding, with its adversarial
review): `LEVI/lab/levi-hub/programs/rig-console/reviews/aeri-page-design-20261021.md`.

## What it is, and what it is not

AERI is a loop: a vision model plans subtasks, the policy executes them, a judge decides whether each one worked, and a
reverse loop resets the scene, round after round. Until now a person prepared a run in a terminal, started **terminal D**
(`scripts/aeri.py execute`) there, and pressed its keys there. Step 5 does the same from the page:

1. it shows the passive **readiness** rows and prepares a run (task, mode, rounds, steps, the gripper wait, whether D
   homes the arm first);
2. it starts terminal D **inside the page** (a pty the page owns) up to D's confirmation prompt;
3. it shows what D is doing and waits for, and **a click on a button stands for pressing the same key in terminal D**.

The honest wording is on the page, always shown, not folded: _this is not an emergency stop; keep a hand on the physical
e-stop; a click here stands for the same key in terminal D and is your decision; Stop is Ctrl+C: the arm stays where it
is and does not go home; the checks only prevent mistakes and cannot stop another program of the same account._ Franka
Desk and the physical emergency stop are the barrier. Terminal D stays a valid way to run AERI (`AERI.md`); a run started
in a terminal is not hosted by the page, and a hosted run cannot be taken over by a terminal.

**Only a person clicks.** The write routes behind the buttons refuse any Bearer credential, and agents never call them.
In external mode the agent's only job is to answer the vision model's queue files; the page shows the queue and never
answers for it. **Nothing starts by default**: `control.toml` needs `[aeri] enabled = true` (a missing section is off,
a malformed one is off and says so, neither can switch hosting on). The switch is read when a run is prepared or
started. **Turning it off while a terminal D runs does not stop D**: the backend refuses the keys that move the arm from
then on (`aeri_disabled`), the page greys them out and says why (and a key that moves the arm stays off on the page even
if a document still offered it), and Stop and Force-end stay available. No new run can be prepared or started until the
switch is on again. The first real use is staged with the owner present and a hand on the e-stop (design section 12).

## What the card shows

The workstation has five in-page navigation links. They scroll to the existing
steps and do not start a service. The run card adds a compact operational
overview below Stop: the task, round, current subtask step and cap, completed
and discarded rounds, and the loop stages. Only a fresh, explicit state
highlights a stage. Waiting, closing, unknown and stale readings infer no
stage; earlier stages are never marked complete. Reverse reset returns to
round release. Unknown counters stay blank rather than becoming zero.
Human labels remain on the existing keys, and the detailed run page remains
available only after terminal D ends.

Top to bottom, in the order of what a person does next (2026-11-19: nothing that acts or sets is behind a fold). Right
under the heading and the lead is the **summary** (`autonomy-summary.tsx`): whether a run can start now, with the primary
action in it. A prepared run with nothing in the way says so and has the **Start terminal D** button there, with the
statements the click attests beside it; a prepared run that cannot start says "Not yet", shows the same button off, and
lists every reason (a live D or client, a stale read, a changed prepared run, each refusing or unknown readiness row);
with no prepared run it lists what blocks and offers "Prepare a run", which takes the person to the form's first field.
While a hosted D lives the prepare part is hidden and the run card comes first (Stop, the keys, the takeover); when D is
not alive the prepare part comes **before** the ended run's card, so the next run is prepared without scrolling past the
last one. The form for a different run is an ordinary section below the prepared run ("Prepare a different run"), and the
forced end and the offline rehearsal are in view too. Only information is folded: the readiness rows that are met, D's
process and lock facts, its screen, the click history and the notes.

- **Readiness** (`GET /aeri`): one row per check, what refuses first (`Not met:`), warnings, and what is met folded. An
  `unknown` row refuses like a refusal. The backend checks every row again at the start. A full read costs the backend
  about six processes (git, nvidia-smi, systemctl), so the page reads it every 3 s **only while there is something to
  prepare**: when hosting is off in the control file or the site file has no usable `[aeri]` section it reads once and then
  every 30 s (the backend answers with the switch and the site's facts only), and while an evaluation client is live it
  reads once and then not at all until the client ends (the card says so; the arm controller is up then, and the
  backend's read is a light one). D's own document is read every second while D lives, otherwise every 3 s (every 30 s
  when hosting is off or a client is live).
- **Prepare**: first the three stages of a first use (1: inventory only, no motion; 2: one round; 3: several rounds), then
  the task (the new_run.py pattern, sent to the policy word for word; the example in the field is "pick the watermelon
  into the blue plate", no longer the worn-out pepper), the mode (external: an agent
  answers, about 9 GB of GPU; local: a small vision model, about 19 GB, not yet run on the real robot), rounds, steps per
  subtask, the gripper wait, and a switch "home the arm first" that exists only for code versions that have the three
  homing confirmations. The form starts in **local** mode (**external** where the site has no `local_model`: the document's `limits.modes`) with the home **on**, and with the reset policy, the early check
  and the takeover on wherever the pinned code version has them (L2-STEP5-SIMPLIFY-1117; a missing capability stays off and disabled). Where the pinned profile has the `auto_grasp` capability (`profile.auto_grasp` in the readiness document) the **Grasp source** setting shows with the takeover (`auto`, camera and vision model, the default, or `operator`, the person's keys). **Unattended** stays visible independently of reset and takeover (on by default: inventory accepted and rounds released without a key press); it can be turned off to require a person's confirmation even with both switches off. They are sent as `grasp_source` (only with `grasp_assist`) and `unattended` (whenever the profile has `auto_grasp`) in the prepare body. A profile without `auto_grasp` shows neither (one line says it has operator keys only) and the request carries neither field, because the backend refuses them there. The limits are the backend's (`limits` in the document), checked again there. The defaults here
  (5 rounds, 200 steps per subtask) are the cautious ones for the first runs; the page's 3000 steps and 50 episodes belong
  to the evaluation client of Step 4, not to this step.
- **The prepared run**: its facts, the plan and binding digests, and **the command of the terminal fallback**, which is the
  very command the hosted D runs. **Start terminal D** is off while a row refuses (or is unknown), the prepared files
  changed, a D or the evaluation client of Step 4 is live, or the run document says a start is not offered; the reasons
  are listed under it. The policy server that Step 4 of this page started on :8000 does **not** switch it off: its two rows
  are warnings, one line beside the button says that starting D stops that unit first, and the start does it
  ([run](MARVEL0_AERI_RUN.md); a hand-started server, any other listener or a connected client still refuse).
  **Start is one click** (L2-STEP5-SIMPLIFY-1117): no window and no tick. Beside the button are written what the click states: the
  three checks of the start checklist (scene placed, area clear, arm at home), what terminal D itself asks before it takes the
  phrase (the reviewed scene, limits, checkpoints, active providers, hardware readiness), hands and objects clear, no evaluation
  client, and what starting does. The page sends the checklist with the start, and, once the D it started shows its start prompt,
  answers `execute <run>` itself (the backend's phrase, the seven codes as `attest`), by the rules of the other sequences
  (`autonomy-macro.ts`, sequence `start`): only on the phrase prompt, any other screen (the long variant after an unfinished policy
  switch among them) ends it and sends nothing; D may take up to 10 minutes to ask (a prompt that comes later is not answered). A refusal of the start is shown under the button.
  **What this gives up, and why that is acceptable.** After the click the person no longer reads D's printed summary of the run (the reviewed scene, limits, checkpoints, providers) before `execute <run>` is sent; it stays on D's screen in the card. The run that is started is the one that was prepared: the page refuses a start whose prepared plan, binding, `RUN.json` and templates differ from their recorded hashes (`prepared_changed`, `templates_changed`), the command is byte for byte the printed one, and D itself refuses a start whose checks fail (its start pose, its providers). The long variant, which exists because an earlier policy switch did not end cleanly and needs a person's reading of its logs, keeps its window.
- **The live service and leftovers**: when the live annotation service holds :8100, or an earlier D left AERI units
  behind, one press of a button stops exactly those (nothing hand-started; no window, a line beside the button says what it does), with the backend's reasons when it
  refuses.
- **The hosted terminal D**: the state in words and a sentence on what it waits for, the **line D printed** quoted
  from its screen, how far the rounds are (from D's journal) and, in the forward loop, the subtask's step; the objects
  the vision model listed (a table that becomes stacked rows on a phone; **confirm it only against the table**); what a
  WAIT needs, with the reminder to restore the scene by hand before a resume; the keys; the agent's queue (external mode);
  D's process, keyboard, heartbeat, locks and ports; D's screen (folded; open when its wording drifted); the **clicks made
  on this page** (folded); the backend's notices; after the exit, the exit in words, what is left behind, and the way to
  the run's own page.
- **Labels are the person's.** `s`, `f` and `d` are the operator's labels, one per round; the page never labels. The
  link to `/automatic/runs/<name>` appears only **after** the run ended, because that page shows the vision model's
  judgements, which would sway the person's own label.

## The keys

A key is a button with the byte it stands for (`Enter`, `y`, `s`...), what it does in words, and a line under it. The
backend decides which keys exist in a state and why one is off (`keys[]` of `GET /aeri/run`); the page adds only checks
that are about this browser. The page labels each key from its own closed table and **refuses a document whose byte
differs from it** (a test compares the table with the backend's).

| Level | Keys                                                                                     | What the page asks                                                                                                                                                                                                                                                                                                                                                                |
| ----- | ---------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| A     | `n`, `q`, cancel of a resume, the takeover's abort `a`                                   | one click                                                                                                                                                                                                                                                                                                                                                                         |
| B     | `y` (list, with the release Enter of round 1: one button), Enter (release: one click; resume), `o`, `p`, `h` (one button), `s`, `f`, `d`, `y` (resume) | the key is off for **1.5 s** after it appears (a countdown on the button) and for **3 s** after the previous key; then **one press sends the key** (owner decision 2026-11-11: no window, no tick boxes, nothing typed; a line under the button says what the press does) |
| C     | `execute <name>` (one click: see above), the long variant after an unfinished policy switch, and the forced end | the same, and the press **states every check terminal D itself asks a person to make before it takes the phrase**, then the two checks of the arm stack that stay (hands and objects clear, no evaluation client; a hand on the e-stop is no check, see below), all sent as true in `attest`; the line under the button lists them and names the button. **The page sends the phrase itself, the document's own word for word, and nothing is typed** |


- The takeover's keys (`x X y Y z Z c u o g a`, state `await_assist`) are level B in the backend (the delay and the gap hold them back) but the page sends each with **one click and no window**: see "Takeover before the reset policy" below.
- `o`, `p` and `h` are **one button** (L2-STEP5-SIMPLIFY-1117): "Home the arm: the gripper holds nothing, the path is clear,
  homing opens the gripper", with what the click stands for beside it and no window. The page then sends the three keys one by
  one through the ordinary key request, each only when D shows its own prompt, and stops at anything else
  ([run](MARVEL0_AERI_RUN.md#what-the-buttons-do)). The later keys of a pair
  (`s`/`f`/`d`, the resume `y`) sit in **another column** (on a phone, under a line "next step"), so one hand
  cannot press both in the same place.
- **One key per prompt.** After a click the button says it was sent and is **never sent again**; every other key of the
  prompt is off. If the page does not see the key taken after 5 s it says so; it does not resend. A request that got no
  answer is treated as possibly sent. There is **no optimistic state**: what the card shows next is what the next
  document says.
- **The release of a round and the inventory (L2-STEP5-SIMPLIFY-1117).** The Enter at D's `sub_release` ("when the scene is
  ready press Enter") is **one click, no window**: the sentences it stands for are written beside the button (the hazard
  of the round and "one click is your word that the scene is ready: objects placed, the area clear"), and the page sends the
  one tick `scene_ready` as `attest`, which the backend still requires. The inventory answer `y` and the Enter of **round 1**
  are **one button** ("The list is right and the scene is ready: release round 1"): the page sends `y`, waits until D shows
  the release prompt, then sends the Enter, by the same rules as the homing sequence (`autonomy-macro.ts`: each key only on
  its own prompt, the prompt id that the previous key did not answer, ready by the ordinary delay and gap; any other screen,
  a refused key or **3 minutes after the `y`** (the scene was stated ready at the click) ends it and sends nothing more, also when the release prompt shows up later; `n` and `q` stay). Later rounds have the release as a button of
  its own. What one press states (the plain `execute` is not worded under the key any more: it is answered after the click on Start, or by one click on its
  own button with the sentences beside it, and carries D's five + the two as `attest`). `execute_variant`: the four of D's policy
  switch check (each leftover unit with `systemctl --user status`, the policy ports with `ss -ltnp`, `nvidia-smi`, the
  arm at its home pose) + D's five + the two. The forced end: the two (D asks nothing there). The lists are written
  from the profile's own texts (`levi/marvel0/aeri_prompts.json`) and a test fails when a text names an item that has
  no statement or the other way round; the card quotes the line D is showing, so the person presses on that prompt. The
  two keys that answer the phrase prompt (`execute`, `execute_variant`) also have **what D printed above it** quoted above the keys, verbatim:
  the last 30 lines of its screen, without the prompt's own line. D prints the run's reviewed summary there and, when an
  earlier policy switch did not end cleanly, the logs to check. The document has no separate fields for those lines (the
  screen tail is the only place they are), so the page quotes the screen and picks nothing out of it. A level C key whose
  document gives no phrase is never sent (the page does not make one up; it says so as its own mistake).
- **What a press sends as `attest`.** A key that has statements (`execute`, `execute_variant`, `release_round`) and the forced
  end send the codes of those statements, all of them, in the line's order, in the `attest` field of the request: exactly the
  codes of that key's required statements, never fewer (the page refuses to build a request with fewer, `attest_incomplete`).
  The backend holds the same table (`aeri_state.KEY_ATTEST`) and refuses any other list. This stops a mistake of the page
  or of a click; it is no barrier against another program of the same account, which can send the same list. A test reads
  the backend's table and compares it with the page's.
- **The Enter that asks to resume** is level B for both kinds of wait (the backend cannot be sure which kind a wait is, so
  the asking Enter has the delay, the gap and the presence check too). Its line says "step 1 of 2: D should ask again; if
  it resumes at once instead, the arm may move" for the wait that asks twice, and "D resumes at once" for the other.
- A press is made on the state the page is looking at: when the prompt moves on (another run, another state counter,
  another prompt id, or a prompt of another kind than the key's) the old key is gone or off, and `pressKey` itself refuses
  a key for a prompt other than the one D shows.
- A click carries what the page was looking at (`seen`: run id, state counter, prompt id), the key's one-time token and
  this tab's id; the backend compares `seen` with its own state and sends nothing when they differ. A read older than 2 s
  switches every key off. The delay the page takes from the backend's `not_before` is bounded by 3 s, so a browser clock
  that is minutes off cannot lock a key (the backend still enforces its own). A visible tab in focus tells the backend it is there every 5 s (a key that moves the arm needs a
  beat from the tab that clicks within 15 s).
- **There is no keyboard shortcut and no `accesskey`**: a stray key in the browser cannot release a round.
- **Stop** (Ctrl+C) is a full-width block, 64 px high, in a place that does not move, there while D lives and **not
  waiting for a fresh read** (a D that is not read is the case in which it matters most). It is its own path: no seen, no
  token, it never waits for a key on its way. Once per run; the backend opens one retry if D did not acknowledge it. **What
  the page says after a Stop depends on what D has said back:** until D acknowledges it (stop phase `sent`,
  `unconfirmed`, `retried`) it says "sent, not confirmed; the arm may still be moving" and that the physical e-stop is
  the emergency stop; only an acknowledged stop (`acked`, whoever sent it) is "D is winding down, the arm stays where it
  is". The same for the restart orphan and a stuck wrap-up, and the card's edge is red while a Stop is unacknowledged (the
  arm may still be moving; a green edge would say the opposite). **The Stop frame's mode comes from the stop phase and
  from whether the backend offers a Stop now, together** (a phase alone said "one more try is offered" next to a button
  that was off, for an adopted D whose retry the backend had not opened). `retry` is shown only while a retry is offered;
  a Stop that D did not answer and that is not offered again is `unoffered` ("D has not confirmed the Stop ... and this
  page is offered no further Stop", the reason, the physical e-stop and `scripts/aeri_page_stop.py --again`); a Stop that
  is not offered and was never sent is `off`. The reason is the document's `stop.why_not` in the Stop's own words
  (`stop_spent`: a Stop was already sent and none is offered from this page now; `driven_elsewhere`: another LEVI core
  owns the run; `d_gone`), else the document's wording; the dock at the foot of the window says the same. The sentence under the
  badge is told apart the same way: a stopping D whose retry is not offered does not read "one more try is offered", and
  `no_keyboard` is two situations, read from the document's word on Stop: a run another core of LEVI owns (Stop refused with
  `driven_elsewhere`: "only watches it") and a D the page cannot follow (an older record whose site file does not read, Stop
  offered and sent to D's own process: "Stop is still offered"). A run another core of LEVI owns (`no_keyboard`, Stop refused
  with `driven_elsewhere`) is said to be only watched: no key, no Stop from this page. A
  dock repeats it at the foot of the window when the card is scrolled out of view. Nothing here is an emergency stop and
  the caption beside it says so. If the page itself hangs, `scripts/aeri_page_stop.py` (named on the card) sends D one
  Ctrl+C.
- **Force-end** is a visible section of the card while D is alive: the button is on only when D's wrap-up shows no
  progress and is otherwise disabled with the reason in view (the backend's, else the page's own sentence); one press of a
  button that states the two checks (no window); the units may stay behind.

- **The chain at the top of the page** follows D: a D that lives is a run (its node is ready, working, a problem, or needs a
  look, by D's state, and stale when it was not read lately). The backend counts D as an active run (`run_active`), which
  is why the arm stack's stop and start (blocker `run_active`), a policy-server deploy (`aeri_run_live`) and the evaluation
  client's start (`no_aeri`) are refused while D lives; the page shows the backend's blocker.
- **Loaded on demand.** Step 5 is a separate piece of code the page fetches after its first paint, behind a boundary: if
  it cannot load, or throws while it renders, one note replaces it and the rest of the page stays. The note is drawn by
  the wrapper that is always loaded (it imports nothing from the step's code), and it names what works without the page:
  `python3 -I scripts/aeri_page_stop.py`, run on the LEVI machine in the LEVI checkout the page is served from; it sends
  D one Ctrl+C, like the Stop button; it needs the run record the page wrote (`outputs/LEVI/workbench/marvel0/aeri/
  record.json` in the LEVI workspace, `--workspace DIR` names another) and a D that is still running; `--again` only
  when D did not answer a first Stop within 5 s (a second Ctrl+C cuts its wrap-up short); if the script says it cannot
  read the record, run it again with `--scope`: it finds D by its systemd scope without the record (the page will not know of that Stop and nothing guards a second one). The physical e-stop is always there; this script is not an emergency stop.

## Default off, and the files

| What                                         | Where                                                                                                                                                                                                                                                                       |
| -------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| switch (default off)                         | `control.toml` `[aeri] enabled = false`                                                                                                                                                                                                                                     |
| which AERI code, which prompt profile, paths | `site.toml` `[aeri]` (profile `harvest-5bc750ca`, validated on the real robot on 18 Oct, is the default; `bfdee2cf` has no startup homing; an unknown version is refused, never guessed)                                                                                    |
| readiness, preparing                         | `levi/marvel0/aeri_ready.py`, `aeri_prep.py`, `aeri_leftovers.py`, `aeri_api.py`                                                                                                                                                                                            |
| hosting, state, keys                         | `levi/marvel0/aeri_run.py`, `aeri_state.py`, `aeri_screen.py`, `aeri_journal.py`, `aeri_run_api.py`, `hostchild.py` (`mode: "aeri"`)                                                                                                                                        |
| front end                                    | `autonomy-doc.ts` (documents, closed sets), `autonomy-logic.ts` (what a key may do), `autonomy-api.ts`, `use-autonomy.ts`, `autonomy-keys.tsx`, `autonomy-run-card.tsx`, `autonomy-prepare.tsx`, `autonomy-summary.tsx`, `autonomy-step.tsx`, `autonomy-styles.css`, the words `marvel0.autonomy.*` |

## Tests

The tests read the backend's own samples (`tests/marvel0/fixtures/aeri_run.sample.json`, and
`src/components/marvel0/__tests__/marvel0-aeri.samples.json` generated from the real code by
`tests/marvel0/regen_aeri_ready_sample.py`) and its Python source (routes, the closed body models, the key table, the
constants, the code lists), so a change on either side fails here. Run one file at a time (`bun test <file>`; not while
the arm controller is on, and under `nice -n 19 taskset`):

- `autonomy-doc.test.ts` (documents against the closed sets), `autonomy-logic.test.ts` (gating, with the real functions
  and no injected fake), `autonomy-contract.test.ts` (routes, bodies, constants, key table), `autonomy-catalog.test.ts`
  (every code the backend names has words in both languages; the Chinese rules; nothing calls itself an emergency
  stop), `autonomy-styles.test.ts`;
- `autonomy-review2.test.tsx` and `autonomy-review-docs.json`: the second round of reviews. The json holds three documents
  the reviewers recorded from the real backend functions (an adopted D whose Ctrl+C went unanswered, one read at once,
  and a run whose site file is broken), unedited; the tests run the page on them (Stop, the switch turned off mid-run, the
  release statement, the quote of D's screen);
- DOM: `autonomy-run.test.tsx` (every state of the samples, level A and B keys, one request per click),
  `autonomy-confirm.test.tsx` (the statements of the level C presses, all of them; the phrase; the keys following the
  prompt; `pressKey` on its own), `autonomy-poll.test.tsx` (how often it reads, the dock's watch, the lazy load, the
  boundary), `autonomy-chain.test.ts` (the chain's run node follows D),
<<<<<<< HEAD
  `autonomy-actions.test.tsx` (Stop, the other keys, the dead and stuck states, presence, switched off,
=======
  `autonomy-actions.test.tsx` (Stop, the lines and presses of the other keys, the dead and stuck states, presence, switched off,
>>>>>>> 9ff92ced (fix(marvel0): review follow-ups of the one-press buttons (voice run re-arm, pause kept on refusal, prompt re-arm, docs))
  Chinese), `autonomy-prepare.test.tsx` (readiness, preparing, starting, the live service and leftovers),
  `autonomy-page.test.tsx` (the mount on the page);
- `tests/marvel0/mutate_autonomy_ui.py` breaks one gate at a time in a temporary state of the front end and requires a
  test to fail for each (116 mutations; `MUTATE_CORES=16-19` picks the cores).

Screenshots of every state (1440 and 420 px, light and dark, English and Chinese) are made with the rig-console harness
(`programs/rig-console/tools/shots/marvel0_shots.py`) on a temporary instance, every request answered from the samples;
nothing reaches a backend route or a robot port.

## Not verified

The first run on the real robot has not happened. Unverified until then: how the page's pty and `uv` carry Ctrl+C and the
hang-up to D, the numbers in the table above (1.5 s, 3 s, 5 s, 2 s, 15 s are guesses to be measured), that the statement
lists match D's texts on a version of the AERI code other than the profiles on record (a test compares them with the
pinned texts of every profile, in both languages), the zh prompt wording of the pinned code on the real robot, the live
service's stop through its unit on the real machine, local mode on the real robot, and that the
AERI log cannot tell a click on this page from a key in the terminal (only the page's own click list can).

---

**Takeover before the reset policy (`GRASP_ASSIST`).** The run window shows the state `GRASP_ASSIST` ("Operator takeover: grasping before the reset policy") in the reset lane, greyed in a `human_assisted` run (it never enters it). For a run prepared with the form's `grasp_assist` switch ([AERI preparation](MARVEL0_AERI_PREP.md)) on a code version whose profile has the `grasp_assist` capability (`main-ab38c7b1` or `main-e72962fa`; **the site must pin that profile by switching `[aeri] profile`, `pin_sha` and `worktree` in `site.toml`, which is the operator's decision and not done by any code**), the autonomy card shows **one button per key of the takeover** while terminal D waits for one: `x+`/`x-`, `y+`/`y-`, `z+`/`z-` (a small bounded move, at most 2 cm, by the run's `step_m`), turn the gripper `+`/`-` (the yaw keys, about the vertical axis; their own row "Turn the gripper"), close, lift 2 cm, open, hand back to the reset policy, abort (hold, no home). Each carries its byte (`x X y Y z Z r R c u o g a`, the letters of `grasp_assist.KEY_CHARS`; the two yaw buttons (`assist_yaw_pos`, `assist_yaw_neg`) are shown only when terminal D's key table lists them, which it does only in a job with `yaw_enabled: true`, and a job with `grasp_source: auto` has no person pressing keys, see [the pipeline](AUTOMATIC_PIPELINE.md)), a bilingual label, and the card says on the same block that **this is not an emergency stop; keep a hand on the e-stop**. It also shows the measured gripper opening and the last holding fact D printed, read from D's waiting line. Rules, all tested:

- **One click is one key** through the same key route as every other key: no confirm window, no tick boxes, one byte, and no repeat (a repeating keydown is cancelled; after a click every button is off until D prints its next waiting line, which is a new prompt; the level B delay of 1.5 s and the 3 s gap still hold each key back).
- **Offered only** when the profile has the capability, the journal says `GRASP_ASSIST` and D's last line is its takeover waiting line (the words come from the profile's text tables, regenerated by `tests/marvel0/regen_aeri_prompts.py`); never for another profile, never in another state, never when the keyboard is not in single-key mode, and never while any line after the waiting line is not D's own: a line the page does not know, an unfinished line, or a line of another program (an untagged traceback, a warning). Then the state is `unknown` (`screen_drift`) and every takeover key is withdrawn except the abort `a` (level A: it holds the arm and waits for a person; no other prompt of terminal D reads that byte, which a test pins from the profile's tables and the sources at the profile's commit), so the operator is not left with Stop alone. The card shows the abort button alone with a line saying why. While D carries a key out (its answer line is newer than its last waiting line) the state is `busy`/`assist_working` with the arm possibly moving and no key; only a silence of more than 20 s from D's last line (`ASSIST_QUIET_S`: settle 5 s + close wait 6 s + margin; `ASSIST_SETTLE_S` is the larger of the 3 s of `main-ab38c7b1` and the 5 s of `main-e72962fa`) is a conflict.
- **Hand back** is off unless the last holding fact is `holding_candidate` or `holding_verified` (the page checks it as well as the backend; the AERI side refuses it anyway). The hand-over by the measured fact (`holding_fact`) is not a button and not a form value.
- The abort needs no tab and no green monitor (like `q`); the moves need both. After the hand-back the card shows the reverse loop; after an abort the wait offers only "end the run" (D refuses Enter there).

The bytes the page can ever write are a closed table (`aeri_state.KEYS`, `ALL_BYTES`, the route's closed `action` list); the takeover adds exactly the thirteen letters above. The offline rehearsal card (`physical_execution: false`) stays separate by route and by code: a test pins that its client reaches only `reset-harness` routes and imports nothing of the autonomy page's keys or run client, and it also names the takeover's words. This is not an emergency stop; keep a hand on the e-stop.

# 页面上的自主系统（第 5 步）

先英文，后中文。本文是整项功能的概览和前端说明。后端两半各有文档：`docs/MARVEL0_AERI_PREP.md`（就绪检查、准备运行、
站点与控制文件段、实时服务与残留单元按钮）和 `docs/MARVEL0_AERI_RUN.md`（托管终端 D、状态机、按键、停止、强制结束、
重启后接管）。前端：`src/components/marvel0/autonomy-*.ts(x)` 和 `use-autonomy.ts`，由 `src/app/marvel_workstation/page.tsx` 里
的一行挂载。设计记录（有约束力，含对抗审查）：`LEVI/lab/levi-hub/programs/rig-console/reviews/aeri-page-design-20261021.md`。

## 它是什么，不是什么

AERI 是一个闭环：视觉模型规划子任务，策略执行，判定器判断每个子任务是否完成，逆向循环复位场景，一轮一轮地跑。此前由人
在终端里准备运行、启动**终端 D**（`scripts/aeri.py execute`）并在终端里按键。第 5 步在页面上做同样的事：

1. 显示被动的**就绪**检查，并准备一次运行（任务、模式、轮数、步数、夹爪等待、D 是否先回位）；
2. 在**页面内**启动终端 D（页面自己持有的 pty），运行到 D 的确认提示为止；
3. 显示 D 在做什么、在等什么，**点按钮等同于在终端 D 里按同一个键**。

诚实的措辞一直显示在页面上，不折叠：_这不是急停；手要放在物理急停上；这里的点击等同于在终端 D 里按同一个键，每一次都是你的
决定；停止等于 Ctrl+C：手臂停在原处、不会回位；这些检查只防误操作，防不了同一账号下的其他程序。_ 屏障是 Franka Desk 和
物理急停。终端 D 仍然是运行 AERI 的有效方式（`AERI.md`）；在终端里启动的运行不由页面托管，页面托管的运行也不能被终端接管。

**只有人点击。** 按钮背后的写入路由拒绝任何 Bearer 凭据，agent 从不调用。外部模式里 agent 只负责回答视觉模型的队列文件；
页面显示这个队列，从不替它作答。**默认什么都不会启动**：`control.toml` 里要有 `[aeri] enabled = true`（缺这一段视为关闭，
格式有误也视为关闭并说明原因，两者都不会开启托管）。开关在准备或启动一次运行时读取。**终端 D 运行期间把它关掉，并不会停止 D**：
此后后端拒绝会让手臂动的键（`aeri_disabled`），页面把它们置灰并说明原因（即使某份文档仍然提供这样的键，页面上它也保持关闭），
“停止”和“强制结束”仍然可用。开关重新打开之前，不能准备或启动新的运行。第一次真机使用分阶段进行，用户在场、手放急停（设计第 12 节）。

## 卡片显示什么

工作站提供五个页内导航入口，只滚动到既有步骤，不启动服务。运行卡片在停止按钮
下方集中显示任务、轮次、当前子任务步数及上限、完成和丢弃轮次，以及运行流程。
阶段高亮只采用新鲜且明确的状态；等待、收尾、未知或过期记录不推断阶段，也不把
前序步骤标为已完成。反向复位后返回轮次放行。未知计数保留为空，不补成零。
人工标注仍使用原有按键，详细运行页面仍在终端 D 结束后才开放。

自上而下，按人接下来要做的事排序（2026-11-19：任何要操作或要设置的东西都不放在折叠里）。标题和导语正下方是**摘要**
（`autonomy-summary.tsx`）：现在能不能开始一次运行，主要操作就在里面。已准备的运行没有阻碍时，摘要这么说，并在那里放
**启动终端 D** 按钮，点击所确认的各项声明就在它旁边；已准备但不能启动时，摘要写“还不行”，同一个按钮显示为关闭，并列出每个原因
（D 或评测客户端在运行、读数过期、已准备的运行被改动、每条未满足或未知的就绪检查）；没有已准备的运行时，列出阻碍项，并给出
“准备一次运行”，它把人带到表单的第一个输入框。托管的 D 活着时，准备部分隐藏，运行卡片在最前面（停止、按键、接管）；D 没有活着时，
准备部分排在已结束运行的卡片**之前**，不用滚过上一次运行就能准备下一次。另一次运行的表单是已准备运行下面的一个普通小节
（“准备另一次运行”），强制结束和离线演练也都直接可见。只有信息被折叠：已满足的就绪检查、D 的进程与锁的事实、它的屏幕、点击记录和说明。

- **就绪检查**（`GET /aeri`）：每项检查一行，未满足的在前（“未满足：”），然后是提醒，已满足的折叠。“未知”按未满足处理。
  启动时后端会把每一行再查一遍。后端完整读一次要起约六个进程（git、nvidia-smi、systemctl），所以页面**只在有东西可准备时**
  每 3 秒读一次：控制文件里托管关闭、或站点文件没有可用的 `[aeri]` 段时，只读一次，之后每 30 秒读一次（后端此时只回答开关和
  站点的情况）；评测客户端运行期间读一次后就不再读，直到客户端结束（卡片会说明；此时手臂控制器是开着的，后端的读取也是轻量的）。
  终端 D 的文档在 D 活着时每秒读一次，否则每 3 秒一次（托管关闭或客户端运行时每 30 秒一次）。
- **准备**：先是三行首次使用的阶段说明（1：只看清单，手臂不动；2：只跑一轮；3：多轮），然后是任务（new_run.py 的格式，原样发给
  策略；输入框里的示例是“pick the watermelon into the blue plate”，不再是用腻了的辣椒）、模式（外部：由智能体作答，显存约 9 GB；本地：本地小视觉模型，约
  19 GB，还没有在真机上跑过）、轮数、每个子任务的步数、夹爪等待，以及“先让手臂回位”开关（只有带三次回位确认的代码版本才有）。表单起始为**本地**模式（站点没有 `local_model` 时为**外部**：文档的 `limits.modes`）、回位**开**，
  代码版本有复位策略、提前判断、接管的，这三项也默认开（L2-STEP5-SIMPLIFY-1117；没有的能力保持关闭并置灰）。固定的档案有 `auto_grasp` 能力（就绪文档里的 `profile.auto_grasp`）时，**抓取来源**随接管显示（`auto` 相机加视觉模型，默认；或 `operator` 人工按键）。**无人值守**独立于复位和接管显示（默认开：盘点自动接受、每轮自动放行，不需要按键）；两项都关闭时仍可关闭无人值守，改为人工确认。它们在准备请求里作为 `grasp_source`（只在 `grasp_assist` 打开时发送）和 `unattended`（有 `auto_grasp` 时发送）发出。没有 `auto_grasp` 的档案两项都不显示（用一行字说明只有人工按键），请求也不带这两个字段，因为后端在那里会拒绝它们。
  上下限来自后端（文档里的 `limits`），后端会再检查一遍。这里的默认值（5 轮、每个子任务 200 步）是首次运行用的保守值；页面上
  的 3000 步和 50 个片段属于第 4 步的评测客户端，不属于这一步。
- **已准备的运行**：它的各项信息、计划和绑定摘要，以及**终端备用的命令**——就是托管的 D 运行的那一条命令。**启动终端 D**
  在这些情况下关闭：有检查未满足（或未知）、准备好的文件被改动、已有 D 或第 4 步的评测客户端在运行、运行文档说现在不提供
  启动；原因列在按钮下面。第 4 步由本页启动、占着 :8000 的策略服务**不会**让它关闭：那两行是警告，按钮旁边有一行说明启动 D
  会先停掉那个单元，启动时由页面去停（[运行](MARVEL0_AERI_RUN.md)；手工起的服务、别的监听、有客户端连着仍然拒绝）。
  **“启动”是一次点击**（L2-STEP5-SIMPLIFY-1117）：没有窗口、没有勾选。按钮旁边写明这一下点击代表什么：启动清单的三项（场景已摆好、周围无人、手臂在回位姿态）、
  终端 D 自己在接受确认语之前要人确认的（已核对的场景、限位、检查点、生效的提供方、硬件就绪情况）、手和物体离开夹爪与手臂的活动范围、没有评测客户端，以及启动会做什么。
  页面随启动发出清单；它启动的 D 一显示启动提示，页面就自己回答 `execute <运行名>`（后端的确认语，七个代码作为 `attest`），规则同其他序列（`autonomy-macro.ts`，序列 `start`）：
  只在确认语提示上发；任何别的画面（包括策略切换未收尾后的长确认语）都会结束序列且不发任何键；D 最多可能要 10 分钟才问（更晚出现的提示不回答）。启动被拒绝时，原因显示在按钮下面。
  **这放弃了什么，为什么可以接受。** 点击之后，人不再先读 D 打印的运行摘要（已核对的场景、限位、检查点、提供方）就由页面发出 `execute <运行名>`；摘要仍在卡片里 D 的屏幕上。被启动的就是已准备的那次运行：页面拒绝准备好的计划、绑定、`RUN.json` 和模板与记录的哈希不一致的启动（`prepared_changed`、`templates_changed`），命令与打印的逐字节相同，D 自己也会拒绝检查不通过的启动（起始位姿、提供方）。因上一次策略切换没有干净结束而需要人读日志的长确认语，也是点一下（不弹窗），按钮下面的一行字列出它代表的每一项。
- **实时服务和残留单元**：实时标注服务占着 :8100，或上一次的 D 留下了 AERI 单元时，会出现一个按钮，点一下（不弹窗，按钮旁的一行字写明它做什么）只停止
  这些（不动手工启动的），被拒绝时显示后端的原因。
- **托管的终端 D**：用文字说出状态和它在等什么；**引用 D 屏幕上打印的那一行**；轮次进度（来自 D 的日志），正向循环里还有子任务
  的步数；视觉模型列出的物体（表格，手机上变成堆叠的行；**只对照桌面核对后再确认**）；人工等待需要做什么，续跑之前先手动
  恢复场景的提醒；按键；智能体的队列（外部模式）；D 的进程、键盘、心跳、锁和端口；D 的屏幕（折叠，措辞漂移时展开）；
  **本页上的点击记录**（折叠）；后端的说明；结束之后：退出情况的文字、留下了什么、通往这次运行自己页面的链接。
- **标签是人的。** `s`、`f`、`d` 是操作者的标签，每轮一次，页面从不打标签。通往 `/automatic/runs/<名>` 的链接**只在运行结束之后**
  给出，因为那个页面会显示视觉模型的判断，会影响人自己的标签。

## 按键

一个键就是一个按钮：左边是它代表的字节（`Enter`、`y`、`s`……），中间是它做什么，下面一行是状态。哪些键在哪个状态下存在、
为什么关着，由后端决定（`GET /aeri/run` 的 `keys[]`）；页面只加与这个浏览器有关的检查。页面用自己的封闭表给每个键写标签，
**文档里的字节与这张表不符就不提供这个键**（有测试把这张表和后端的表对照）。

| 级别 | 键                                                                          | 页面要求                                                                                                                                                                                                                                                              |
| ---- | --------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| A    | `n`、`q`、续跑的取消                                                        | 点一下                                                                                                                                                                                                                                                                |
| B    | `y`（清单，与第 1 轮的放行 Enter 是一个按钮）、Enter（放行：一次点击；续跑）、`o`、`p`、`h`（一个按钮）、`s`、`f`、`d`、`y`（续跑） | 键出现后 **1.5 秒**内、以及上一个键之后 **3 秒**内保持关闭（按钮上倒计时）；然后**点一下就发送这个键**（用户 2026-11-11 的决定：不弹窗、不勾选、不输入；按钮下面的一行字写明这一下做什么） |
| C    | `execute <名>`（一次点击，见上）、上次策略切换未收尾后的长确认语、强制结束 | 同上，这一下**表示终端 D 自己在接受确认语之前要人检查的每一项**，再加手臂栈留下的两项（手和物体离开夹爪与手臂的活动范围、没有评测客户端；手在物理急停上不再是检查项，见下），都作为 true 放进 `attest`；按钮下面的一行字列出它们并写明按钮名。**确认语由页面自己发送，逐字取自后端文档，不用输入任何东西** |


- 接管的键（`x X y Y z Z c u o g a`，状态 `await_assist`）在后端是级别 B（延迟和间隔拦着它们），但页面**一次点击、没有窗口**就发出：见下面的“复位策略之前的接管”。
- `o`、`p`、`h` 是**一个按钮**（L2-STEP5-SIMPLIFY-1117）：“回位：夹爪内无物、路径通畅、回位会张开夹爪”，按钮旁写明这一下点击代表什么，没有窗口。页面随后通过普通的按键请求逐个发送这三个键，
  每个键只在 D 显示它自己的提示时才发，遇到别的画面就停（[运行](MARVEL0_AERI_RUN.md#what-the-buttons-do)）。成对的后一个键（`s`/`f`/`d`、续跑的 `y`）放在
  **另一栏**（手机上放在“下一步”一行文字下面），一只手不会在同一个位置连按两下。
- **每个提示只发一个键。** 点击之后按钮显示已发送，**不会重发**；该提示的其他键全部关闭。5 秒内没有看到键被取走，页面
  会说出来，但不重发。没有收到回答的请求按“可能已发出”处理。**没有乐观状态**：接下来卡片显示什么，只看下一份文档。
- **放行一轮与清单确认（L2-STEP5-SIMPLIFY-1117）。** 终端 D 的 `sub_release` 处的 Enter（“确认场景就绪后按 Enter”）是**一次点击、没有窗口**：按钮旁写明它代表什么（这一轮的风险，以及“点一下，就是你保证场景已就绪：
  物体就位、周围无人”），页面把后端仍然要求的那一项 `scene_ready` 作为 `attest` 发出。清单确认 `y` 和**第 1 轮**的放行 Enter 是**一个按钮**（“清单无误、场景就绪：放行第 1 轮”）：
  页面先发 `y`，等 D 显示放行提示，再发 Enter，规则与回位序列相同（`autonomy-macro.ts`：每个键只在自己的提示上发，提示 id 不是上一个键所答的，按钮按平常的延迟和间隔就绪；
  任何别的画面、被拒绝的键或 **`y` 之后超过 3 分钟**（点击时保证的是场景此刻就绪）都会结束序列并不再发送，放行提示来得更晚也一样；`n`、`q` 仍在）。之后各轮的放行是它自己的按钮。一次点击表示什么（普通的 `execute` 不再在键下面写：在点“启动”之后由页面回答，或者点它自己的按钮，旁边写明了它代表什么，并把 D 的五项加那两项作为 `attest` 发出）：`execute_variant`：D 的策略切换检查的四项（逐个服务单元用 `systemctl --user status`、
  策略端口用 `ss -ltnp`、`nvidia-smi`、机械臂在回位姿态）+ D 的五项 + 那两项。强制结束：那两项（D 在这里不要求任何检查）。
  这些清单照档案自己的文本（`levi/marvel0/aeri_prompts.json`）写成，有测试在文本点名了某一项却没有对应表示项、或反过来时失败；
  卡片上引用 D 此刻显示的那一行，让人点的就是这个提示。回答确认语提示的两个键（`execute`、`execute_variant`）还会在键的上方**原样引用
  D 在这个提示上方打印的内容**：它屏幕的最后 30 行，不含提示自己的那一行。D 在那里打印这次运行已核对的摘要；如果上一次策略切换没有干净结束，
  还有需要检查的日志。文档里没有单独的字段放这些行（它们只出现在屏幕尾部），所以页面引用屏幕本身，不从中挑选。文档没有给出确认语的 C 级键绝不发送
  （页面不自己编，并把它当作页面自己的错误说出来）。
- **一次点击把什么作为 `attest` 发出。** 有表示项的键（`execute`、`execute_variant`、`release_round`）和强制结束，会把全部表示项的代码按提示行里的顺序
  放进请求的 `attest` 字段：正好是该键必需的那些代码，不会少（页面拒绝构造少于这些的请求，错误码 `attest_incomplete`）。后端持有同一张表
  （`aeri_state.KEY_ATTEST`），拒绝任何其他清单。这防的是页面或一次点击的失误，防不了同一账号下的其他程序，它们可以发送同样的清单。有测试读取后端的表并与页面的对照。
- **请求续跑的那个 Enter** 对两种等待都是 B 级（后端无法确定一次等待属于哪一种，所以这个询问的 Enter 同样有延迟、间隔和在场检查）。
  对要求确认两次的等待，提示行里写“两步中的第一步：D 应当再问一次；如果它直接续跑，手臂可能会动”；对 D 直接续跑的等待，写“D 立即续跑”。
- 点击总是按页面当前看到的状态发出：提示变了（运行号、状态计数、提示号变了，或者提示种类不再是这个键对应的）时旧的键消失或变灰；
  `pressKey` 本身也拒绝发送与 D 当前显示的提示不符的键。
- 一次点击带着页面当时看到的内容（`seen`：运行号、状态计数、提示号）、这个键的一次性令牌和本标签页的编号；后端把 `seen`
  和自己此刻的状态比较，不一致就什么都不发。读取结果超过 2 秒，所有键都关闭。页面从后端的 `not_before` 取的等待最多 3 秒，所以浏览器时钟差几分钟也不会把键锁住（后端仍按自己的时间强制执行）。可见且有焦点的标签页每 5 秒向后端报一次在场
  （会让手臂动的键要求点击的标签页 15 秒内报过在场）。
- **没有任何键盘快捷键，也没有 `accesskey`**：浏览器里误敲一个键不能放行一轮。
- **停止**（Ctrl+C）是整行的块，高 64 px，位置固定，终端 D 活着就在，**不等新的读取**（读不到 D 的时候恰恰最需要它）。
  它走独立的路径：没有 seen、没有令牌，从不等正在发送的键。每次运行一次；D 没有确认时后端再开放一次重试。**停止之后页面怎么说，取决于
  D 回了什么：** 在 D 确认之前（停止阶段 `sent`、`unconfirmed`、`retried`）说的是“已发送，尚未确认，手臂可能仍在运动”，并说急停
  仍由物理急停负责；只有已确认的停止（`acked`，不管是谁发的）才说“D 正在收尾，手臂停在原处”。重启后找回的孤儿和卡住的收尾同理；停止未被确认期间卡片的边缘是红色（手臂可能仍在运动，绿色会说反）。
  **停止框的模式由停止阶段和“后端现在是否提供停止”共同决定**（只看阶段时，一个重试没有开放的、重启后找回的 D 会在一个关闭的按钮旁写着“还可以再试一次”）。
  只有重试确实开放时才显示 `retry`；终端 D 没有回应且不再提供停止时是 `unoffered`（“终端 D 还没有确认停止……本页不再提供停止”，加上原因、物理急停和
  `scripts/aeri_page_stop.py --again`）；没有发过、也不提供停止时是 `off`。原因取自文档的 `stop.why_not`，用停止框自己的话说
  （`stop_spent`：这次运行已发过停止，现在不再从本页提供；`driven_elsewhere`：另一个 LEVI 核心持有这次运行；`d_gone`），其他的用文档自己的措辞；页面底部的停靠条也这样说。
  状态徽章下面的那句话也按同样的方式区分：停止没有回应、重试又不提供时，不再写“还可以再试一次”；`no_keyboard` 有两种情形，由文档对“停止”的说法区分：
  另一个 LEVI 核心持有的运行（停止被 `driven_elsewhere` 拒绝：“只观察”），和本页跟踪不了的活着的 D（旧版本写下的记录加上读不出的站点文件，
  停止仍然提供并发给 D 自己的进程：“停止仍然可用”）。
  由另一个 LEVI 核心持有的运行（`no_keyboard`，停止被 `driven_elsewhere` 拒绝）显示为只观察：本页不发键、不发停止。
  卡片滚出视野时，
  窗口底部的停靠条重复它。页面上的任何东西都不是急停，旁边的说明也这么写。如果页面本身卡住，用卡片上写明的
  `scripts/aeri_page_stop.py` 给 D 发一次 Ctrl+C。
- **强制结束**在 D 活着时是卡片里一个直接可见的小节：按钮只在 D 的收尾没有进展时可用，否则显示为禁用并在旁边写明原因（后端的原因，没有就用页面自己的一句话）；点一下就发送，表示那两项（不弹窗）；单元可能会残留。
- **页面顶部的链条**跟随 D：活着的 D 就是一次运行（它的节点按 D 的状态显示为就绪、进行中、有问题或需要看一眼，很久没读到则显示
  过期）。后端把 D 算作活动运行（`run_active`），所以 D 活着期间手臂栈的停止和启动（阻挡原因 `run_active`）、策略服务器的部署（`aeri_run_live`）、评测客户端的启动（`no_aeri`）
  都被拒绝；页面显示后端给出的阻挡原因。
- **按需加载。** 第 5 步是页面在首屏之后才取的一段独立代码，外面套着一个边界：加载失败或渲染时抛错，就用一条说明替换它，页面其余部分不受影响。这条说明由始终加载的外层画出（它不从第 5 步的代码里导入任何东西），
  并写明不靠页面也能用的办法：在 LEVI 所在的机器上、在本页所属的 LEVI 检出目录里运行 `python3 -I scripts/aeri_page_stop.py`；它和“停止”按钮一样向 D 发一次 Ctrl+C；
  它需要页面写下的运行记录（LEVI 工作区里的 `outputs/LEVI/workbench/marvel0/aeri/record.json`，用 `--workspace DIR` 指定别的工作区）和仍在运行的 D；
  只有在 D 对第一次停止 5 秒内没有回应时才加 `--again`（第二次 Ctrl+C 会打断它的收尾）；如果脚本说读不到这份记录，就加上 `--scope` 再运行：它不靠记录，按 systemd 的 scope 找到 D（页面不会知道这次停止，也没有任何东西防止再发第二次）。物理急停始终可用；这个脚本不是急停。

## 默认关闭，以及相关文件

| 内容                                   | 位置                                                                                                                                                                                                                                                      |
| -------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 开关（默认关）                         | `control.toml` 的 `[aeri] enabled = false`                                                                                                                                                                                                                |
| 用哪份 AERI 代码、哪套提示词档案、路径 | `site.toml` 的 `[aeri]`（档案 `harvest-5bc750ca` 已于 10 月 18 日在真机上验证，是默认；`bfdee2cf` 没有开跑前回位；未知版本拒绝托管，绝不猜）                                                                                                              |
| 就绪、准备                             | `levi/marvel0/aeri_ready.py`、`aeri_prep.py`、`aeri_leftovers.py`、`aeri_api.py`                                                                                                                                                                          |
| 托管、状态、按键                       | `levi/marvel0/aeri_run.py`、`aeri_state.py`、`aeri_screen.py`、`aeri_journal.py`、`aeri_run_api.py`、`hostchild.py`（`mode: "aeri"`）                                                                                                                     |
| 前端                                   | `autonomy-doc.ts`（文档与封闭集合）、`autonomy-logic.ts`（键何时可点）、`autonomy-api.ts`、`use-autonomy.ts`、`autonomy-keys.tsx`、`autonomy-run-card.tsx`、`autonomy-prepare.tsx`、`autonomy-summary.tsx`、`autonomy-step.tsx`、`autonomy-styles.css`，文案 `marvel0.autonomy.*` |

## 测试

测试读取后端自己的样本（`tests/marvel0/fixtures/aeri_run.sample.json`，以及由 `tests/marvel0/regen_aeri_ready_sample.py` 用真实代码生成的
`src/components/marvel0/__tests__/marvel0-aeri.samples.json`）和它的 Python 源码（路由、封闭的请求体模型、键表、常量、代码清单），
所以任何一边改了都会在这里失败。一次只跑一个文件（`bun test <文件>`；手臂控制器开着时不跑，并用 `nice -n 19 taskset`）：

- `autonomy-doc.test.ts`（文档对照封闭集合）、`autonomy-logic.test.ts`（键何时可点，用真函数、不注入替身）、
  `autonomy-contract.test.ts`（路由、请求体、常量、键表）、`autonomy-catalog.test.ts`（后端命名的每个代码在两种语言里都有文案；
  中文规则；没有任何文字自称急停）、`autonomy-styles.test.ts`；
- `autonomy-review2.test.tsx` 和 `autonomy-review-docs.json`：第二轮审查。json 里是审查者用真实后端函数录下的三份文档（重启后找回、Ctrl+C 没有回应的 D；
  刚找回时读到的同一个 D；站点文件损坏的一次运行），未经编辑；测试用它们跑页面（停止、运行中被关掉的开关、放行的表示项、D 屏幕的引用）；
- DOM：`autonomy-run.test.tsx`（样本里的每个状态、A 级和 B 级键、一次点击一个请求）、`autonomy-confirm.test.tsx`（C 级点击表示的全部项；确认语；键随提示变化；`pressKey` 本身）、`autonomy-poll.test.tsx`（读取频率、停靠条的监视、按需加载、边界）、
  `autonomy-chain.test.ts`（链条的运行节点跟随 D）、`autonomy-actions.test.tsx`（停止、其他键的提示行、
  终止和卡住的状态、在场信号、关闭时、中文）、`autonomy-prepare.test.tsx`（就绪、准备、启动、实时服务和残留单元）、
  `autonomy-page.test.tsx`（页面上的挂载）；
- `tests/marvel0/mutate_autonomy_ui.py` 在前端的临时副本里每次破坏一道门，并要求至少有一个测试失败（116 条；`MUTATE_CORES=16-19` 指定可用的核）。

每个状态的截图（1440 和 420 px，浅色和深色，英文和中文）用 rig-console 的截图工具
（`programs/rig-console/tools/shots/marvel0_shots.py`）在临时实例上拍摄，所有请求都由样本回答，不会碰到任何后端路由或机器人端口。

## 未验证

还没有在真机上跑过。在那之前没有验证的有：页面的 pty 和 `uv` 怎样把 Ctrl+C 与挂断传给 D；上表里的数字（1.5 秒、3 秒、5 秒、
2 秒、15 秒都是待测的猜测值）；表示项清单在档案已记录的版本之外的 AERI 代码上是否仍与 D 的文本一致（有测试把它们和每个档案的固定文本逐一对照，中英文都查）；固定代码在真机上的中文提示词措辞；实时服务经它自己的单元停止在真机上的表现；本地模式在真机上；以及 AERI 的日志分不出
这是本页上的点击还是终端里的按键（只有本页自己的点击记录能分出来）。

**复位策略之前的接管（`GRASP_ASSIST`）。** 运行窗口在复位泳道里显示状态 `GRASP_ASSIST`（“操作员接管：先抓取，再交给复位策略”），`human_assisted` 运行里灰显（永远不会进入）。对于用表单的 `grasp_assist` 开关准备的运行（[AERI 准备](MARVEL0_AERI_PREP.md)），且代码版本的档案有 `grasp_assist` 能力（`main-ab38c7b1` 或 `main-e72962fa`；**站点必须把 `site.toml` 里的 `[aeri] profile`、`pin_sha`、`worktree` 改成这个档案，这是操作员的决定，没有任何代码会替他做**），终端 D 等按键时自治卡片显示**接管的每个键一个按钮**：`x+`/`x-`、`y+`/`y-`、`z+`/`z-`（按本次运行的 `step_m` 走一小步，至多 2 cm，有界）、夹爪正转/反转（偏航键，绕竖直轴，单独一行“转动夹爪”）、闭合、抬升 2 cm、张开、交给复位策略、放弃（保持不动，不回位）。每个按钮带着它的字节（`x X y Y z Z r R c u o g a`，即 `grasp_assist.KEY_CHARS` 的字母；两个偏航按钮（`assist_yaw_pos`、`assist_yaw_neg`）只在终端 D 的键表列出它们时才显示，只有 `yaw_enabled: true` 的作业才有；`grasp_source: auto` 的作业没有人按键，见[流水线](AUTOMATIC_PIPELINE.zh-CN.md)）和双语标签，同一块里写明**这不是急停；手放在急停上**，并显示从 D 的等待行读出的实测夹爪开度和最近的持物事实。规则都有测试：

- **一次点击就是一个键**，走和其他键一样的按键路由：没有确认窗口、没有勾选框，一个字节，不重复（重复的 keydown 被取消；点击之后所有按钮关闭，直到 D 打印下一条等待行，那是新的提示；级别 B 的 1.5 秒延迟和 3 秒间隔仍然拦着每个键）。
- **只在这些条件下提供**：档案有这项能力、日志说状态是 `GRASP_ASSIST`、D 的最后一行是接管的等待行（用词来自档案的文字表，由 `tests/marvel0/regen_aeri_prompts.py` 生成）；别的档案、别的状态、键盘不在单键模式，都不提供；等待行之后只要出现不是 D 自己的行（页面不认识的行、没写完的行、别的程序的行如不带标签的 traceback 或 warning），也不提供：状态变成 `unknown`（`screen_drift`），接管的键除了放弃 `a`（级别 A：保持手臂不动并等人；终端 D 的其他提示都不读这个字节，由测试根据档案的表和档案提交处的源码固定）全部撤下，操作员不至于只剩 Stop。卡片只显示放弃按钮，并写明原因。D 在执行一个键时（它的回应行比最近的等待行新）状态是 `busy`/`assist_working`，手臂可能在动，没有键；只有从 D 最后一行起静默超过 20 秒（`ASSIST_QUIET_S`：稳定 5 秒 + 闭合等待 6 秒 + 余量；`ASSIST_SETTLE_S` 取 `main-ab38c7b1` 的 3 秒和 `main-e72962fa` 的 5 秒中较大的一个）才算冲突。
- **“交给复位策略”** 只有最近的持物事实是 `holding_candidate` 或 `holding_verified` 才可点（页面和后端都检查；AERI 一侧反正会拒绝）。按实测事实自动交接（`holding_fact`）不是按钮，也不是表单的值。
- 放弃不需要标签页在线和监视器为绿（像 `q`）；移动两者都要。交接之后卡片显示逆向循环；放弃之后的等待只提供“结束本次运行”（D 在那里拒绝 Enter）。

页面能写出的字节是封闭的表（`aeri_state.KEYS`、`ALL_BYTES`、路由里封闭的 `action` 列表）；接管只增加上面这十三个字母。离线演练卡（`physical_execution: false`）在路由和代码上都保持独立：有测试固定它的客户端只访问 `reset-harness` 路由，也不引入自治页的按键或运行客户端，并且它也点名接管的用词。这不是急停；手放在急停上。
