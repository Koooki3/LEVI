# The AERI preparation card of the marvel0 page

English first, Chinese after the line below. Backend: `levi/marvel0/aeri_prep.py` (the versioned port of `new_run.py`, the code
pin, the templates, run names, the check), `aeri_ready.py` (the passive readiness rows and the document), `aeri_leftovers.py` (what
an earlier run leaves behind, the two stops), `aeri_api.py` (routes), `site.py` and `control_site.py` (the `[aeri]` sections),
`aeri_activity.py` (how the rest of the product sees a hosted terminal D, below).
Tests: `tests/marvel0/test_marvel0_aeri_{site,prep,ready,leftovers,route,ready_sample,activity}.py` on the made-up machine
`tests/marvel0/marvel0_aeri_world.py` (the last on real `hostchild.py` and fake terminal D under real ptys); samples
`tests/marvel0/regen_aeri_ready_sample.py` (also `fixtures/aeri_stack_up_rows.json`); mutation sweeps
`tests/marvel0/mutate_aeri_prep.py` and `tests/marvel0/mutate_aeri_wiring.py`. Design record:
`LEVI/lab/levi-hub/programs/rig-console/reviews/aeri-page-design-20261021.md` (section 7, 8, 11). The hosted terminal D (keys, state,
Stop) is `docs/MARVEL0_AERI_RUN.md`; the whole step is `docs/MARVEL0_AUTONOMY.md`.

## What the card does

It is the part of Step 5 (Autonomy system) that gets an AERI run ready, **before** any terminal D exists. It starts nothing that
moves: no D, no client, no policy server. It reads the machine passively, writes one run folder, and offers two one-press stops (the page sends
the phrase). Nothing here is an emergency stop; the gates stop mistakes, not another program of the same account; the barriers
are Franka Desk and the physical emergency stop.

- **Off by default.** `lab/marvel0/control.toml` needs `[aeri] enabled = true` (the control file of `docs/MARVEL0_RUN.md`). A missing
  section is off; a malformed one (not a table, an unknown key, a value that is not a bool) is off **with the errors listed**, and
  never switches the `[stack]` or `[client]` switches off. A missing, unreadable or invalid control file is off.
- **Site section.** `lab/marvel0/site.toml` may hold `[aeri]` (`site.AERI_TEMPLATE` is the text to start from). A missing section is
  "not configured". A malformed one is "invalid" with the errors, and the rest of the site file stays valid. Keys: `profile` (default
  `harvest-5bc750ca`, the code that ran on the real robot on 18 Oct), `pin_sha` (8 to 40 hex digits; the worktree's HEAD must start
  with them), `worktree`, `runs_root`, `templates_root`, `rollout_root`, `openpi_root`, `levi_python`, `levi_bin`, and optional
  `console_lang` (`zh`), `uv_offline` (true), `tools_root` (`<runs_root>/../tools`), `local_model` (local mode is offered only
  with it). Every path is absolute, normalized and only of the characters `shlex.quote` leaves alone, so the command the page prints
  for a terminal is the very text it hosts.
- **Profile.** One profile per known AERI version (`aeri_state.PROFILES`: `harvest-5bc750ca`, `bfdee2cf`, `main-297a74c3`, `main-ab38c7b1`, `main-e72962fa`). An
  unknown profile, or a worktree whose four source files differ from the ones the profile was written from
  (`aeri_state.profile_matches`), is refused. A version is never guessed.

### `GET /api/levi/marvel0/aeri` (`levi.marvel0.aeri.v1`, cached one second)

`enabled`, `control`, `site`, `profile`, `profiles`, `limits`, `readiness`, `ready`, `readiness_sha256`, `prepared`, `live_service`,
`leftovers`, `confirm`, `notices`. Every row is `{code, level, text, params}`, level `ok`, `warn`, `refuse` or `unknown`;
**`unknown` refuses like `refuse`**; the card is `ready` only with rows and none refusing. Every row is read from a file, `/proc`,
`nvidia-smi` (query options), `systemctl --user show/list-units`, `git` (no optional lock) or a read-only view of another part of
the page. A source that fails makes its row `unknown`; it never fails the request.

**What a read costs.** A full read is one batch (`git` three times, `nvidia-smi`, `systemctl` twice, the stack and deploy views; every
source asked once; the product unit's stop timeout is one more `systemctl --user show`, kept for a minute) and the page asks every three seconds from every open tab while the arm controller may be running, so the read is
**light** (no process started, no folder scanned) whenever the rest cannot matter: with `[aeri] enabled = false` the document is the
switch and the site's facts (`readiness: []`, `ready: false`, no `prepared`, `live_service` and `leftovers` null, the profile without
`head` and `clean`); and while this page's own terminal D or evaluation client is on, one row says why (`no_other_aeri` or `no_e_run`,
`refuse`) and nothing else is asked, since the arm controller is up then and no start is possible. A probe of the hosted run that cannot
answer is not a light read (a full one; its rows are `unknown`). The two stops use the same light read to refuse (`d_active`,
`e_active`). The cache time (`aeri_ready.CACHE_S`) is one second, well under the page's three-second poll, so two tabs share one batch and
every poll sees what is now. **`warn` is for `aeri_ready.WARN_OK` only** (`stack_ready`, which can only be `warn` when the stack is up:
the gripper stack and the controller cannot be observed; and `unit_timeout`, which is `ok` or `warn` and nothing else): the start gate of the hosted run needs `snapshot()["ready"] is True` and refuses
a `warn` of any other row; `tests/marvel0/fixtures/aeri_stack_up_rows.json` is `snapshot()` on the made-up machine with the stack up,
not read and down, built from the real rows, to test that gate on.

| Row | Passes when |
| --- | --- |
| `aeri_enabled`, `product`, `aeri_site` | the control file switches AERI on; this is the product LEVI; the site section is valid |
| `code_pin` | the worktree is a git top folder, HEAD starts with `pin_sha`, `git status --porcelain` is empty |
| `profile_known`, `prompts_checked` | the profile is in the table; its four source files are the recorded ones |
| `templates_sha` | `job.base.yaml` and `binding.base.json` hash to their lines in `SOURCES.sha256` |
| `prepared`, `run_name_free` | a run prepared by this page is intact (below); its name is used by no rollout folder or AERI registry entry |
| `cameras_config` | the binding's `cameras.side` and `cameras.wrist` equal the site file's `[cameras]` view and wrist |
| `gpu_free`, `mem_available` | free GPU memory at least 9 GiB (external) or 19 GiB (local); `MemAvailable` at least 28 GiB |
| `gpu_lock_free`, `arm_lock_free` | nobody holds the GPU lock or the arm lock (`/proc/locks`; never taken) |
| `ports_free`, `live_service` | nothing listens on 8000, 8100, 8110; the live annotation service is not running |
| `no_e_run`, `no_policy_deploy`, `no_other_aeri` | no hosted evaluation client or session; this page has no policy server unit; no AERI run is alive |
| `no_aeri_unit_left`, `swap_logs_clean` | no `levi-aeri-vlm-*` or `levi-aeri-policy-*` unit exists; no policy-switch log is unfinished |
| `monitor_green`, `stack_ready` | the health file is fresh and not red; the arm and the robot server look up (the gripper stack and the controller cannot be observed, so this row shows `warn` at best) |
| `unit_timeout` | advice, never a condition (`ok` or `warn`): the user unit `levi-product.service` waits at least 150 s at a stop (`systemctl --user show levi-product.service --property=LoadState --property=TimeoutStopUSec`, read only, kept for a minute; `ok` too when the unit is not loaded or the wait is `infinity`); `warn` with the seconds when it waits less, because a direct `systemctl stop` or `restart` while a hosted D lives would cut its 7/7 wrap-up (`levi stop` is the sanctioned first step), or when the unit cannot be asked |

**The one `warn` that is not in `WARN_OK` (L2-STEP5-SIMPLIFY-1117).** When the only thing on 8000 is the policy server **this page deployed in step 4**, `ports_free` and `no_policy_deploy` are `warn`, each with `params.own_policy` set to the unit and a sentence that starting D stops it (and that it stays stopped if the start is then refused, so it may have to be deployed again in step 4), instead of `refuse`. The page's own unit is identified from the deploy record and view (`deploy.Supervisor.status`: state `ready` or `starting`, `can_stop`, a unit named `levi-aeri-policy-manual-marvel0-*` that `record.UNIT_RE` accepts, the listener on the port "ours" by that view's cgroup check, no client connected) and from the socket table (nothing else on 8000, 8100 or 8110); never from another process's `/proc`. `aeri_run._row_passes` lets a `warn` of these two rows pass only with `own_policy` naming such a unit. While it holds, the `gpu_free` row counts the server's reserved fraction (`gpu.server_holds_mib`) as free. A hand-started server, a listener the view calls foreign or cannot read, a second listener on 8100 or 8110, a unit with another name, a connected client or a view without a stop all keep the rows as they were (`refuse`).

The arm's pose is **not** read (it needs the robot server's port): "the arm is at home" stays a statement of the person's (sent with the press of Start) and the check
of AERI's own start gate. `readiness_sha256` covers each row's code and level, the profile, the AERI HEAD and the prepared run's
digests, **not** the numbers in `params`; the hosted run asks `aeri_ready.snapshot()` (always a fresh read) at its challenge and at its
start and needs the two to be equal.

### `POST .../aeri/prepare` (phrase `prepare aeri run`)

Body `{request_id, mode, task, rounds, steps, gripper_confirm_s, start_home, [reset_policy], [early_check], confirm}`. It needs: the switch on, the product LEVI, a valid site
section, a known profile, the pinned clean code, unchanged templates and a valid form (rounds 1 to 50, steps 1 to 3000,
gripper confirmation 1.0 to 10.0 s or null, task `[a-z0-9 ,.'-]{3,120}` with no edge space and a letter in it, `start_home` only for a
profile that has startup homing, local mode only with `local_model`, and the two optional step-5 keys below). Hardware rows do not gate preparing; they gate the start.

**The step-5 keys (`reset_policy`, `early_check`, `grasp_assist`; all off when absent).** Each is refused, never dropped, unless the pinned code version declares the capability in its profile (`capabilities.reset_policy`, `capabilities.early_check`, `capabilities.grasp_assist` in `aeri_prompts.json`, written by `tests/marvel0/regen_aeri_prompts.py`; the document's `profile` and `profiles` carry the flags). Today `harvest-5bc750ca` (the default) and `bfdee2cf` have none, `main-297a74c3` has `early_check`, and `main-ab38c7b1` (main's AERI code with the reverse reset role and the takeover, commit ab38c7b1) has all three; its profile also pins `levi/automatic/grasp_assist.py` and its key table. **Using these features means the site pins that profile: the operator switches `[aeri] profile`, `pin_sha` and `worktree` in `site.toml` to `main-ab38c7b1`, an AERI worktree at ab38c7b1 with a clean tree. That is the operator's decision; no code here changes the site file, and the default profile stays `harvest-5bc750ca`.** A refusal is `form_invalid` with the field and the reason `unsupported` (the code version lacks it), `template` (the site's step-5 template, below, lacks the block or is unusable), `type` or `range` (the job's own bounds), and no run folder is made.

- `reset_policy: true` renders `policies.reset.deployment`, `subtask.reverse_policy_role: reset` and `subtask.reset_prompts` into `job.yaml`, and `policies.reset` plus `policy_swap.services.reset` into `binding.json` (the service is `integrations/policy_loader`, [Policy loader service](POLICY_LOADER.md)). `RUN.json` and `prepared` then carry `reset_policy: true`.
- `early_check` is `null` (off) or an object with any of `on_events` (true), `event_types` (`["gripper_open"]`, the only type the form offers), `settle_steps` (8), `every_steps` (60, or `null` for no interval fallback) and `max_checks` (3); a key left out takes the value in brackets (design R4 b), and the job's own bounds apply (`every_steps` at least 40, one trigger at least). It renders `subtask.early_check` into the job, and, when `on_events` is true, the site's `signal_events` declaration into the binding. The step's early end is judged by AERI's own VLM (`done_when`, then `early_check`) and stays "automatic, unreviewed". The event source is the **measured** gripper position (`robot_state.gripper_position`): a declaration whose gripper channel is the commanded value, or that has none, is refused.

- `grasp_assist: true` (a bool and nothing else; off by default) is the bounded takeover before the reset policy. It needs the capability **and** `reset_policy: true` (otherwise `form_invalid`, field `grasp_assist`, reason `unsupported`, with `detail: needs_reset_policy` in the second case). It renders `subtask.grasp_assist` into `job.yaml` from the `grasp_assist` block of the step-5 template (below), with `enabled: true` and, for the default operator source, `grasp_source: operator` and `handoff: operator` written by the page. The automatic source below instead uses `handoff: holding_fact`; a template carrying `handoff` or `grasp_source` is refused because the page owns that choice. The binding is that of the reset-policy run. `RUN.json` and `prepared` carry `grasp_assist: true` only when asked; a form without it, or with `reset_policy` alone, is byte for byte what it was (job, binding, `RUN.json`, the request fingerprint).
- `grasp_source` (`"operator"` by default, or `"auto"`; RELAXED[2026-11-19]) says who grasps in the takeover. `auto` needs `grasp_assist: true`, the capability `auto_grasp` (a profile of a code version that has the automatic grasp, `subtask.unattended` and the VLM wake) and a template block with `grasp_height`; it writes `grasp_source: auto` with `handoff: holding_fact` and the template's optional automatic-grasp keys (`grasp_height`, `yaw_enabled`, `yaw_step_rad`, `max_yaw_rad`, `auto_max_retries`, `locator_coords`, `grasp_pixel`). Refused, never dropped: `form_invalid`, field `grasp_source`, reason `type` or `unsupported` (detail `needs_grasp_assist` or `no_grasp_height`).
- `unattended: true` (a bool; off by default; RELAXED[2026-11-19]) writes `subtask.unattended: true`: the inventory as the VLM read it and every round released without a key. It needs the capability `auto_grasp` (`form_invalid`, field `unattended`, reason `unsupported`), independently of the reset-policy and grasp-assist switches.

The prepare form of the AERI card shows the first two as switches under "Home the arm" (**on by default where the pinned code version has the capability**, read from `profile.reset_policy` and `profile.early_check` of the document; off and disabled with a one-line reason where it lacks it), the early check with its numbers while it is on; a third switch, "Take over the grasp myself before the reset policy", is on by default exactly when `profile.grasp_assist` and the reset policy switch are on, and disabled otherwise (turning the reset policy off turns it off). The form's other starting values are the mode **local** (**external** when `limits.modes` lacks `local`, a site without `local_model`) and "home the arm first" **on** where the profile has the startup home (2026-11-17: the first real run was prepared with the home off, whose start pose was refused at 111.8 mm, and in external mode by a slip of the form); rounds, steps and the gripper wait are unchanged. Where `profile.auto_grasp` is true, grasp source appears with the takeover and defaults to automatic; the unattended switch is always visible independently and defaults on. Turning it off requires a person to confirm the inventory and release rounds, including with reset and takeover off. A switch the version stops offering is not sent. The prepared summary reads the saved run, including its profile, grasp source, unattended choice and the on/off state of reset, takeover and early checks; editing the next form does not change it.

The actual FastAPI `PrepareBody` accepts `grasp_source` and strict boolean `unattended`. Absent/default `grasp_source: "operator"` and `unattended: false` are omitted before computing the request fingerprint, so earlier request IDs still replay. `RUN.json` records only the nondefault `grasp_source: "auto"` and `unattended: true`; old files stay unchanged. `prepared` reads missing fields as operator for an enabled takeover (otherwise null), and attended (`false`).

**The step-5 template `step5.base.json`.** An optional third template next to `job.base.yaml` and `binding.base.json`, listed in `SOURCES.sha256` like them, read only for a form that asks for one of the keys (a site without it prepares every other run as before; one that does not match its line, or is there but cannot be read as a regular file, is `templates_changed`). Exactly `schema` (`levi.marvel0.aeri_step5_template.v1`) and, each optional, `reset` (`deployment` {`checkpoint_id`, `config`, `checkpoint_dir`}, `endpoint` {`host` 127.0.0.1, `port`}, `service` {`unit` `levi-aeri-policy-reset`, `argv` with `--port` the endpoint's, `working_directory`, `mem_fraction`}, `prompts` the list of `<pick words>|<place words>|<task>` entries, none with leading or trailing spaces, since the job writes them as plain YAML scalars) `signal_events` (the whole `levi.aeri.signal_events.binding.v1` object) and `grasp_assist` (exactly `step_m`, `max_steps`, `max_travel_m`, `follow_error_m`, `max_follow_misses` and `holding_band`, in the formats of the job's `subtask.grasp_assist`: real numbers and whole numbers, never a bool or text, `step_m` at most 0.02, `holding_band` a list of `<object words>|<lo>|<hi>` entries, one per object; checked by the job's own model and by the takeover's own parser before a folder is made; read only for a form that asks for `grasp_assist`, so a broken block blocks no other run). The reset port may be neither the forward policy's port of `binding.base.json` nor the subtask VLM's (8100). The page owns these job keys: a `job.base.yaml` that already holds `subtask.grasp_assist`, `reverse_policy_role`, `reset_prompts` or `early_check` is refused whatever the form asks (`templates_changed`, `which: ["job.base.yaml"]`, reason `has_<key>`), so RUN.json can never say a switch is off while the job turns it on. `tests/marvel0/fixtures/aeri_templates/step5.base.json` is an example; the site's own lives in the maintainer's `lab/` and is not part of this repository.

It is `new_run.py` as a function (same substitutions, same files, same `execute` string for the same worktree; the first line of
`job.yaml` names the page instead of the script). It writes **only** `<runs_root>/<name>/` (`job.yaml`, `binding.json`, `check.json`,
`RUN.json`, `queue/` in external mode) and the page's folder `<workspace>/marvel0/aeri_prep/` (`record.json`, `requests/`,
`history.jsonl`). The name is `aeri-<date>-ext|loc-rNN`, the first number used in none of: the runs folder, `<rollout_root>/.aeri/runs`,
`~/.levi-aeri/runs`, this page's record; the folder is made with `mkdir` (a name taken in between is skipped). It then runs
`aeri.py check` of the pinned worktree (`nice -n 19`, 60 s, an environment of `PYTHONPATH`, `PYTHONDONTWRITEBYTECODE`, `PATH`
and nothing else) and needs `plan_sha256`, `binding_sha256`, `reset_strategy == "subtask_loop"`, `hardware_verified == false`; on any failure
the folder is removed. `RUN.json` is written last and adds to `new_run.py`'s keys: `profile`, `start_home`, `gripper_confirm_s`,
`prepared_at`, `prepared_by`, `files_sha256` and `templates_sha256` (and, only for a run that asks for them, `reset_policy`, `early_check`, `grasp_assist`, `grasp_source: "auto"`, `unattended: true` and `templates_sha256.step5`). `prepared` in the document reads it again each time and lists
`problems` (`run_json_missing`, `files_changed`, `code_changed`, `profile_changed`, `digest_missing`); only an intact run can be started.
Preparing does not take the machine-wide run lock (a running client's keys must not wait a minute for a check).

### The two stops

`POST .../aeri/live/stop` (phrase `stop live service`) runs `systemctl --user stop` for the unit of the site file's `[live] unit` (only a
`levi-live*.service`, never `levi-product`; environment `PATH`, `HOME`, `USER`, `LANG`, `XDG_RUNTIME_DIR`, `DBUS_SESSION_BUS_ADDRESS`
only, no `LEVI_*`), 210 s, and then **reads the unit again**: it succeeds only if the service is no longer running, whatever the exit
code said; the words of the command come back as they are. Why a unit and not `levi live stop` (decision O-6, 22 Oct): the product's own
live-service stop (`levi/live/service_control.py`) stops a service its unit runs this way; the unit's `ExecStop` is `levi live stop` with
the live workspace spelt out, and `TimeoutStopSec=180` bounds the wait and ends what is left of its cgroup; the card reads the unit's state
before and after, so the answer is the state observed. `levi live stop` without `--workspace` finds its service by the workspace of the last
one started with the same home: for another it says "not running" and exits 0 with the service still up. `levi_bin` of the site section is
therefore not used by the stop any more (it stays a required key so that existing site files stay valid).
`POST .../aeri/leftovers/stop` (phrase `stop leftover aeri units`) runs `systemctl --user stop` for each `levi-aeri-vlm-*` and
`levi-aeri-policy-*` **service**, never a `levi-aeri-policy-manual-*` unit (a policy server started by hand may be serving a robot), never a
scope, never the evaluation client's or the hosted terminal's. Both hold the machine-wide run lock for their short time, and both
refuse while an AERI run is alive, a hosted evaluation client or session is on, the arm lock is held (the leftovers also while the
GPU lock is held), or any of that cannot be read. A stop that fails is not remembered: the same request may be sent again.

### How the rest of the product sees a hosted terminal D (`aeri_activity.py`)

- **`levi stop`, the core's stop route and the restart by the workspace manual's R6** read `levi.activity.running_jobs()`. It lists
  `marvel0-aeri` (id = the run id, pid = the launcher's, `hosted: true`) from the run record on disk (`<workspace state>/marvel0/aeri/record.json`)
  and the identity (start time and boot) of the launcher's pid, and in the same way the hosted evaluation client (`marvel0-client`, `<workspace state>/marvel0/run/record.json`),
  **read only and never through the pages' supervisors**: their take-over sends a SIGINT to a D (and freezes a client) that lost its keyboard, which is right in a
  restarted service and wrong in a `levi stop` process that merely asks. A record that cannot be read
  is listed (`record-unreadable`), not taken for "no run" (and the page's own gates, `aeri_run_api.active()` and so E's start, the deploy and the arm stack, count it as a D too).
  `levi stop` therefore refuses while a D runs (`--wait` waits for the person to end it), as it does
  for a pool export. The setup guard does **not** list it among "product jobs" while the arm controller is on: a `hosted` row is the robot session itself, not a worker job
  (it used to warn "product jobs run while the arm controller is active: marvel0-aeri" for every session).
- **The service's start** adopts a D that outlived the previous service (`aeri_run_api.adopt_on_start`: one Ctrl+C, then watched). **Its shutdown** (`levi stop
  --force`, `systemctl stop levi-product`, a restart) first sends a hosted D the Stop a person presses (`Supervisor.stop`, once; a D that was stopped already
  is only waited for) and waits up to 130 s for its 7/7 wrap-up; never a bare kill. What is left after the wait is the launcher's hang-up chain (SIGINT, 3 s,
  SIGKILL) when the pty closes with the process. **The unit `levi-product.service` must have `TimeoutStopSec` of at least 150 s**, or systemd ends the service
  in the middle of that wait (with the old 15 s: the core killed 15 s in, a second SIGINT into D's wrap-up, SIGKILL 3 s later). **`levi stop` is the sanctioned first step and refuses while D lives**;
  a direct `systemctl --user stop` or `restart` with D alive **cuts D's 7/7 wrap-up** and leaves its units behind unless the unit has the 150 s. The readiness card's `unit_timeout` row (`warn`, never refuses)
  says when the installed unit has less. A core that does not own the run (another live core's) returns from the shutdown at once; it holds no pty of it, so no hang-up chain follows from it.
- **The evaluation client's start check** (`no_aeri`) refuses from the click that starts a hosted D (D takes the arm lock only after its phrase); a probe that
  fails is `unknown`, which refuses. **The policy-server deploy** is refused with `aeri_run_live` (the hosted run's id) while a hosted D is on.
- **The start gate's mechanical check** (`aeri_activity.hosted_visible_to_activity`): before a launch, the real `running_jobs` must list a canary record of this
  process in a throw-away workspace and the record folder must be one it would read; after the launch bookkeeping, `running_jobs` must list this run id. A start
  whose D `levi stop` could not see is refused (or, after the launch, stopped).

### Writes

All three are a person's (`person_only`, a Bearer credential is refused; an agent never calls them), closed strict bodies, a
`request_id` that is answered again and never acted on twice (also after a restart), and one write at a time (`busy`). Errors have the
shape of `errors.fail`: `aeri_disabled`, `aeri_unconfigured`, `not_product`, `profile_unknown`, `code_pin_mismatch`, `templates_changed`,
`run_name_taken`, `check_failed`, `form_invalid`, `start_home_unsupported`, `confirm_required`, `request_id_invalid`, `request_id_used`,
`busy`, `lock_unusable`, `state_dir_unusable`, `d_active`, `e_active`, `arm_in_use`, `gpu_in_use`, `state_unreadable`,
`live_stop_failed`, `stop_failed`.

## Checks and what is not verified

`uv run --no-sync python tests/marvel0/regen_aeri_ready_sample.py` rewrites the sample files; their test fails and says so when they
differ. `uv run --no-sync python tests/marvel0/mutate_aeri_prep.py` and `.../mutate_aeri_wiring.py` remove one gate at a time in a copy and need every mutation killed.
One test runs the real `new_run.py` of the workspace next to the port on the same inputs (skipped when the file is absent).
**Not verified on the real machine:** `systemctl --user stop levi-live.service` called from the product (no run of it was made); `levi stop` and the lifespan
shutdown against a real hosted D (the tests use the fake D under real ptys); the 130 s orderly end under the unit's `TimeoutStopSec`; `nvidia-smi`, `systemctl`
and `git` outputs on other machines; `stack_ready` against a running stack. The first real use is staged with the owner present.

---

# marvel0 页面的 AERI 准备卡

先英文，后中文。后端：`levi/marvel0/aeri_prep.py`（`new_run.py` 的带版本移植、代码固定、模板、运行名、只读检查）、
`aeri_ready.py`（被动就绪行与文档）、`aeri_leftovers.py`（上次运行的残留与两个停止动作）、`aeri_api.py`（路由）、`site.py` 与
`control_site.py`（`[aeri]` 两个段）、`aeri_activity.py`（产品其余部分如何看见托管的终端 D，见下）。测试、样本与变异检查的位置见上文（另有
`test_marvel0_aeri_activity.py`、`fixtures/aeri_stack_up_rows.json`、`mutate_aeri_wiring.py`）。设计记录：
`LEVI/lab/levi-hub/programs/rig-console/reviews/aeri-page-design-20261021.md`（第 7、8、11 节）。托管终端 D（按键、状态、停止）见
`docs/MARVEL0_AERI_RUN.md`，整个步骤见 `docs/MARVEL0_AUTONOMY.md`。

## 这张卡做什么

它是第 5 步（自主系统）里把一次 AERI 运行准备好的部分，发生在任何终端 D 出现**之前**。它不启动任何会动的东西：不启动 D、客户端或策略服务。
它被动读取机器状态，写一个运行文件夹，并提供两个点一下就执行的停止动作（短语由页面发送）。这里没有任何东西是急停；这些门只防误操作，防不了同一账号下的其他程序；
真正的屏障是 Franka Desk 和物理急停。

- **默认关闭。** 控制文件 `lab/marvel0/control.toml` 需要 `[aeri] enabled = true`。没有这一段就是关；这一段写坏了（不是表、有未知键、值不是布尔）也是关，
  并列出错误，且不会连带关掉 `[stack]` 或 `[client]` 的开关。控制文件缺失、读不了或无效，都是关。
- **站点文件的段。** `lab/marvel0/site.toml` 可以有 `[aeri]`（起步文本是 `site.AERI_TEMPLATE`）。没有这一段是“未配置”；写坏了是“无效”并列出错误，
  站点文件其余部分仍然有效。键：`profile`（默认 `harvest-5bc750ca`，即 10 月 18 日在真机上跑过的代码）、`pin_sha`（8 到 40 位十六进制，工作树的 HEAD 必须以它开头）、
  `worktree`、`runs_root`、`templates_root`、`rollout_root`、`openpi_root`、`levi_python`、`levi_bin`，以及可选的 `console_lang`（默认 `zh`）、`uv_offline`（默认真）、
  `tools_root`（默认 `<runs_root>/../tools`）、`local_model`（有它才提供本地模式）。所有路径都必须是绝对、规范化、且只含 `shlex.quote` 不会改动的字符，
  这样页面给终端打印的指令和它托管的是同一段文字。
- **提示词档案。** 每个已知的 AERI 版本一个档案（`aeri_state.PROFILES`：`harvest-5bc750ca`、`bfdee2cf`、`main-297a74c3`、`main-ab38c7b1`、`main-e72962fa`）。档案未知，或工作树的四个源文件与档案所依据的不一致
  （`aeri_state.profile_matches`），一律拒绝。版本从不靠猜。

### `GET /api/levi/marvel0/aeri`（`levi.marvel0.aeri.v1`，缓存一秒）

字段见上文。每一行是 `{code, level, text, params}`，级别为 `ok`、`warn`、`refuse`、`unknown`；**`unknown` 与 `refuse` 一样拒绝**；只有有行且没有一行拒绝时，整张卡才是 `ready`。
每一行都来自文件、`/proc`、`nvidia-smi`（只用查询选项）、`systemctl --user show/list-units`、`git`（不取可选锁）或页面其他部分的只读视图；某个来源失败只会让对应行变成 `unknown`，
不会让请求失败。各行的通过条件见上面的表。

**一次读取的代价。** 完整读取是一批进程（`git` 三次、`nvidia-smi`、`systemctl` 两次，加栈与部署两个视图；每个来源只问一次；产品单元的停止超时是多出的一次 `systemctl --user show`，缓存一分钟），而页面在每个打开的标签页里每三秒问一次，
机械臂控制器可能正在运行。所以凡是其余信息无关紧要时，读取都是**轻量**的（不起进程、不扫文件夹）：`[aeri] enabled = false` 时文档只有开关和站点的事实
（`readiness: []`、`ready: false`、没有 `prepared`、`live_service` 与 `leftovers` 为 null、档案里没有 `head` 和 `clean`）；本页自己的终端 D 或评测客户端在用时，只给出一行说明原因
（`no_other_aeri` 或 `no_e_run`，`refuse`），不再问别的，因为那时控制器已经在运行、也不可能开始。托管运行的探针答不出来时不算轻量读取（走完整读取，各行为 `unknown`）。
两个停止动作用同一个轻量读取来拒绝（`d_active`、`e_active`）。缓存时间（`aeri_ready.CACHE_S`）是一秒，远小于页面三秒的轮询，两个标签页共用一批，
每次轮询都看到当下的状态。**`warn` 只属于 `aeri_ready.WARN_OK`**（`stack_ready`，栈起来时它只能是 `warn`：夹爪栈和控制器无法观察；以及 `unit_timeout`，它只会是 `ok` 或 `warn`）：托管运行的开始门要求
`snapshot()["ready"] is True`，并拒绝其他任何行上的 `warn`；`tests/marvel0/fixtures/aeri_stack_up_rows.json` 是在虚构机器上栈已起、未读到、已停三种情况下的 `snapshot()`，
由真实的行生成，用来测试这道门。

**不在 `WARN_OK` 里的那一种 `warn`（L2-STEP5-SIMPLIFY-1117）。** 当 8000 上只有**本页在第 4 步部署的策略服务**时，`ports_free` 和 `no_policy_deploy` 不再是 `refuse`，而是 `warn`：`params.own_policy` 写着该单元，句子说明启动 D 会先停掉它（以及随后启动被拒绝时它仍是停止状态，可能要回第 4 步重新部署）。本页自己的单元由部署记录和视图（`deploy.Supervisor.status`：状态 `ready` 或 `starting`、`can_stop`、单元名符合 `record.UNIT_RE` 的 `levi-aeri-policy-manual-marvel0-*`、该视图按 cgroup 判断端口上的监听属于它、没有客户端连着）以及 socket 表（8000、8100、8110 上没有别的监听）认定，绝不读别的进程的 `/proc`。`aeri_run._row_passes` 只在 `own_policy` 写着这样的单元时才放行这两行的 `warn`。此时 `gpu_free` 把该服务保留的显存比例（`gpu.server_holds_mib`）算作空闲。手工起的服务、视图认为不是它的或读不出的监听、8100 或 8110 上的第二个监听、别的单元名、有客户端连着、视图不给停止，都保持原来的 `refuse`。

机械臂位姿**不读**（那需要连机器人服务端口）：“臂在 home”仍是人的一项表示（点“启动”时一并发送），再由 AERI 自己的起始门兜底。`readiness_sha256` 覆盖每行的 code 与 level、档案、AERI 的 HEAD 和已准备运行的摘要，
**不含** `params` 里的数字；托管运行在挑战和开始时各调一次 `aeri_ready.snapshot()`（总是新读），两次必须相等。

### `POST .../aeri/prepare`（短语 `prepare aeri run`）

请求体 `{request_id, mode, task, rounds, steps, gripper_confirm_s, start_home, [reset_policy], [early_check], confirm}`。需要：开关已开、产品 LEVI、有效的站点段、已知档案、固定且干净的代码、未被改动的模板、有效的表单（轮数 1 到 50，步数 1 到 3000，夹爪确认 1.0 到 10.0 秒或空，
任务文本 `[a-z0-9 ,.'-]{3,120}` 且首尾无空格并含字母，`start_home` 只对有开跑回位的档案开放，本地模式只在有 `local_model` 时开放，以及下面两个可选的第 5 步键）。硬件行不限制准备，只限制开始。

**第 5 步的键（`reset_policy`、`early_check`、`grasp_assist`，缺省都关）。** 固定的代码版本必须在档案里声明这项能力（`aeri_prompts.json` 的 `capabilities.reset_policy`、`capabilities.early_check`、`capabilities.grasp_assist`，由 `tests/marvel0/regen_aeri_prompts.py` 生成；文档的 `profile`、`profiles` 带这些标志），否则直接拒绝，不会悄悄丢掉。现在 `harvest-5bc750ca`（默认）和 `bfdee2cf` 都没有，`main-297a74c3` 有 `early_check`，`main-ab38c7b1`（main 的 AERI 代码，带逆向复位角色和接管，提交 ab38c7b1）三项都有；它的档案还固定了 `levi/automatic/grasp_assist.py` 及其按键表。**要用这些功能，站点必须改用这个档案：由操作员把 `site.toml` 里的 `[aeri] profile`、`pin_sha`、`worktree` 改成 `main-ab38c7b1` 和一个停在 ab38c7b1、工作树干净的 AERI 工作树。这是操作员的决定；本仓库的代码不会改站点文件，默认档案仍是 `harvest-5bc750ca`。**拒绝是 `form_invalid`，带字段和原因：`unsupported`（代码版本没有）、`template`（站点的第 5 步模板（见下）缺这一块或不可用）、`type` 或 `range`（作业自己的取值范围），且不留运行文件夹。

- `reset_policy: true` 把 `policies.reset.deployment`、`subtask.reverse_policy_role: reset`、`subtask.reset_prompts` 写进 `job.yaml`，把 `policies.reset` 和 `policy_swap.services.reset` 写进 `binding.json`（服务是 `integrations/policy_loader`，见 [Policy loader service](POLICY_LOADER.md)）。`RUN.json` 和 `prepared` 随后带 `reset_policy: true`。
- `early_check` 为 `null`（关）或一个对象，可含 `on_events`（真）、`event_types`（`["gripper_open"]`，表单只提供这一种）、`settle_steps`（8）、`every_steps`（60，`null` 表示不要定时兜底）、`max_checks`（3）；没写的键取括号里的值（设计 R4 b），并受作业自己的范围约束（`every_steps` 至少 40，至少要有一个触发）。它把 `subtask.early_check` 写进作业；`on_events` 为真时，还把站点的 `signal_events` 声明写进 binding。这一步的提前结束由 AERI 自己的 VLM 判定（`done_when`，再 `early_check`），仍标“自动、未复核”。事件来源是**实测**夹爪开度（`robot_state.gripper_position`）：夹爪通道是指令值、或根本没有夹爪通道的声明，一律拒绝。

- `grasp_assist: true`（只能是布尔值，缺省关）是复位策略之前的有界接管。它既要有这项能力，**也**要 `reset_policy: true`（否则 `form_invalid`，字段 `grasp_assist`，原因 `unsupported`；第二种情况另带 `detail: needs_reset_policy`）。它把 `subtask.grasp_assist` 写进 `job.yaml`，数值来自第 5 步模板（见下）的 `grasp_assist` 块，`enabled: true` 由页面写；缺省人工来源时还写 `grasp_source: operator`、`handoff: operator`。下面的自动来源则写 `handoff: holding_fact`；模板里带 `handoff` 或 `grasp_source` 仍会被拒，这两项由页面控制。binding 与只用复位策略的运行相同。只有请求了它，`RUN.json` 和 `prepared` 才带 `grasp_assist: true`；不请求它、或只请求 `reset_policy` 的表单，作业、binding、`RUN.json`、请求指纹都与原来逐字节相同。
- `grasp_source`（缺省 `"operator"`，或 `"auto"`；RELAXED[2026-11-19]）说明接管里谁来抓。`auto` 需要 `grasp_assist: true`、能力 `auto_grasp`（代码版本有自动抓取、`subtask.unattended` 和 VLM 唤醒的档案）和带 `grasp_height` 的模板块；它写 `grasp_source: auto`、`handoff: holding_fact` 和模板里可选的自动抓取键（`grasp_height`、`yaw_enabled`、`yaw_step_rad`、`max_yaw_rad`、`auto_max_retries`、`locator_coords`、`grasp_pixel`）。拒绝而不丢弃：`form_invalid`，字段 `grasp_source`，原因 `type` 或 `unsupported`（detail 为 `needs_grasp_assist` 或 `no_grasp_height`）。
- `unattended: true`（布尔值，缺省关；RELAXED[2026-11-19]）写 `subtask.unattended: true`：清单按 VLM 读到的采用，每轮不按键直接放行。需要能力 `auto_grasp`（否则 `form_invalid`，字段 `unattended`，原因 `unsupported`），不依赖复位策略或接管开关。

AERI 卡片的准备表单把前两者显示为“回位”开关下面的两个开关（固定的代码版本有这项能力时**默认开**，读文档里的 `profile.reset_policy`、`profile.early_check`；没有时关闭、置灰并给一行原因），提前完成判断打开时才显示它的数值；第三个开关“复位策略之前由我接管抓取”恰在 `profile.grasp_assist` 和复位策略开关都开时默认开，否则置灰（关掉复位策略同时关掉它）。表单的其他起始值：模式默认**本地**（`limits.modes` 没有 `local`、即站点没有 `local_model` 时为**外部**），“先回位”在档案有开跑回位时默认**开**（2026-11-17 第一次真机：表单起始为关，起始位姿在 111.8 mm 处被拒；又误选了外部模式）；轮数、步数、夹爪等待不变。有 `profile.auto_grasp` 时，抓取来源随接管显示并默认自动；无人值守开关独立显示并默认开。关闭后要人工确认盘点、逐轮放行，复位与接管都关时也可这样选。版本不再提供时，开关不会发出。已准备运行的摘要读取保存结果，列出档案、抓取来源、无人值守，以及复位、接管和提前判断的开关状态；改下一次表单不会改变这份摘要。

实际 FastAPI `PrepareBody` 接收 `grasp_source` 和严格布尔值 `unattended`。缺省或显式默认的 `grasp_source: "operator"`、`unattended: false` 在计算请求指纹前省略，旧请求 ID 仍可重放。`RUN.json` 只新增非默认的 `grasp_source: "auto"` 和 `unattended: true`，旧文件不改。`prepared` 将缺字段读为：有接管时人工来源，否则 null；有人值守（`false`）。

**第 5 步模板 `step5.base.json`。** `job.base.yaml`、`binding.base.json` 旁边的可选第三个模板，和它们一样列在 `SOURCES.sha256` 里；只有表单要这些键之一时才读（没有它的站点，其余运行照旧；与对应行不符、或文件在但不能作为普通文件读出，就是 `templates_changed`）。键只有 `schema`（`levi.marvel0.aeri_step5_template.v1`）和各自可选的 `reset`（`deployment` {`checkpoint_id`、`config`、`checkpoint_dir`}、`endpoint` {`host` 127.0.0.1、`port`}、`service` {`unit` 为 `levi-aeri-policy-reset`、`argv`（其 `--port` 等于 endpoint 的端口）、`working_directory`、`mem_fraction`}、`prompts`：`<拿取物体的词>|<放置位置的词>|<任务>` 条目的列表，首尾不能有空格，因为 job 把它们写成不带引号的 YAML 标量）`signal_events`（完整的 `levi.aeri.signal_events.binding.v1` 对象）和 `grasp_assist`（恰好 `step_m`、`max_steps`、`max_travel_m`、`follow_error_m`、`max_follow_misses`、`holding_band`，格式同作业的 `subtask.grasp_assist`：实数和整数，不能是布尔值或文本，`step_m` 至多 0.02，`holding_band` 是 `<物体的词>|<下限>|<上限>` 条目的列表，每个物体一条；建文件夹之前由作业自己的模型和接管自己的解析器检查；只有表单要 `grasp_assist` 时才读，所以坏了的块不会挡其他运行）。复位端口不能等于 `binding.base.json` 里正向 policy 的端口，也不能等于子任务 VLM 的端口（8100）。这些作业键归页面所有：`job.base.yaml` 里已经有 `subtask.grasp_assist`、`reverse_policy_role`、`reset_prompts` 或 `early_check` 时，不论表单要什么都拒绝（`templates_changed`，`which: ["job.base.yaml"]`，原因 `has_<键>`），所以 RUN.json 不会写着开关关、作业却把它打开。`tests/marvel0/fixtures/aeri_templates/step5.base.json` 是一个例子；站点自己的那份在维护者的 `lab/` 里，不属于本仓库。

它就是写成函数的 `new_run.py`（同样的替换、同样的文件、同一工作树下同样的 `execute` 字符串；`job.yaml` 第一行写的是页面而不是脚本）。只写 `<runs_root>/<名>/`
（`job.yaml`、`binding.json`、`check.json`、`RUN.json`，外部模式还有 `queue/`）和页面自己的文件夹 `<工作区>/marvel0/aeri_prep/`。名字是 `aeri-<日期>-ext|loc-rNN`，取在
运行文件夹、`<rollout_root>/.aeri/runs`、`~/.levi-aeri/runs` 和本页记录四处都没用过的第一个编号；用 `mkdir` 创建，中途被占用就跳过。随后用固定工作树运行只读的 `aeri.py check`
（`nice -n 19`、60 秒、环境只有三个变量），要求 `plan_sha256`、`binding_sha256`、`reset_strategy == "subtask_loop"`、`hardware_verified == false`；任何失败都会删掉刚建的文件夹。
`RUN.json` 最后写，并在 `new_run.py` 的键之外增加 `profile`、`start_home`、`gripper_confirm_s`、`prepared_at`、`prepared_by`、`files_sha256`、`templates_sha256`（只有要求了对应选项的运行，才另有 `reset_policy`、`early_check`、`grasp_assist`、`grasp_source: "auto"`、`unattended: true` 和 `templates_sha256.step5`）。文档里的 `prepared`
每次都重新读取并列出 `problems`；只有完好的运行才能开始。准备不占用全机运行锁（正在跑的客户端的按键不该为一次检查等一分钟）。

### 两个停止动作

`POST .../aeri/live/stop`（短语 `stop live service`）对站点文件 `[live] unit` 的单元执行 `systemctl --user stop`（只接受 `levi-live*.service`，绝不碰 `levi-product`；
环境只有 `PATH`、`HOME`、`USER`、`LANG`、`XDG_RUNTIME_DIR`、`DBUS_SESSION_BUS_ADDRESS`，没有任何 `LEVI_*`），超时 210 秒，然后**重新读取单元状态**：不管退出码是什么，
只有服务确实不再运行才算成功；命令的输出原样带回。为什么用单元而不是 `levi live stop`（决定 O-6，10 月 22 日）：产品自己的实时服务停止（`levi/live/service_control.py`）对单元运行的服务就是这样停的；
单元的 `ExecStop` 就是写明了实时工作区的 `levi live stop`，`TimeoutStopSec=180` 限定等待时间并清掉 cgroup 里剩下的进程；这张卡在前后都读单元状态，所以答案就是观察到的状态。
不带 `--workspace` 的 `levi live stop` 按“用同一个 home 最近启动的那个服务的工作区”找服务：对另一个工作区的服务它会说“没有在运行”并以 0 退出，服务仍然开着。
因此站点段的 `levi_bin` 不再被停止动作使用（仍是必填键，免得已有的站点文件失效）。
`POST .../aeri/leftovers/stop`（短语 `stop leftover aeri units`）对每个 `levi-aeri-vlm-*` 和 `levi-aeri-policy-*` **服务**执行 `systemctl --user stop`，**绝不**碰
`levi-aeri-policy-manual-*`（手工起的策略服务可能正在服务机器人）、绝不碰 scope、绝不碰评测客户端或托管终端的单元。两者都在短时间内持全机运行锁，
并在以下任一情况拒绝：AERI 运行存活、托管评测客户端或会话在用、臂锁被持有（残留清理还要求 GPU 锁空闲），或这些读不出来。失败的停止不会被记成答案，可以用同一请求重发。

### 产品其余部分如何看见托管的终端 D（`aeri_activity.py`）

- **`levi stop`、核心的停止路由和工作区手册 R6 的重启**都读 `levi.activity.running_jobs()`。它从磁盘上的运行记录（`<工作区状态>/marvel0/aeri/record.json`）和启动器 pid 的身份（启动时刻与开机标识）
  列出 `marvel0-aeri`（id 是运行号，pid 是启动器的，`hosted: true`），同样列出托管的评测客户端（`marvel0-client`，`<工作区状态>/marvel0/run/record.json`），
  **只读，绝不经过页面的 supervisor**：它们的接管会给失去键盘的 D 发 SIGINT（并冻结客户端），这在重启后的服务里是对的，
  在只是来问一句的 `levi stop` 进程里是错的。读不出来的记录也会被列出（`record-unreadable`），而不是当作“没有运行”。所以 D 在运行时 `levi stop` 会拒绝（`--wait` 等人结束它），
  和对池导出一样（页面自己的门，`aeri_run_api.active()`，以及由它而来的 E 的启动、部署、臂栈，也把它算作一个 D）。启动自检的“产品作业”里，在机械臂控制器开着时**不再**列出它：
  `hosted` 行就是机器人会话本身，不是工作进程（以前每个会话都会警告“product jobs run while the arm controller is active: marvel0-aeri”）。
- **服务启动**时接管上一个服务留下的 D（`aeri_run_api.adopt_on_start`：一次 Ctrl+C，然后只观察）。**服务关停**（`levi stop --force`、`systemctl stop levi-product`、重启）时，
  先给托管的 D 发人按下的那个停止（`Supervisor.stop`，只发一次；已经停止过的 D 只是等待），最多等 130 秒让它跑完 7/7 收尾；绝不直接杀。等待结束后剩下的由启动器的挂断链处理
  （进程退出、pty 关闭时：SIGINT，3 秒后 SIGKILL）。**单元 `levi-product.service` 的 `TimeoutStopSec` 必须至少 150 秒**，否则 systemd 会在这段等待中途结束服务
  （原来的 15 秒：核心在第 15 秒被杀，往收尾中的 D 再发一次 SIGINT，3 秒后 SIGKILL）。**`levi stop` 是被认可的第一步，D 活着时它拒绝**；D 活着时直接 `systemctl --user stop` 或 `restart`，
  除非单元有那 150 秒，否则会**截断 D 的 7/7 收尾**并留下它的单元。就绪卡的 `unit_timeout` 行（`warn`，从不拒绝）会在已安装的单元不足时说出来。不拥有该运行的核心（另一个活核心的）在关停时立刻返回；它没有这个运行的 pty，也就没有挂断链。
- **评测客户端的开始检查**（`no_aeri`）从托管 D 的开始点击起就拒绝（D 要等键入短语后才持臂锁）；探针答不出来是 `unknown`，同样拒绝。**策略服务部署**在托管 D 运行时以 `aeri_run_live`（运行号是托管运行的）拒绝。
- **开始门的机械检查**（`aeri_activity.hosted_visible_to_activity`）：启动之前，真正的 `running_jobs` 必须能在一个临时工作区里列出一份指向本进程的试验记录，且记录文件夹必须是它会去读的那种；
  启动登记之后，`running_jobs` 必须列出这个运行号。D 若是 `levi stop` 看不见的，就不开始（启动之后发现，则停止它）。

### 写入规则

三个写路由都是人的操作（`person_only`，Bearer 凭据一律拒绝；agent 从不调用）、闭合的严格请求体、`request_id` 重放（同一请求只回答不重做，重启后也一样）、同一时刻只处理一个写请求（`busy`）。
错误码见上文英文列表。

## 检查与尚未验证

`uv run --no-sync python tests/marvel0/regen_aeri_ready_sample.py` 重写样本文件，不一致时对应测试失败并写明这条命令。`uv run --no-sync python tests/marvel0/mutate_aeri_prep.py` 和 `.../mutate_aeri_wiring.py`
在副本里每次拿掉一道门，要求每个变异都被测试抓住。有一个测试把工作区里真正的 `new_run.py` 与移植版放在同样输入上对比（文件不存在时跳过）。
**未在真机上验证：** 产品里调用 `systemctl --user stop levi-live.service` 的实际效果（没有真跑过）；`levi stop` 与服务关停面对真正托管的 D 的表现（测试用的是真 pty 下的假 D）；
单元 `TimeoutStopSec` 之下 130 秒有序关停；其他机器上 `nvidia-smi`、`systemctl`、`git` 的输出；`stack_ready` 在栈运行时的表现。首次真机使用在用户在场时分阶段进行。
