"""The live service's configuration: one TOML file, every default here.

``levi live start`` reads ``<workspace>/live.toml`` (or ``--config``), creating
it from these defaults when it is missing, so the file a person edits always
lists every setting. Unknown keys are an error, not silently ignored: a typo
in ``[gpu]`` must not leave the GPU policy at its default.

Standard library only (the idle supervisor imports this).
"""

import dataclasses
import math
import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

# Every default is either relative to the service's home (``~/.levi-live``) or
# to this checkout, or empty ("not configured"); no default names a folder of
# one machine. What a machine must say for itself (the rollout roots) has no
# default: ``preflight`` names what is missing and how to set it.
DEFAULT_HOME = "~/.levi-live"
DEFAULT_WORKSPACE = "~/.levi-live/workspace"
DEFAULT_ROOTS: list = []
# The vLLM launcher shipped with LEVI (docs/VLLM.md); a relative script path
# is resolved against the LEVI checkout.
DEFAULT_VLLM_SCRIPT = "scripts/vllm/serve.sh"
DEFAULT_VLLM_PID_DIR = "~/.levi-live/vllm"
GPU_MODES = ("auto", "timeshare", "coexist", "manual")
LOCK_UNAVAILABLE = ("continue", "wait")
# The states an evaluation session file can report (interface C2), the
# values ``gpu.busy_states`` and ``gpu.quiet_states`` may list.
SESSION_STATES = (
    "standby",
    "running",
    "homing",
    "waiting_reset",
    "fault",
    "stopped",
    "finished",
)
# Pressure Stall Information files (``/proc/pressure/<kind>``) the online
# judgement may watch (``online.pressure_kinds``).
PRESSURE_KINDS = ("cpu", "memory", "io")
# A CPU number larger than this in ``vllm.cpus`` is a typo, not a machine.
MAX_CPU = 8191
MAX_POLL_INTERVAL_S = 3600.0
# Session states that end a session: never judged crashed, never deleted, so
# a quiet one would keep the gate closed for good.
TERMINAL_STATES = ("stopped", "finished")
# States a session stays in for minutes while its client is alive: quiet,
# they keep the gate closed that long (``running`` is ``busy_states``' job).
LONG_STATES = ("standby", "fault", "running")
# Settings added after live.toml readers of older checkouts, which refuse an
# unknown key and then fall back to the built-in defaults for the whole
# file: written by ``render`` only when they differ from their default, so a
# default configuration renders exactly as before.
OMIT_AT_DEFAULT = frozenset(
    {
        ("gpu", "quiet_states"),
        ("gpu", "quiet_pause_s"),
        ("gpu", "policy_extra_ports"),
        ("vllm", "nice"),
        ("vllm", "cpus"),
        ("vllm", "gpu_retry_s"),
        ("vllm", "gpu_wait_max_s"),
        ("online", "pressure_avg10_max"),
        ("online", "pressure_kinds"),
        ("online", "aeri_specs"),
        ("service", "once_poll_s"),
        ("vllm", "health_ttl_s"),
        ("vllm", "stop_poll_s"),
    }
)
# Whole tables newer than the readers of older checkouts (which refuse an
# unknown table or key): ``render`` writes them only when they differ from
# their defaults or when it is asked for the full file (``levi live init``).
OMIT_TABLES_AT_DEFAULT = frozenset({"queue", "gpu.yield"})
# What a dataset's labelling registration (``queue.json``) may say, and the
# global defaults in ``[queue]``.
LABELLING_MODES = ("auto", "history", "paused", "off")
QUEUE_DEFAULT_MODES = ("auto", "paused", "off")
QUEUE_HISTORY = ("registered_only", "off")
QUEUE_ORDERS = ("newest_first", "oldest_first")
CHECKOUT = Path(__file__).resolve().parents[2]


@dataclass
class Service:
    workspace: str = DEFAULT_WORKSPACE
    # Where status.json, the pid file and the single-instance lock live.
    home: str = DEFAULT_HOME
    host: str = "127.0.0.1"
    ui_port: int = 7880
    core_port: int = 7881
    # Polling: stat-only directory listings. Idle is slow, activity is fast.
    poll_idle_s: float = 15.0
    poll_active_s: float = 3.0
    once_poll_s: float = 1.0
    # While a worker runs beside an evaluation session: how often the gate
    # (may the model work now?) is re-decided. A new episode closes it.
    gate_poll_s: float = 0.25
    heartbeat_s: float = 4.0


@dataclass
class Watch:
    # Rollout roots: <root>/<group>/<task_folder>/demo_NNNN/
    roots: list = field(default_factory=lambda: list(DEFAULT_ROOTS))
    # fnmatch patterns over "<group>/<task_folder>"; empty means all.
    include: list = field(default_factory=list)
    exclude: list = field(default_factory=list)
    # What to do with rollouts finished before the service (or the task's
    # evaluation session) began: "skip" records them as backlog and never
    # touches them, "process" annotates them too.
    backlog: str = "skip"
    # ISO time: overrides the service's first-start time as the backlog cutoff.
    since: str = ""
    # Only tasks that have an evaluation session file (levi.enabled) count.
    require_session: bool = False
    # A completion marker must be this old (seconds) before the demo is taken.
    settle_s: float = 2.0
    # A demo that has not finished and has not changed for this long (a
    # leftover raw capture after a failed mux, a client that died mid-write)
    # is "stuck": counted and listed, no longer waited for or re-read.
    stuck_s: float = 600.0
    # Completed demos to take into one batch at most.
    batch_max_episodes: int = 40


@dataclass
class Fr3:
    # The robot side's health monitor file (docs/LIVE.md, interface C4); empty:
    # there is none, and the client's own signals are all there is.
    health_file: str = ""
    # A health file older than this is "monitor offline", not a red light.
    stale_s: float = 3.0


@dataclass
class GpuYield:
    """``[gpu.yield]``: when the background labelling gives the GPU way
    (docs/LIVE.md, "Background labelling queue and yield rules"). It yields
    while a policy deployment is on (a policy port listens, or an evaluation
    session has not ended), while ``gpu.quiet_states`` hold, while a process
    other than this service uses the GPU, or when the GPU cannot be read; it
    carries on only after every reason has been gone for ``resume_after_s``."""

    enabled: bool = True
    # Every reason must stay gone this long (seconds) before labelling resumes.
    resume_after_s: float = 60.0
    # Compute memory (MiB) used by processes that are not this service's vLLM
    # above which the service yields; 0 switches this check off.
    foreign_gpu_mib: int = 2000
    # Yield while somebody else holds ``gpu.lock_file``.
    foreign_lock: bool = True


@dataclass
class Queue:
    """``[queue]``: the background labelling queue (docs/LIVE.md). Each live
    dataset has a labelling mode in ``<workspace>/live/queue.json``
    (``auto``, ``history``, ``paused``, ``off``); a dataset nobody registered
    gets ``default_mode``."""

    # The mode a new dataset is registered with.
    default_mode: str = "auto"
    # "registered_only": the history before the service began (``watch.backlog =
    # "skip"``) is labelled only for datasets registered as ``history``; "off":
    # no dataset's history is ever labelled (``history`` then acts as ``auto``).
    history: str = "registered_only"
    # The order a ``history`` dataset's episodes are taken in.
    order: str = "newest_first"
    # Episodes per batch; 0: ``watch.batch_max_episodes``.
    batch_max: int = 0


@dataclass
class Gpu:
    # timeshare (what auto means): the policy server (XLA_PYTHON_CLIENT_MEM_FRACTION=.22)
    # and vLLM both stay resident, but vLLM only works while the policy is
    # not inferring; a new episode cancels its requests at once. coexist:
    # the same two resident, vLLM works whenever it has work (each policy
    # inference then takes about twice as long). manual: never start vLLM,
    # use the one already listening on vllm.port.
    mode: str = "auto"
    # Ports of a robot-side policy server. Only ever looked up in the kernel's
    # socket table, never connected to.
    policy_ports: list = field(default_factory=lambda: [8000])
    # Ports of further policy servers of the same evaluation (for example the
    # reset policy on 8001). Their GPU memory is not "someone else's"
    # (``foreign_gpu``); unlike ``policy_ports`` a listener there is not a
    # ``deployment`` and does not feed the budget. Empty: as before.
    policy_extra_ports: list = field(default_factory=list)
    # Who is exempt from ``foreign_gpu`` on ``policy_ports`` and
    # ``policy_extra_ports``: only the GPU processes in the cgroup.procs of one
    # of our own ``levi-aeri-policy-*`` user units that listens there, within
    # ``policy_budget_mib`` (``levi.own_units``). Another person's process is
    # never looked at; an unreadable cgroup exempts nothing.
    # flock file shared with the machine's other GPU users (the same file they
    # take with ``flock``); empty: no shared lock.
    lock_file: str = ""
    lock_agent: str = "live"
    # When ``lock_file`` is set but cannot be opened (a missing folder that
    # cannot be made, no permission): "continue" starts vLLM without the lock
    # and says so in the status and the doctor; "wait" does not start it.
    lock_unavailable: str = "continue"
    # Session states in which the policy is inferring (timeshare sends the
    # model no request then). Homing, waiting for the reset, standby, fault,
    # stopped and finished leave the GPU to the model.
    busy_states: list = field(default_factory=lambda: ["running"])
    # Session states in which the robot moves although the policy does not
    # infer (for example ``["homing"]``): the gate closes as it does for
    # ``busy_states`` (code ``robot_quiet``), so a sleeping vLLM is not woken
    # and neither the background labelling nor an online judgement sends a
    # request; an online judgement waits for the gate as it does for
    # ``episode_imminent``. Empty (the default): no state is quiet, the gate
    # is decided exactly as before. Applies in timeshare and coexist; manual
    # mode never closes the gate. The states are only ever read from the
    # session files, never inferred.
    quiet_states: list = field(default_factory=list)
    # A gate kept closed by ``quiet_states`` for this long (seconds) is
    # reported in ``labelling_paused`` (code ``robot_quiet``) and logged once:
    # homing takes seconds, so this means a client stuck in that state or a
    # state that is not the one meant.
    quiet_pause_s: float = 600.0
    # The next episode follows a ``waiting_reset`` by the client's
    # ``reset_wait_s``: the gate closes this many seconds before it (the
    # policy's first inference must not meet a model request), and stays
    # closed this long after the predicted start in case the client is late.
    lead_s: float = 3.0
    lead_grace_s: float = 5.0
    # After a policy server appears or goes, wait this long before starting
    # vLLM: a policy server that is still loading preallocates its memory.
    settle_s: float = 20.0
    # Free VRAM below which a resident vLLM is put to sleep (its memory is
    # needed by someone else: a policy server that took more than expected).
    min_free_mib: int = 600
    # A policy server that holds more than this (MiB) cannot share the card
    # with an awake vLLM: vLLM sleeps while it runs. 0 checks only free VRAM.
    policy_budget_mib: int = 8500
    # A listening port is not a loaded policy server: only one that holds at
    # least this much VRAM (the measured server holds 7.7 GB) counts as already
    # on the card when vLLM's budget is planned. One that listens but holds
    # less is still loading: vLLM waits (up to ``policy_load_wait_s`` after the
    # port appeared, then plans as if alone). Memory that cannot be read is
    # planned as alone too: the conservative budget leaves room to grow.
    policy_loaded_min_mib: int = 6000
    # A policy server listens but no session vouches for it (``unknown_client``
    # keeps the gate closed): after this long the status says labelling is
    # paused for it (``labelling_paused``).
    unknown_client_pause_s: float = 600.0
    # A wake of a sleeping vLLM keeps this much free beyond the budget less what
    # it still holds (``gpumgr.ASLEEP_RESIDENT_MIB``). A start needs
    # ``vllm.margin_mib`` (vLLM sees about 930 MiB less free than nvidia-smi
    # when it starts); a wake makes no such check. Measured on the real GPU
    # (policy server at .22): a sleeping vLLM leaves 22768 MiB free, and waking
    # and serving the first requests used about 21758 MiB, so 22.7 GB free is
    # enough. With 300 the check passed at 21843 free, which would leave about
    # 85 MiB, below ``min_free_mib`` (600): vLLM would be put back to sleep at
    # once. With 850 the check needs 22393, which leaves 635 MiB after a wake
    # even right at the line (at 800: 585, just under), and the measured 22768
    # passes with about 375 MiB to spare (computed from those numbers; flapping
    # itself was not observed).
    wake_margin_mib: int = 850
    # A cold start (45-70 s of GPU load) waits until a session has been in
    # ``standby`` this long: a client leaves standby for its first episode within
    # seconds, and the cold start would overlap it. Not a guarantee (the operator
    # may press start at any time): ``--prewarm`` before the evaluation is the
    # way to have no cold start at all.
    standby_min_s: float = 20.0
    # A block that does not pass by itself (the GPU lock held by another agent,
    # somebody else's vLLM on the port, a sleeping vLLM that cannot wake for
    # lack of room) is reported in ``labelling_paused`` after this long.
    blocked_pause_s: float = 300.0
    policy_load_wait_s: float = 120.0
    # A person's run the gate stopped (``blocked``) continues by itself once the
    # gate has stayed open this long (seconds, 0.5-60: a window about to close,
    # the ``episode_imminent`` lead, must not be used), at most once per opening.
    # After ``resume_max_bounces`` stops in a row without progress (a finished
    # episode or an answer from the model in between) it is left for a person to
    # resume; 0 switches the automatic resume off (``levi/live/resumer.py``).
    resume_stable_s: float = 3.0
    resume_max_bounces: int = 3
    # The background labelling's yield rules (``[gpu.yield]``).
    yield_: GpuYield = field(default_factory=GpuYield)


@dataclass
class Vllm:
    # The launch and stop scripts and where they write ``vllm_<port>.pid``: the
    # contract is in docs/VLLM.md. A relative path is relative to the checkout.
    script: str = DEFAULT_VLLM_SCRIPT
    stop_script: str = DEFAULT_VLLM_SCRIPT
    pid_dir: str = DEFAULT_VLLM_PID_DIR
    port: int = 8100
    # The model the shipped script serves (LEVI_VLLM_MODEL) under the name the
    # worker asks for (LEVI_VLLM_SERVED_NAME). Scripts of your own may ignore
    # both and serve a fixed model, as long as its name is ``served_model``.
    model: str = "RedHatAI/Qwen3.8-27B-INT4"
    served_model: str = "qwen3.8-27b"
    # The memory budget (a share of vLLM's own total) is chosen at each start
    # from the VRAM that is free then (``gpumgr.plan_budget``). CALIBRATION
    # (live-validation.md section 5, results/live-validation-20261001/b/): with
    # a warm compile cache vLLM keeps 20.9 GiB of its 31.36 GiB for weights and
    # other non-KV memory, so budget u leaves u*31.36 - 20.9 GiB of KV cache
    # (0.72 -> 1.73 GiB, 0.74 -> 2.36 GiB, measured on an idle GPU), and 49152
    # tokens need 1.82 GiB: the budget must be at least about 0.7245. 0.72,
    # which worked once, was the first start with a cold cache (about 0.3 GiB
    # less non-KV memory); every later start loads the compiled graphs and
    # does not fit. Alone on the card it asks for this much (0.74 leaves
    # about 0.6 GB beside it for a policy server that starts later: not
    # verified on a real GPU)...
    gpu_memory_utilization: float = 0.74
    # ...beside a policy server that is already loaded it takes what is free
    # up to this (measured: 0.747 is vLLM's own limit there) and never below
    # the floors.
    gpu_memory_utilization_max: float = 0.747
    gpu_memory_utilization_min: float = 0.70
    # Smallest budget that serves max_model_len 49152 (the formula above with a
    # little to spare), with another process on the card and alone: the same,
    # the non-KV memory does not depend on it. A shorter context needs less
    # (``kv_bytes_per_token``).
    min_utilization_with_policy: float = 0.725
    min_utilization_alone: float = 0.725
    # KV cache bytes per token (measured 39.8 KB): a shorter context needs
    # less budget, so a start that does not fit at max_model_len tries
    # shorter contexts down to min_model_len before it gives up.
    kv_bytes_per_token: int = 39800
    min_model_len: int = 32768
    max_model_len: int = 49152
    max_images: int = 128
    max_num_seqs: int = 2
    max_num_batched_tokens: int = 4096
    # Seconds without work before vLLM is put to sleep (while an evaluation
    # is live) or stopped, releasing the GPU.
    idle_timeout_s: float = 120.0
    start_timeout_s: float = 1800.0
    # What an idle vLLM does: "auto" sleeps (level 1: 5 s down, under 1 s
    # up, 1.8 GB left) while a policy server or session is live and stops
    # otherwise; or always "sleep" / "stop".
    idle_action: str = "auto"
    # --enable-sleep-mode + VLLM_SERVER_DEV_MODE=1 (dev endpoints, loopback only).
    sleep_mode: bool = True
    # vLLM refuses a budget above its own free memory, which is about 930 MiB
    # less than nvidia-smi's free (measured: 0.747 is the limit beside a policy
    # server at .22); this much is kept free beyond the budget at start. The
    # budget already covers the growth after the first requests (22.05 -> 23.4
    # GB at 0.72).
    margin_mib: int = 1100
    # Failed starts in a row before the service stops trying and asks for a
    # person (`levi live resume`); waits 60 s doubling to 600 s between tries.
    max_start_failures: int = 3
    start_backoff_s: float = 60.0
    start_backoff_max_s: float = 600.0
    # A start that failed because other processes took the GPU memory it was
    # planned for (EngineDeadError, out of memory) is not a failure to count:
    # the service waits (gpu_wait) and retries every gpu_retry_s, for at most
    # gpu_wait_max_s from the first such failure (0: no limit), then it counts
    # as an ordinary failure again.
    gpu_retry_s: float = 60.0
    gpu_wait_max_s: float = 21600.0
    # Greedy decoding, as the evaluated configuration.
    temperature: float = 0.0
    # Use a vLLM this service did not start (another agent's) instead of
    # waiting for the port. Never stopped by this service either way; in
    # manual mode it is always used.
    adopt_external: bool = False
    # Bring vLLM up once the service starts (with no evaluation running) and
    # keep it resident: idle only puts it to sleep, it stops with the service.
    # The way to avoid any cold start while the robot evaluates.
    prewarm: bool = False
    # The niceness (0-19) the vLLM this service starts runs at, through
    # ``nice -n`` in front of the launch script. -1 (the default): no prefix,
    # vLLM inherits the supervisor's own priority (``resources.nice``). A
    # process without privileges cannot lower its niceness, so a value below
    # ``resources.nice`` is refused.
    nice: int = -1
    # CPUs the vLLM this service starts may run on, in ``taskset -c`` list
    # form ("8-15,24-31"), through ``taskset -c`` in front of the launch
    # script; children (the engine processes) inherit it. Empty (the
    # default): no prefix, the CPUs are not restricted. ``levi live doctor``
    # fails a list that names none of the CPUs this process may use.
    cpus: str = ""
    health_ttl_s: float = 1.0
    stop_poll_s: float = 0.5


@dataclass
class Provider:
    # The LEVI provider profile the worker creates and binds in the live
    # workspace; context size and image limit follow the vLLM profile.
    name: str = "live-qwen38"
    prompt_style: str = "lean"
    requests_in_flight: int = 2


@dataclass
class Pipeline:
    # The automatic approver (docs/LIVE.md "The automatic approver"). Off:
    # the service mirrors, builds views and plans, then waits for a person.
    auto_approve: bool = False
    coarse_step_seconds: float = 0.5
    refine: str = "always"
    # Time segments (the temporal run: coarse + refine). false: the release review alone
    # labels each episode (needs anchored = true and a spec without episode.require_place).
    temporal: bool = True
    # The generic subtask vocabulary and guideline shipped with LEVI.
    guideline: str = "generic-guideline.v1.md"
    vocabulary: str = "generic-vocabulary.v1.json"
    anchored: bool = True
    anchored_spec: str = "generic-release.v1.json"
    # Valid releases an episode needs to be judged a success. The task
    # instruction is not parsed: a task that needs two placements sets 2.
    anchored_min_valid: int = 1
    # An episode whose annotation fails this many attempts is left alone.
    max_attempts: int = 2
    # Seconds a waiting approval is re-checked when auto_approve is off.
    human_recheck_s: float = 30.0
    budget_seconds: int = 86400
    # Drop a finished run's frozen input and evidence after its commit.
    cleanup: bool = True
    # Release-review runs left open (waiting_for_review) so a person can still
    # accept their outcome proposals per dataset: the newest this many keep
    # their frozen input and evidence; older ones are cancelled (their
    # verdicts stay in the dataset state and the anchored records) and cleaned.
    keep_review_runs: int = 10
    # The background labelling (the worker: time segments, the release or
    # final-state review). false: no worker is started and no model request
    # is made for it; finished rollouts are still mirrored into the dataset
    # state with their operator label and any online judgement the client
    # relayed (``eval.agent_label``), and the status file, the page and the
    # statistics work as before. ``temporal``, ``anchored`` and the spec
    # settings are then not used (and not checked); they stay as they are, so
    # switching back needs no other edit.
    background: bool = True
    # Extra options for the time-segment (temporal) workflow the worker hands
    # to ``runs.plan``, the same engine a person's subtask annotation uses
    # (``[pipeline.workflow]``; for example ``event_intelligence = { mode =
    # "candidates" }``). Checked by ``runs.plan``'s own workflow model at
    # load time; the options the worker sets itself cannot be named. Empty
    # (the default): nothing is merged and the table is not written to a file,
    # so a default file reads in older versions as it always did.
    workflow: dict = field(default_factory=dict)


@dataclass
class Online:
    # The online judgement (docs/LIVE.md "Online judgement", interface C5): a
    # small HTTP endpoint of the supervisor that judges one episode from the
    # images the evaluation client sends, with the final-state spec. Off by
    # default; on, the supervisor loads the answer-checking code at start.
    enabled: bool = False
    # Loopback only: anything else is refused.
    host: str = "127.0.0.1"
    port: int = 7882
    # A spec of levi/live/specs whose rule is ``final_state`` (one question
    # per episode on its last seconds, no gripper channel).
    spec: str = "generic-final.v1.json"
    # Explicit operator-frozen AERI model spec files; empty keeps C5 unchanged.
    aeri_specs: list = field(default_factory=list)
    # Upper bound of the model request (seconds); past it the answer is
    # ``error`` (timeout) and the request is cut.
    timeout_s: float = 15.0
    # Largest request body accepted (MiB); a larger one is refused with 413.
    max_body_mb: float = 8.0
    # Host pressure: when the "some avg10" of any of ``pressure_kinds`` in
    # /proc/pressure is above this (a percentage, 0-100), an online
    # judgement is not admitted (``gate_closed: host_pressure: ...``, the
    # client retries within its deadline). 0 (the default): off, nothing is
    # read. A kernel without the files is never a refusal.
    pressure_avg10_max: float = 0.0
    pressure_kinds: list = field(default_factory=lambda: list(PRESSURE_KINDS))


@dataclass
class Judge:
    # How the judgements word the task instruction (docs/LIVE.md "Judge-side
    # task text"). ``task_text`` maps a task text, or a task folder's name, to
    # the wording the judgement's questions quote instead (keys are compared
    # lower case, with underscores as spaces and one space between words;
    # the folder name is tried before the text). It reaches the online
    # judgement, the background review and the time segments; the policy is
    # given its own instruction, which is never touched, and the dataset
    # state keeps the original ``task_text``. Empty: every judgement quotes
    # the instruction as the rollout recorded it.
    task_text: dict = field(default_factory=dict)


@dataclass
class Resources:
    nice: int = 19
    # ionice class 3 = idle
    ionice_class: int = 3
    threads: int = 2
    view_workers: int = 1
    log_max_mb: int = 5
    log_backups: int = 3
    # Cap on the regenerable run files (input, evidence) kept on disk.
    cache_max_gib: float = 20.0
    # Session reports kept in live/reports/ (the newest this many; the oldest
    # are deleted when a new one is written).
    report_keep: int = 20
    # Bound on status.json / API bodies.
    status_max_datasets: int = 64
    # Worker exits after this many idle seconds with nothing left to do.
    worker_idle_exit_s: float = 5.0


@dataclass
class Config:
    service: Service = field(default_factory=Service)
    watch: Watch = field(default_factory=Watch)
    fr3: Fr3 = field(default_factory=Fr3)
    gpu: Gpu = field(default_factory=Gpu)
    vllm: Vllm = field(default_factory=Vllm)
    provider: Provider = field(default_factory=Provider)
    pipeline: Pipeline = field(default_factory=Pipeline)
    resources: Resources = field(default_factory=Resources)
    online: Online = field(default_factory=Online)
    judge: Judge = field(default_factory=Judge)
    queue: Queue = field(default_factory=Queue)
    # Where this configuration was read from (None: built-in defaults).
    path: str | None = None

    # --- derived locations -------------------------------------------------

    @property
    def workspace(self) -> Path:
        return Path(self.service.workspace).expanduser()

    @property
    def home(self) -> Path:
        return Path(self.service.home).expanduser()

    @property
    def live_dir(self) -> Path:
        """Service state inside the workspace (not LEVI's own ``outputs/``)."""
        return self.workspace / "live"

    @property
    def captures_dir(self) -> Path:
        return self.workspace / "captures"

    @property
    def status_file(self) -> Path:
        return self.home / "status.json"

    @property
    def logs_dir(self) -> Path:
        return self.live_dir / "logs"

    @property
    def vllm_script(self) -> Path:
        return resolve_path(self.vllm.script)

    @property
    def vllm_stop_script(self) -> Path:
        return resolve_path(self.vllm.stop_script)

    @property
    def vllm_pid_dir(self) -> Path:
        return resolve_path(self.vllm.pid_dir)

    def batch_limit(self) -> int:
        """Episodes per batch: ``queue.batch_max``, else ``watch.batch_max_episodes``."""
        return self.queue.batch_max or self.watch.batch_max_episodes

    def effective_gpu_mode(self) -> str:
        """``auto`` resolved: timeshare."""
        return "timeshare" if self.gpu.mode == "auto" else self.gpu.mode

    def vllm_profile(self) -> dict:
        """The vLLM launch parameters (one profile for every mode)."""
        v = self.vllm
        return {
            "gpu_memory_utilization": v.gpu_memory_utilization,
            "max_model_len": v.max_model_len,
            "max_images": v.max_images,
            "max_num_seqs": v.max_num_seqs,
            "max_num_batched_tokens": v.max_num_batched_tokens,
            "sleep_mode": v.sleep_mode,
            "profile": "shared",
        }

    def validate(self) -> "Config":
        s, w, g, v, p, r = (
            self.service,
            self.watch,
            self.gpu,
            self.vllm,
            self.pipeline,
            self.resources,
        )
        problems = []
        if g.mode not in GPU_MODES:
            problems.append(f"gpu.mode must be one of {', '.join(GPU_MODES)}")
        if g.lock_unavailable not in LOCK_UNAVAILABLE:
            problems.append(
                f"gpu.lock_unavailable must be one of {', '.join(LOCK_UNAVAILABLE)}"
            )
        if w.backlog not in ("skip", "process"):
            problems.append("watch.backlog must be skip or process")
        if p.refine not in ("always", "auto"):
            problems.append("pipeline.refine must be always or auto")
        # With the background labelling off nothing reads the time-segment
        # and review settings: they are kept as they are and not checked.
        if p.background and not p.temporal:
            problems.extend(_review_only_problems(p))
        if p.background:
            problems.extend(_final_state_problems(p))
        problems.extend(_online_problems(self))
        problems.extend(_judge_problems(self))
        if s.ui_port == s.core_port:
            problems.append("service.ui_port and service.core_port must differ")
        for name, port in (("ui_port", s.ui_port), ("core_port", s.core_port)):
            if port in (5000, 8000, 7860, 7861):
                problems.append(
                    f"service.{name} {port} is reserved (robot servers, product LEVI)"
                )
        if any(
            not isinstance(x, int) or isinstance(x, bool) or not 1 <= x <= 65535
            for x in g.policy_extra_ports
        ):
            problems.append("gpu.policy_extra_ports must be ports 1-65535")
        else:
            taken = {
                5000: "the robot server port 5000",
                5001: "the robot server port 5001",
                5100: "the robot tunnel port 5100",
                7470: "the learner port 7470",
                7860: "the product UI port 7860",
                7861: "the product core port 7861",
                s.ui_port: "service.ui_port",
                s.core_port: "service.core_port",
                v.port: "vllm.port",
                self.online.port: "online.port",
            }
            for x in g.policy_extra_ports:
                if int(x) in taken:
                    problems.append(
                        f"gpu.policy_extra_ports must not list {int(x)}: it is "
                        f"{taken[int(x)]}"
                    )
        if (
            not isinstance(g.policy_budget_mib, int)
            or isinstance(g.policy_budget_mib, bool)
            or g.policy_budget_mib < 0
        ):
            problems.append("gpu.policy_budget_mib must be a number of MiB, 0 or more")
        if any(int(x) in (5000,) for x in g.policy_ports):
            problems.append("gpu.policy_ports must not list the robot server port 5000")
        if not 0.05 <= v.gpu_memory_utilization <= 0.98:
            problems.append("vllm.gpu_memory_utilization must be 0.05-0.98")
        if not (
            0.05 <= v.gpu_memory_utilization_min <= v.gpu_memory_utilization_max <= 0.98
        ):
            problems.append(
                "vllm.gpu_memory_utilization_min/max must satisfy 0.05 <= min <= max <= 0.98"
            )
        if v.min_model_len < 4096 or v.min_model_len > v.max_model_len:
            problems.append("vllm.min_model_len must be 4096..max_model_len")
        if v.idle_action not in ("auto", "sleep", "stop"):
            problems.append("vllm.idle_action must be auto, sleep or stop")
        problems.extend(_poll_problems(s, v))
        if not 0 <= r.nice <= 19:
            problems.append("resources.nice must be 0-19")
        problems.extend(_quiet_problems(g))
        problems.extend(_vllm_priority_problems(v, r))
        if r.threads < 1 or r.view_workers < 1:
            problems.append("resources.threads and view_workers must be >= 1")
        if not 0.5 <= g.resume_stable_s <= 60:
            problems.append("gpu.resume_stable_s must be 0.5-60 seconds")
        if g.resume_max_bounces < 0:
            problems.append(
                "gpu.resume_max_bounces must be >= 0 (0 switches the automatic resume off)"
            )
        if w.batch_max_episodes < 1:
            problems.append("watch.batch_max_episodes must be >= 1")
        problems.extend(_queue_problems(self))
        if p.workflow:
            from . import capability

            problems.extend(capability.problems(self))
        if p.max_attempts < 1:
            problems.append("pipeline.max_attempts must be >= 1")
        if r.report_keep < 1:
            problems.append("resources.report_keep must be >= 1")
        if r.log_max_mb < 0:
            problems.append("resources.log_max_mb must be >= 0")
        # No roots is valid here (``status``, ``doctor``, ``init`` need none);
        # a command that watches refuses it in ``preflight``.
        if not all(isinstance(x, str) and x for x in w.roots):
            problems.append("watch.roots must list directory paths")
        if problems:
            raise ValueError("Invalid live configuration: " + "; ".join(problems))
        return self


def _bounded_positive_seconds_problem(key: str, value) -> str | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return f"{key} must be a finite number in (0, {MAX_POLL_INTERVAL_S:g}] seconds"
    try:
        seconds = float(value)
    except OverflowError:
        # Omit {value!r} so arbitrarily large ints do not hit int_max_str_digits.
        return f"{key} must be a finite number in (0, {MAX_POLL_INTERVAL_S:g}] seconds"
    if not math.isfinite(seconds) or not 0.0 < seconds <= MAX_POLL_INTERVAL_S:
        return f"{key} must be a finite number in (0, {MAX_POLL_INTERVAL_S:g}] seconds"
    return None


def _finite_real(value) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        num = float(value)
    except OverflowError:
        return None
    return num if math.isfinite(num) else None


def _poll_problems(s: Service, v: Vllm) -> list:
    out = []
    idle, active = _finite_real(s.poll_idle_s), _finite_real(s.poll_active_s)
    if idle is None or active is None or idle < 1 or active < 0.5:
        out.append("service.poll_idle_s >= 1 and poll_active_s >= 0.5")
    for key, value in (
        ("service.once_poll_s", s.once_poll_s),
        ("vllm.health_ttl_s", v.health_ttl_s),
        ("vllm.stop_poll_s", v.stop_poll_s),
    ):
        problem = _bounded_positive_seconds_problem(key, value)
        if problem:
            out.append(problem)
    return out


def _queue_problems(config) -> list:
    q, y = config.queue, config.gpu.yield_
    out = []
    if q.default_mode not in QUEUE_DEFAULT_MODES:
        out.append(
            f"queue.default_mode must be one of {', '.join(QUEUE_DEFAULT_MODES)} "
            "(history is chosen for one dataset at a time)"
        )
    if q.history not in QUEUE_HISTORY:
        out.append(f"queue.history must be one of {', '.join(QUEUE_HISTORY)}")
    if q.order not in QUEUE_ORDERS:
        out.append(f"queue.order must be one of {', '.join(QUEUE_ORDERS)}")
    if q.batch_max < 0:
        out.append("queue.batch_max must be >= 0 (0: watch.batch_max_episodes)")
    if not 0 <= y.resume_after_s <= 86400:
        out.append("gpu.yield.resume_after_s must be 0-86400 seconds")
    if y.foreign_gpu_mib < 0:
        out.append("gpu.yield.foreign_gpu_mib must be >= 0 (0: not checked)")
    return out


def _state_list_problems(key, states) -> list:
    """``states`` must list session states (``SESSION_STATES``) by name."""
    if not all(isinstance(x, str) for x in states):
        return [f"{key} must list session state names"]
    unknown = sorted(set(states) - set(SESSION_STATES))
    if unknown:
        return [
            (
                f"{key} names unknown session state(s) {', '.join(unknown)}; "
                f"the states are {', '.join(SESSION_STATES)}"
            )
        ]
    return []


def _quiet_problems(g) -> list:
    out = _state_list_problems("gpu.quiet_states", g.quiet_states)
    terminal = [x for x in TERMINAL_STATES if x in g.quiet_states]
    if not out and terminal:
        out.append(
            f"gpu.quiet_states must not list {', '.join(terminal)}: a session "
            "that ended never ends being in that state (its file is kept and "
            "it is never judged crashed), so the gate would stay closed for good"
        )
    if not g.quiet_pause_s > 0:
        out.append("gpu.quiet_pause_s must be > 0 seconds")
    return out


def parse_cpus(text) -> list:
    """The CPUs of a ``taskset -c`` list ("8-15,24-31"), sorted; ValueError
    naming what is wrong. Only the list form is accepted (not a hex mask)."""
    cpus: set = set()
    parts = str(text).replace(" ", "").split(",")
    if not str(text).strip():
        raise ValueError("it is empty")
    for part in parts:
        if not part:
            raise ValueError(f"{text!r} has an empty item")
        low, dash, high = part.partition("-")
        if not low.isdigit() or (dash and not high.isdigit()):
            raise ValueError(
                f"{part!r} is not a CPU number or a range a-b "
                '(the taskset -c list form, e.g. "8-15,24-31")'
            )
        first, last = int(low), int(high) if dash else int(low)
        if first > last:
            raise ValueError(f"the range {part!r} runs backwards")
        if last > MAX_CPU:
            raise ValueError(f"CPU {last} is above {MAX_CPU}")
        cpus.update(range(first, last + 1))
    return sorted(cpus)


def _vllm_priority_problems(v, r) -> list:
    out = []
    if v.nice != -1 and not 0 <= v.nice <= 19:
        out.append("vllm.nice must be -1 (inherit the service's priority) or 0-19")
    elif v.nice != -1 and v.nice < r.nice:
        out.append(
            f"vllm.nice {v.nice} is below resources.nice {r.nice}: the service "
            "runs at resources.nice and cannot lower a child's niceness without "
            "privileges; use at least resources.nice, or -1 to inherit it"
        )
    if v.cpus:
        try:
            parse_cpus(v.cpus)
        except ValueError as exc:
            out.append(f"vllm.cpus {v.cpus!r} is not a CPU list: {exc}")
    return out


def _review_only_problems(p) -> list:
    """Why ``pipeline.temporal = false`` cannot run with these settings: the
    release review must be on and its spec must not read place time segments."""
    if not p.anchored:
        return [
            (
                "pipeline.temporal = false needs pipeline.anchored = true "
                "(nothing would label the episodes)"
            )
        ]
    import json

    from levi.live import generic

    name = p.anchored_spec
    try:
        spec = json.loads(generic.text(name))
    except (OSError, ValueError) as exc:
        return [f"pipeline.anchored_spec {name!r} cannot be read: {exc}"]
    if not isinstance(spec, dict):
        return [f"pipeline.anchored_spec {name!r} cannot be read: not a JSON object"]
    if (spec.get("episode") or {}).get("require_place"):
        return [
            (
                f"pipeline.temporal = false cannot use {name}: its "
                "episode.require_place reads the place time segments; use "
                "generic-release.v3.json or generic-final.v1.json"
            )
        ]
    return []


def _final_state_problems(p) -> list:
    """The final-state judgement (``episode.rule`` ``final_state``) asks one
    question per episode, so ``pipeline.anchored_min_valid`` above 1 can never
    be met. A spec that cannot be read is reported elsewhere (or by the run)."""
    if not p.anchored or p.anchored_min_valid == 1:
        return []
    import json

    from levi.live import generic

    try:
        spec = json.loads(generic.text(p.anchored_spec))
    except (OSError, ValueError):
        return []
    if isinstance(spec, dict) and (spec.get("episode") or {}).get("rule") == (
        "final_state"
    ):
        return [
            (
                f"pipeline.anchored_min_valid = {p.anchored_min_valid} cannot be "
                f"used with {p.anchored_spec}: it asks one question per episode, "
                "so it cannot have more than one valid event; leave it at 1"
            )
        ]
    return []


def _judge_problems(config) -> list:
    """What is wrong with ``[judge.task_text]``: every entry maps a non-empty
    task text or folder name to a one-line wording, and no two keys are the
    same once normalized (which of them would win is not for a reader to
    guess)."""
    import re

    from levi.live import generic

    out, seen = [], {}
    for key, value in config.judge.task_text.items():
        where = f"judge.task_text {str(key)[:60]!r}"
        if not isinstance(key, str) or not isinstance(value, str):
            out.append(f"{where}: keys and wordings must be text")
            continue
        normal = generic.normalize_task(key)
        if not normal or re.search(r"[\x00-\x1f\x7f]", key):
            out.append(f"{where}: the key must be a task text or a folder name")
        elif normal in seen:
            out.append(f"{where}: the same key as {seen[normal]!r} once normalized")
        seen.setdefault(normal, key)
        if not value.strip() or re.search(r"[\x00-\x1f\x7f]", value):
            out.append(f"{where}: the wording must be one non-empty line")
        elif len(value.strip()) > generic.MAX_TASK:
            out.append(f"{where}: the wording is over {generic.MAX_TASK} characters")
    return out


RESERVED_PORTS = (5000, 8000, 7860, 7861)


def _online_problems(config) -> list:
    """What is wrong with ``[online]``. The address must be a loopback one
    whether or not the endpoint is enabled; the port, the limits and the spec
    are checked when it is (a port nothing listens on cannot clash)."""
    import ipaddress

    o, out = config.online, []
    if (
        not isinstance(o.aeri_specs, list)
        or len(o.aeri_specs) > 32
        or any(
            not isinstance(path, str) or not Path(path).is_absolute()
            for path in o.aeri_specs
        )
        or len(set(o.aeri_specs)) != len(o.aeri_specs)
    ):
        out.append(
            "online.aeri_specs must list up to 32 distinct absolute frozen spec files"
        )
    elif o.aeri_specs:
        from levi.automatic.provider_worker import load_spec

        for path in o.aeri_specs:
            try:
                load_spec(path)
            except (OSError, ValueError, TypeError):
                out.append(f"online.aeri_specs cannot validate frozen spec: {path}")
    try:
        loopback = ipaddress.ip_address(o.host).is_loopback
    except ValueError:
        loopback = False
    if not loopback:
        out.append(
            f"online.host {o.host!r} must be a loopback address such as "
            "127.0.0.1 (the online judgement is never served to the network)"
        )
    if not 1 <= o.timeout_s <= 120:
        out.append("online.timeout_s must be 1-120 seconds")
    if not 0.5 <= o.max_body_mb <= 64:
        out.append("online.max_body_mb must be 0.5-64")
    if not 0 <= o.pressure_avg10_max <= 100:
        out.append("online.pressure_avg10_max must be 0 (off) to 100 (a percentage)")
    if not isinstance(o.pressure_kinds, list) or not all(
        isinstance(k, str) for k in o.pressure_kinds
    ):
        out.append("online.pressure_kinds must list cpu, memory or io")
    else:
        unknown = sorted(set(o.pressure_kinds) - set(PRESSURE_KINDS))
        if unknown:
            out.append(
                f"online.pressure_kinds names unknown kind(s) {', '.join(unknown)}; "
                f"use {', '.join(PRESSURE_KINDS)}"
            )
        elif o.pressure_avg10_max > 0 and not o.pressure_kinds:
            out.append(
                "online.pressure_kinds is empty although online.pressure_avg10_max "
                "is set: name at least one of cpu, memory, io"
            )
    if not o.enabled:
        return out
    taken = {
        config.service.ui_port: "service.ui_port",
        config.service.core_port: "service.core_port",
        config.vllm.port: "vllm.port",
    }
    if not 1024 <= o.port <= 65535:
        out.append("online.port must be 1024-65535")
    elif o.port in RESERVED_PORTS or o.port in {
        int(p) for p in config.gpu.policy_ports
    }:
        out.append(f"online.port {o.port} is reserved (robot servers, product LEVI)")
    elif o.port in taken:
        out.append(f"online.port {o.port} is already {taken[o.port]}")
    out.extend(online_spec_problems(o.spec))
    return out


def online_spec_problems(name) -> list:
    """Why ``name`` cannot be the online judgement's spec: it must be a file
    of levi/live/specs whose rule is ``final_state``, ask its one question
    (and, optionally, a start check that voids the episode: ``start.void_when``;
    no vetoes), give its offsets in seconds and quote the task instruction.
    Standard library only (the full check of the spec runs when the endpoint
    starts)."""
    import json

    from levi.live import generic

    try:
        spec = json.loads(generic.text(name))
    except (OSError, ValueError) as exc:
        return [f"online.spec {name!r} cannot be read: {exc}"]
    return online_spec_dict_problems(name, spec)


def online_spec_dict_problems(name, spec) -> list:
    """``online_spec_problems`` over a spec already read (a dict)."""
    if not isinstance(spec, dict):
        return [f"online.spec {name!r} cannot be read: not a JSON object"]
    if (spec.get("episode") or {}).get("rule") != "final_state":
        return [
            (
                f"online.spec {name!r} is not a final-state spec (episode.rule "
                "final_state); use generic-final.v1.json"
            )
        ]
    start = spec.get("start")
    if spec.get("vetoes") or (start and not (start or {}).get("void_when")):
        return [
            (
                f"online.spec {name!r} has vetoes or a start check that does not "
                "void the episode (start.void_when): the online judgement asks "
                "the spec's question, and a start check of that kind, only"
            )
        ]

    def seconds(views):
        return (
            isinstance(views, list)
            and bool(views)
            and all(isinstance(v, dict) and v.get("offsets_seconds") for v in views)
        )

    views = spec.get("views")
    if not seconds(views) or (start and not seconds(start.get("views"))):
        return [f"online.spec {name!r} must give every view's offsets in seconds"]
    if start and any(v.get("at") != "start" for v in start["views"]):
        return [
            (
                f"online.spec {name!r}: every view of the start check must be "
                "`at: start` (the client sends the episode's first frames)"
            )
        ]
    if start and {v.get("role") for v in views} & {
        v.get("role") for v in start["views"]
    }:
        return [
            (
                f"online.spec {name!r}: a start view must not share a role with a "
                "view of the final frames (the client names each image by role)"
            )
        ]
    if "{task}" not in str(spec.get("question") or ""):
        return [f"online.spec {name!r}: the question has no {{task}} placeholder"]
    return []


def resolve_path(value) -> Path:
    """A configured path: ``~`` expanded; a relative one is relative to the
    LEVI checkout (where the shipped ``scripts/vllm/serve.sh`` lives)."""
    path = Path(str(value)).expanduser()
    return path if path.is_absolute() else CHECKOUT / path


def foreign_home(path) -> str | None:
    """The user whose home ``path`` points into when that is not this user's
    (``/home/<someone>/...`` or ``/Users/<someone>/...``): a configuration
    copied from another machine or account. None otherwise."""
    try:
        parts = Path(str(path)).expanduser().parts
    except (RuntimeError, ValueError):
        return None
    if len(parts) < 3 or parts[0] != "/" or parts[1] not in ("home", "Users"):
        return None
    mine = Path.home().parts
    if len(mine) >= 3 and mine[1] == parts[1] and mine[2] == parts[2]:
        return None
    return parts[2]


def _writable_dir(path: Path) -> bool:
    """``path`` is a writable folder, or the nearest folder above it that
    exists is writable (so it can be made). Nothing is created."""
    probe = path
    while not probe.exists():
        if probe.parent == probe:
            return False
        probe = probe.parent
    return probe.is_dir() and os.access(probe, os.W_OK | os.X_OK)


def _check(level, key, message, fix="") -> dict:
    return {"level": level, "key": key, "message": message, "fix": fix}


def checks(config: "Config", *, watching: bool = True) -> list:
    """What this configuration needs from the machine, read only: each check
    is ``{"level": ok|warn|fail, "key", "message", "fix"}``. ``fail`` means a
    service started with it cannot work; ``preflight`` refuses those.
    ``watching``: the rollout roots are needed (start, once)."""
    c, out = config, []
    where = f"{c.path or (str(c.workspace / 'live.toml'))}"
    # Rollout roots: a machine's own folders, never defaulted.
    if not c.watch.roots:
        out.append(
            _check(
                "fail" if watching else "warn",
                "watch.roots",
                "no rollout root is configured",
                f'set [watch] roots = ["/path/to/rollouts"] in {where}, or pass --root PATH',
            )
        )
    for root in c.watch.roots:
        if not Path(root).expanduser().is_dir():
            out.append(
                _check(
                    "warn",
                    "watch.roots",
                    f"watch root {root} does not exist",
                    "create it, or correct [watch] roots (the service waits for it)",
                )
            )
    # The vLLM scripts and their pid folder (not used in manual mode).
    if c.gpu.mode != "manual":
        for key, path in (
            ("vllm.script", c.vllm_script),
            ("vllm.stop_script", c.vllm_stop_script),
        ):
            if not path.is_file():
                out.append(
                    _check(
                        "fail",
                        key,
                        f"{key} {path} does not exist",
                        f"point [vllm] {key.split('.')[1]} at a launcher that follows "
                        "docs/VLLM.md (the shipped one is scripts/vllm/serve.sh), "
                        'or use gpu.mode = "manual" with a vLLM you run yourself',
                    )
                )
            elif not os.access(path, os.X_OK):
                out.append(
                    _check(
                        "fail",
                        key,
                        f"{key} {path} is not executable",
                        f"chmod +x {path}",
                    )
                )
            else:
                out.append(_check("ok", key, f"{key} {path}"))
        if not _writable_dir(c.vllm_pid_dir):
            out.append(
                _check(
                    "fail",
                    "vllm.pid_dir",
                    f"vllm.pid_dir {c.vllm_pid_dir} cannot be written",
                    "choose a folder you can write ([vllm] pid_dir); the launcher "
                    "writes vllm_<port>.pid there",
                )
            )
    out.extend(_quiet_checks(c))
    out.extend(_policy_extra_checks(c))
    out.extend(_launch_prefix_checks(c))
    out.extend(_pressure_checks(c))
    # The shared GPU lock.
    if not c.gpu.lock_file:
        out.append(
            _check(
                "ok",
                "gpu.lock_file",
                "no shared GPU lock configured (gpu.lock_file is empty): other "
                "GPU users on this machine are not coordinated with",
            )
        )
    else:
        lock = Path(c.gpu.lock_file).expanduser()
        usable = (
            os.access(lock, os.R_OK | os.W_OK)
            if lock.exists()
            else _writable_dir(lock.parent)
        )
        if usable:
            out.append(_check("ok", "gpu.lock_file", f"GPU lock {lock}"))
        else:
            out.append(
                _check(
                    "fail" if c.gpu.lock_unavailable == "wait" else "warn",
                    "gpu.lock_file",
                    f"GPU lock {lock} cannot be opened or created: "
                    + (
                        "vLLM will not start (gpu.lock_unavailable = wait)"
                        if c.gpu.lock_unavailable == "wait"
                        else "vLLM starts without it (gpu.lock_unavailable = continue)"
                    ),
                    'fix the path or its permissions, or set gpu.lock_file = ""',
                )
            )
    # Paths that point into another user's home: a configuration copied from
    # another machine or account.
    named = [
        ("service.workspace", c.service.workspace),
        ("service.home", c.service.home),
        ("fr3.health_file", c.fr3.health_file),
        ("gpu.lock_file", c.gpu.lock_file),
        ("vllm.script", c.vllm.script),
        ("vllm.stop_script", c.vllm.stop_script),
        ("vllm.pid_dir", c.vllm.pid_dir),
        *(("watch.roots", r) for r in c.watch.roots),
    ]
    for key, value in named:
        who = foreign_home(value) if value else None
        if who:
            out.append(
                _check(
                    "warn",
                    key,
                    f"{key} {value} points into the home of another user ({who})",
                    f"a configuration from another machine or account? correct {key} in {where}",
                )
            )
    return out


def allowed_cpus() -> set | None:
    """The CPUs this process may run on (its affinity, which a child it
    starts inherits), None when it cannot be read."""
    try:
        return set(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        return None


def _policy_extra_checks(c) -> list:
    """``gpu.policy_extra_ports``: listed, with who is exempt from
    ``foreign_gpu`` there (nothing is listed while the setting is empty)."""
    g = c.gpu
    if not g.policy_extra_ports:
        return []
    ports = ", ".join(str(int(p)) for p in g.policy_extra_ports)
    ports_all = ", ".join(str(int(p)) for p in [*g.policy_ports, *g.policy_extra_ports])
    limit = f"{g.policy_budget_mib} MiB" if g.policy_budget_mib else "no limit"
    return [
        _check(
            "ok",
            "gpu.policy_extra_ports",
            f"policy ports {ports_all}: the GPU processes of one of our own "
            f"levi-aeri-policy-* units listening there, at most {limit} per unit "
            f"(gpu.policy_budget_mib), are not counted as foreign_gpu; extra "
            f"ports {ports} are not a deployment",
        )
    ]


def _quiet_checks(c) -> list:
    """``gpu.quiet_states`` that keep the gate closed for minutes."""
    states = c.gpu.quiet_states
    if not states:
        return []
    long = [x for x in LONG_STATES if x in states]
    if long:
        return [
            _check(
                "warn",
                "gpu.quiet_states",
                f"gpu.quiet_states lists {', '.join(long)}: a session stays in "
                "that state for minutes, and the gate stays closed (no labelling, "
                "no online judgement) all that time"
                + (
                    "; running is already closed by gpu.busy_states"
                    if "running" in long
                    else ""
                ),
                'list the states in which the robot moves, e.g. ["homing"]',
            )
        ]
    return [
        _check(
            "ok",
            "gpu.quiet_states",
            f"the gate also closes while a session is {', '.join(states)}",
        )
    ]


def _launch_prefix_checks(c) -> list:
    """``vllm.nice`` and ``vllm.cpus`` against this machine: the commands
    exist, and the CPU list names CPUs this process may use (``taskset``
    refuses a list with none of them, and vLLM would then not start)."""
    import shutil

    v, out = c.vllm, []
    if v.nice == -1 and not v.cpus:
        return out
    if c.gpu.mode == "manual":
        out.append(
            _check(
                "warn",
                "vllm.cpus" if v.cpus else "vllm.nice",
                "vllm.nice / vllm.cpus are set but gpu.mode is manual: this "
                "service starts no vLLM, so they are not used",
                "start your own vLLM with nice/taskset, or leave them at -1 / empty",
            )
        )
        return out
    if v.nice != -1:
        if shutil.which("nice") is None:
            out.append(
                _check(
                    "fail",
                    "vllm.nice",
                    "vllm.nice is set but the nice command is not on PATH",
                    "install coreutils, or set vllm.nice = -1",
                )
            )
        else:
            out.append(_check("ok", "vllm.nice", f"vLLM runs at nice {v.nice}"))
    if v.cpus:
        try:
            wanted = set(parse_cpus(v.cpus))
        except ValueError:  # validate() refuses it first
            wanted = set()
        allowed = allowed_cpus()
        if shutil.which("taskset") is None:
            out.append(
                _check(
                    "fail",
                    "vllm.cpus",
                    "vllm.cpus is set but the taskset command is not on PATH",
                    'install util-linux, or set vllm.cpus = ""',
                )
            )
        elif allowed is not None and not wanted & allowed:
            out.append(
                _check(
                    "fail",
                    "vllm.cpus",
                    f"vllm.cpus {v.cpus} names none of the CPUs this process may "
                    f"use ({cpu_text(allowed)}): vLLM could not run",
                    "choose CPUs from that list, or leave vllm.cpus empty",
                )
            )
        elif allowed is not None and wanted - allowed:
            out.append(
                _check(
                    "warn",
                    "vllm.cpus",
                    f"vllm.cpus {v.cpus} names CPUs this process may not use "
                    f"({cpu_text(wanted - allowed)}); vLLM runs on the others "
                    f"({cpu_text(wanted & allowed)})",
                    "correct vllm.cpus",
                )
            )
        else:
            out.append(_check("ok", "vllm.cpus", f"vLLM runs on CPUs {v.cpus}"))
    return out


def cpu_text(cpus) -> str:
    """A set of CPUs as a ``taskset -c`` list ("0-3,8")."""
    runs, ordered = [], sorted(cpus)
    for cpu in ordered:
        if runs and cpu == runs[-1][1] + 1:
            runs[-1][1] = cpu
        else:
            runs.append([cpu, cpu])
    return ",".join(str(a) if a == b else f"{a}-{b}" for a, b in runs)


def _pressure_checks(c) -> list:
    """With the host-pressure refusal on, the PSI files must be readable:
    a kernel without them never refuses, so the setting would do nothing."""
    o = c.online
    if not (o.enabled and o.pressure_avg10_max > 0):
        return []
    missing = [
        k for k in o.pressure_kinds if not os.access(f"/proc/pressure/{k}", os.R_OK)
    ]
    if missing:
        return [
            _check(
                "warn",
                "online.pressure_avg10_max",
                "online.pressure_avg10_max is set but /proc/pressure/"
                f"{{{','.join(missing)}}} cannot be read (a kernel without PSI): "
                "host pressure never refuses an online judgement",
                "boot with psi=1, or set online.pressure_avg10_max = 0",
            )
        ]
    return [
        _check(
            "ok",
            "online.pressure_avg10_max",
            f"online judgements are refused above {o.pressure_avg10_max:g}% "
            f"some avg10 of {', '.join(o.pressure_kinds)}",
        )
    ]


def preflight(config: "Config", *, watching: bool = True) -> list:
    """Refuse (ValueError) a configuration a service cannot run with, naming
    each problem and its fix; returns the warnings otherwise."""
    found = checks(config, watching=watching)
    failed = [c for c in found if c["level"] == "fail"]
    if failed:
        raise ValueError(
            "the live configuration cannot run: "
            + "; ".join(
                c["message"] + (f" (fix: {c['fix']})" if c["fix"] else "")
                for c in failed
            )
        )
    return [c for c in found if c["level"] == "warn"]


def _safe_repr(value) -> str:
    if isinstance(value, int) and not isinstance(value, bool) and value.bit_length() > 1024:
        return "<int overflow>"
    return repr(value)


def _parse_float(value) -> tuple[bool, object]:
    parsed = _finite_real(value)
    if parsed is None:
        return False, value
    return True, parsed


def _fill(cls, data: dict, where: str):
    """A dataclass from a TOML table; unknown keys and wrong types are errors."""
    # A key that is a Python keyword (``yield``) is stored under another
    # attribute name (``yield_``); the TOML key is the keyword.
    attrs = {f.name.rstrip("_"): f.name for f in dataclasses.fields(cls)}
    unknown = sorted(set(data) - set(attrs))
    if unknown:
        raise ValueError(f"Unknown key(s) in [{where}]: {', '.join(unknown)}")
    kwargs = {}
    for key, value in data.items():
        name = attrs[key]
        default = getattr(cls(), name)
        if dataclasses.is_dataclass(default):
            if not isinstance(value, dict):
                raise ValueError(f"[{where}.{key}] must be a table")
            kwargs[name] = _fill(type(default), value, f"{where}.{key}")
            continue
        if isinstance(default, bool):
            ok = isinstance(value, bool)
        elif isinstance(default, int):
            ok = isinstance(value, int) and not isinstance(value, bool)
        elif isinstance(default, float):
            ok, value = _parse_float(value)
        elif isinstance(default, list):
            ok = isinstance(value, list)
        elif isinstance(default, dict):
            ok = isinstance(value, dict)
        else:
            ok = isinstance(value, str)
        if not ok:
            raise ValueError(
                f"{where}.{key} must be {type(default).__name__}, got {_safe_repr(value)}"
            )
        kwargs[name] = value
    return cls(**kwargs)


def from_dict(data: dict, path: str | None = None) -> Config:
    known = {f.name for f in dataclasses.fields(Config)} - {"path"}
    unknown = sorted(set(data) - known)
    if unknown:
        raise ValueError(f"Unknown table(s): {', '.join(unknown)}")
    sections = {
        name: _fill(type(getattr(Config(), name)), value, name)
        for name, value in data.items()
    }
    return Config(**sections, path=path).validate()


def load(path=None, workspace=None) -> Config:
    """The configuration at ``path``, else ``<workspace>/live.toml`` when it
    exists, else the defaults. ``workspace`` overrides ``service.workspace``."""
    data: dict = {}
    source = None
    if path is None and workspace is not None:
        candidate = Path(workspace).expanduser() / "live.toml"
        path = candidate if candidate.is_file() else None
    if path is not None:
        source = str(Path(path).expanduser())
        try:
            data = tomllib.loads(Path(source).read_text())
        except (OSError, tomllib.TOMLDecodeError) as exc:
            raise ValueError(f"Cannot read {source}: {exc}") from exc
    config = from_dict(data, source)
    if workspace is not None:
        config.service.workspace = str(Path(workspace).expanduser().resolve())
    return config


def _toml_key(key) -> str:
    text = str(key)
    if text and all(c.isalnum() and c.isascii() or c in "_-" for c in text):
        return text
    return _toml_value(text)


def _toml_value(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, dict):
        return (
            "{ "
            + ", ".join(f"{_toml_key(k)} = {_toml_value(v)}" for k, v in value.items())
            + " }"
            if value
            else "{}"
        )
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, list):
        return "[" + ", ".join(_toml_value(x) for x in value) + "]"
    text = str(value).replace("\\", "\\\\").replace('"', '\\"')
    return f'"{text}"'


def render(config: Config | None = None, full: bool = False) -> str:
    """The configuration as a TOML file with a comment per table. The tables
    in ``OMIT_TABLES_AT_DEFAULT`` (newer than older readers) are written when
    they differ from their defaults, or always with ``full`` (``levi live
    init``)."""
    config = config or Config()
    notes = {
        "service": "ports, polling and where the service keeps its state",
        "watch": "which rollout directories to follow",
        "fr3": "the FR3 health file the robot side writes",
        "gpu": "when the local model may use the GPU",
        "vllm": "how the local vLLM server is launched",
        "provider": "the LEVI model profile created for the live workspace",
        "pipeline": "what runs on each batch; auto_approve is off by default",
        "resources": "keeping the service light",
        "online": "the online judgement of one episode (interface C5); off by default",
        "judge": "how the judgements word a task instruction (the policy's own is not touched)",
        "gpu.yield": "when the background labelling gives the GPU way (deployment, other GPU users)",
        "queue": "the background labelling queue: modes per dataset are in live/queue.json",
    }
    lines = ["# LEVI live annotation service. docs/LIVE.md describes every setting.\n"]

    def table(name, obj):
        lines.append(f"[{name}]  # {notes.get(name, '')}".rstrip(" #"))
        if isinstance(obj, dict):
            # A table of free keys (``judge.task_text``): one quoted key each.
            lines.extend(f"{_toml_value(k)} = {_toml_value(v)}" for k, v in obj.items())
            lines.append("")
            return
        nested = []
        for f in dataclasses.fields(obj):
            value = getattr(obj, f.name)
            if dataclasses.is_dataclass(value) or isinstance(value, dict):
                child = f"{name}.{f.name.rstrip('_')}"
                if isinstance(value, dict) and not value:
                    continue  # a table of free keys with nothing in it
                if (
                    child in OMIT_TABLES_AT_DEFAULT
                    and not full
                    and value == type(value)()
                ):
                    continue
                nested.append((child, value))
            elif (name, f.name) in OMIT_AT_DEFAULT and value == getattr(
                type(obj)(), f.name
            ):
                continue  # a default newer readers assume and older ones refuse
            else:
                lines.append(f"{f.name} = {_toml_value(value)}")
        lines.append("")
        for child, value in nested:
            table(child, value)

    for f in dataclasses.fields(config):
        if f.name == "path":
            continue
        if f.name == "judge" and not config.judge.task_text:
            continue  # a table older readers do not know: written only once it says something
        if (
            f.name in OMIT_TABLES_AT_DEFAULT
            and not full
            and getattr(config, f.name) == type(getattr(config, f.name))()
        ):
            continue
        table(f.name, getattr(config, f.name))
    return "\n".join(lines)
