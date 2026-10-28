"""Voice input for the client command card of the marvel0 page:

- ``GET /api/levi/marvel0/speech``: whether speech is installed, what the
  worker is doing, and whether it may run now (``gate``). Passive: it never
  starts the worker;
- ``POST /api/levi/marvel0/speech/transcribe``: one WAV recording (16 kHz mono
  16-bit, at most 10 s) in, the transcript out, with the closest of the allowed
  task instructions (``speech_match.py``), and the same transcript split into
  a preview task set (``match.task_set``: ordered steps, each matched on its
  own; nothing runs it);
- ``POST /api/levi/marvel0/speech/match``: the same matching for a transcript
  the person edited. Text only: it never starts the worker (a loaded one may
  translate object names, below);
- ``POST /api/levi/marvel0/speech/release``: stop the worker (idempotent).

**A transcript is a proposal and nothing else.** The page shows it, the person
clicks Use, and only a sentence from the allowed list (the site file's known
instructions; for a restricted model the two it was trained on) can reach the
command card's task instruction. Nothing here builds a command, starts the
client or the arm, or says anything about stopping the robot: speech does not
stop it, the physical e-stop does.

**The sentence as heard.** Every answer with a transcript also carries
``match.as_heard``: the transcript made tidy (``as_heard_sentence``) and the
reason, if any, why the client command card would refuse it as a task
instruction (``command.prompt_problem``, the card's own check, not a copy of
it). The page offers it as one more option, never as the default and, in the
voice run, never by itself; nothing is logged of it.

All four routes are a person's (``person_only``) and need the site file first
(412 without it). Errors have the shape of ``errors.fail``; ``SPEECH_REFUSALS``
lists the codes of this module. **The audio exists only in memory and in the
worker's pipe; the transcript only in the answer to the page.** Neither is
written to a file, an error, a URL or a log line: the log gets the request id,
an outcome word, byte counts and eight characters of an HMAC whose key is made
at random when the process starts (lines of one run can be compared; a known
sentence cannot be looked up).

Guards (``gate``) are read from the policy deploy's passive status (cached for
two seconds): a policy server that is starting or in an unknown state, a deploy
or stop in progress (``operation``, read live), a client connected to it, the
AERI arm lock held, and, while the worker is not loaded, too little free GPU
memory all refuse a transcription. **One exception:** the two parts a hosted
client causes itself (a client connected, the arm lock held) are not a reason
while LEVI's own hosted run waits at its start gate (``_hosted_at_start_gate``:
the run supervisor says ``at_gate``, with no second connection), because that
is where the next episode's instruction is chosen. Any other state of the run
(starting, homing, running, awaiting a label, finishing, held, lost), an
unreadable run state, and a client LEVI did not start refuse as before, and
``_view``, ``_run`` and the idle watcher all go through the same ``gate``, so
a worker loaded at the gate is released within the watcher's period once the
episode starts. The memory part is asked again, under the manager's request
lock, when the worker turns out to need a cold start (``may_start``), and the
manager's idle watcher asks the other parts every two seconds and releases a
loaded worker once they close (``set_guard``). The physical GPU lock is not
taken (it would stop a policy deploy), and ``levi/inference/gpu.py`` is not
used (its quiet-GPU rule would refuse exactly while the policy server runs).

**Translated object names.** The sentence in the datasets' phrasing
(``speech_template``) needs English object names. A Chinese name outside the
matcher's lexicon is asked of the loaded worker's text model (forward
translation, back-translation, same-object judgement), and only an answer that
passes ``speech_translate.judge`` fills the slot. This never starts a worker,
runs only while the gate is open, and loads the text model only when the GPU
has the model's ``TRANSLATE_VRAM_MIB`` plus the site margin free. Verdicts are kept in
memory (``_TRANSLATED_MAX``, per text model), never on disk or in a log.
"""

import hashlib
import hmac
import json
import logging
import re
import secrets
import threading
import time
from collections import OrderedDict, deque
from collections.abc import Callable

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect

from levi.stt import manager as stt_manager
from levi.stt import settings as stt_settings
from levi.stt import wav as stt_wav
from levi.stt.errors import SttError

from . import command, deploy_api, models, run_api
from . import site as marvel0_site
from .deploy_api import person_only
from .errors import fail
from .record import REQUEST_ID

router = APIRouter(prefix="/api/levi/marvel0", tags=["marvel0"])
log = logging.getLogger("levi.marvel0.speech")

STATUS_SCHEMA = "levi.marvel0.speech.status.v1"
RESULT_SCHEMA = "levi.marvel0.speech.v1"
MATCH_SCHEMA = "levi.marvel0.speech.match.v1"
MATCH_MAX_BYTES = 8 * 1024
MATCH_MAX_CHARS = 500
MODEL_ID_MAX = 120

# code -> (HTTP status, message). The messages hold no path and no transcript;
# a few take the facts of the refusal (the extra keys) through ``{}`` fields.
SPEECH_REFUSALS = {
    "request_id_invalid": (
        400,
        "request_id is 8-80 characters of A-Z, a-z, 0-9 and . _ : -",
    ),
    "speech_body_invalid": (400, "The request body is not valid"),
    "audio_too_short": (400, "The recording is shorter than 0.3 seconds"),
    "audio_too_large": (
        413,
        "The recording is longer than {max_seconds} seconds or larger than {max_bytes} bytes",
    ),
    "audio_format": (
        415,
        "Send 16 kHz mono 16-bit PCM WAV audio with Content-Type audio/wav",
    ),
    "speech_not_installed": (503, "The speech worker is not installed on this machine"),
    "speech_model_missing": (503, "The speech model is not installed"),
    "speech_manifest_mismatch": (
        503,
        "The speech model files do not match their manifest",
    ),
    "speech_gpu_unreadable": (503, "The GPU's memory use could not be read"),
    "speech_policy_starting": (
        409,
        "The policy server is starting or its state is unknown; try again when it has settled",
    ),
    "speech_client_connected": (
        409,
        "A client is connected to the policy server; speech input is off while it runs",
    ),
    "speech_arm_in_use": (
        409,
        "The arm lock is held or could not be read; speech input is off while a run uses the arm",
    ),
    "speech_gpu_insufficient": (
        409,
        (
            "{free_mib} MiB of GPU memory are free; the speech model needs "
            "{required_mib} MiB ({reserved_mib} + {margin_mib})"
        ),
    ),
    "speech_allowed_set_invalid": (
        412,
        "The known task instructions of the site file cannot be told apart reliably",
    ),
    "speech_busy": (
        429,
        "One transcription at a time, and at most {limit} a minute; try again shortly",
    ),
    "speech_failed": (502, "The speech worker failed; try again"),
    "speech_timeout": (504, "The speech worker did not answer in time"),
}

# The limits a page may show with these refusals.
FACTS = {
    "audio_too_large": {
        "max_seconds": stt_settings.MAX_SECONDS,
        "max_bytes": stt_settings.MAX_BYTES,
    },
    "speech_busy": {"limit": stt_settings.RATE_PER_MINUTE},
}
# gate reason -> refusal code, in the order the first one is reported
GATE_CODES = {
    "policy_starting": "speech_policy_starting",
    "client_connected": "speech_client_connected",
    "arm_in_use": "speech_arm_in_use",
    "gpu_insufficient": "speech_gpu_insufficient",
    "gpu_unreadable": "speech_gpu_unreadable",
}
# SttError code -> refusal code
STT_CODES = {
    "busy": "speech_busy",
    "not_installed": "speech_not_installed",
    "model_missing": "speech_model_missing",
    "manifest_mismatch": "speech_manifest_mismatch",
    "timeout": "speech_timeout",
    "audio_invalid": "audio_format",
    "audio_too_long": "audio_too_large",
    # A policy deploy holds the manager off (``Manager.held_off``).
    "held": "speech_policy_starting",
}
WAV_CODES = {
    "format": "audio_format",
    "too_short": "audio_too_short",
    "too_long": "audio_too_large",
    "too_large": "audio_too_large",
}


def manager() -> stt_manager.Manager:
    """The process's speech worker manager, with this module's gate guard
    registered (tests replace this function)."""
    mgr = stt_manager.get()
    mgr.set_guard(_guard_closed)
    return mgr


def refuse(code: str, **extra) -> HTTPException:
    """The refusal ``code`` as an ``HTTPException``; the facts that belong to
    it (the limits) are added, and ``extra`` says more."""
    status, text = SPEECH_REFUSALS[code]
    extra = {**FACTS.get(code, {}), **extra}
    try:
        message = text.format(**extra)
    except (KeyError, IndexError):
        message = text
    return fail(status, code, message, **extra)


class RateLimit:
    """At most ``limit`` takes in any ``window`` seconds, in this process."""

    def __init__(self, limit: int, window: float, clock=time.monotonic):
        self.limit, self.window, self.clock = limit, window, clock
        self._hits: deque = deque()
        self._lock = threading.Lock()

    def take(self) -> float:
        """0.0 when allowed (and counted); else the seconds until a slot frees."""
        with self._lock:
            now = self.clock()
            while self._hits and now - self._hits[0] >= self.window:
                self._hits.popleft()
            if len(self._hits) >= self.limit:
                return max(0.1, self.window - (now - self._hits[0]))
            self._hits.append(now)
            return 0.0

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


RATE = RateLimit(stt_settings.RATE_PER_MINUTE, 60.0)


# Made once per process and never stored: the fingerprints of one run can be
# compared with each other, but nobody can hash the known instructions and
# look up which one was said.
_AUDIT_KEY = secrets.token_bytes(32)


def _fingerprint(data: bytes) -> str:
    return hmac.new(_AUDIT_KEY, data, hashlib.sha256).hexdigest()[:8]


def _audit(request_id: str, outcome: str, **facts: int | str) -> None:
    """One log line. Only the request id (validated), a code and numbers or
    hash prefixes: never a transcript, never audio."""
    detail = " ".join(f"{key}={value}" for key, value in facts.items())
    log.info("speech request_id=%s outcome=%s %s", request_id, outcome, detail)


# ---------------------------------------------------------------- the guards


def gate(site, status, loaded: bool) -> list:
    """Why a transcription may not run now: ``[(reason, extra)]`` in the order
    they are reported (empty when it may). ``status`` is the policy deploy's
    ``levi.marvel0.deploy.v1`` document, or ``None`` when it could not be read:
    unknown counts as a policy server that is starting. ``loaded`` says the
    worker already holds its GPU memory, so the memory check is skipped. The
    connected client and the held arm lock are no reason while LEVI's own
    hosted client waits at its start gate (``_hosted_at_start_gate``)."""
    if not isinstance(status, dict):
        return [("policy_starting", {})]
    reasons: list = []
    in_use: list = []  # the two reasons a hosted client at its gate lifts
    listener = status.get("listener")
    established = listener.get("established") if isinstance(listener, dict) else None
    unsettled = status.get("state") in ("starting", "unknown") or not isinstance(
        status.get("state"), str
    )
    # A deploy or a stop in progress: ``operation`` is filled live (outside
    # the status cache) from the start of the transaction, while ``state`` can
    # still say ``idle`` until the intent record is written.
    if status.get("operation") is not None:
        unsettled = True
    if isinstance(established, bool) or not isinstance(established, int):
        unsettled = True  # a client cannot be ruled out
    if unsettled:
        reasons.append(("policy_starting", {}))
    elif established > 0:
        in_use.append(("client_connected", {"established": established}))
    # The arm lock row of the deploy's checks is its own ``_check_arm``: held or
    # unreadable is "in use", and so is a row that is missing.
    row = next(
        (
            c
            for c in status.get("checks") or ()
            if isinstance(c, dict) and c.get("code") == "arm_lock"
        ),
        None,
    )
    if row is None or row.get("level") != "ok":
        in_use.append(("arm_in_use", {}))
    # Asked only when one of the two would refuse, so a plain refusal or an
    # open gate reads nothing of the run.
    if in_use and not _hosted_at_start_gate():
        reasons += in_use
    if not loaded:
        reasons += _gpu_reasons(site, status.get("gpu"))
    return reasons


def _hosted_at_start_gate() -> bool:
    """Whether LEVI's own hosted client waits at its start gate, between two
    episodes, and nothing else is connected to the policy server. The run
    supervisor decides (its state ``at_gate`` needs the client's own session
    file, a confirmed gate prompt and a live launcher); every other state of
    the run, a client this page did not start (no live hosted run) and a run
    that cannot be read are False: the gate stays closed. Used by ``gate``
    only."""
    try:
        sup = run_api.supervisor()
        # ``active`` reads memory only: with no live hosted run nothing else
        # is read (the full view also runs the start checks).
        if sup.active() is None:
            return False
        doc = sup.view()
    except Exception as exc:  # noqa: BLE001 - unreadable is "not at the gate"
        log.warning("the hosted run could not be read (%s)", type(exc).__name__)
        return False
    if not isinstance(doc, dict) or doc.get("state") != "at_gate":
        return False
    # The supervisor holds a run whose second connection lasts about 1.5 s (a
    # probe of milliseconds is not held); until then, or when the connections
    # cannot be counted, it is not the hosted client alone: the gate stays shut.
    clients = doc.get("clients")
    return isinstance(clients, int) and not isinstance(clients, bool) and clients <= 1


def _gpu_reasons(site, gpu, reserved: int = stt_settings.STT_VRAM_MIB) -> list:
    free = gpu.get("free_mib") if isinstance(gpu, dict) else None
    if (
        not isinstance(gpu, dict)
        or gpu.get("state") != "ok"
        or isinstance(free, bool)
        or not isinstance(free, int)
    ):
        return [("gpu_unreadable", {})]
    margin = site.gpu.margin_mib
    needed = reserved + margin
    if free < needed:
        return [
            (
                "gpu_insufficient",
                {
                    "free_mib": free,
                    "required_mib": needed,
                    "reserved_mib": reserved,
                    "margin_mib": margin,
                },
            )
        ]
    return []


def _policy_status():
    """The policy deploy's passive status (cached two seconds), or ``None``."""
    try:
        return deploy_api.supervisor().status()
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001 - unreadable is "unknown", never a 500
        log.warning("the policy status could not be read (%s)", type(exc).__name__)
        return None


def _loaded(state: dict) -> bool:
    return state["state"] in ("loading", "ready", "busy")


def _guard_closed() -> bool:
    """For the manager's idle watcher: whether a loaded worker must go because
    the gate closed (a policy server starting, a client connected, the arm
    lock held; the hosted client at its start gate does not close it, the
    episode that starts does). The memory part is not asked: the worker
    already holds its memory. A site file that cannot be read raises, which
    counts as closed."""
    return bool(gate(marvel0_site.require(), _policy_status(), loaded=True))


def _cold_start_check(site):
    """``may_start`` for ``Manager.transcribe``: the whole gate, read again
    without a loaded worker, right before a worker is started."""

    def check() -> None:
        blocked = gate(site, _policy_status(), loaded=False)
        if blocked:
            reason, extra = blocked[0]
            raise refuse(GATE_CODES[reason], reasons=[r for r, _ in blocked], **extra)

    return check


# ---------------------------------------------------------------- matching


def _matcher():
    # Imported on first use: the service starts, and every other marvel0 route
    # works, without loading the matcher and its lexicon.
    from . import speech_match

    return speech_match


def _allowed(site, model_id) -> tuple:
    """``(allowed sentences, family)``: the two a restricted model was trained
    on, else the site file's known task instructions."""
    allowed, family = tuple(site.prompts.known), "all"
    if model_id is not None:
        model = models.get(site, model_id)
        if model is None:
            raise fail(
                422, "model_unknown", "this model is not offered", field="model_id"
            )
        if model.restricted:
            allowed, family = tuple(models.RESTRICTED_PROMPTS), "restricted"
    try:
        problems = _matcher().check_allowed_set(allowed)
    except ValueError as exc:
        log.warning("the allowed set was refused (%s)", type(exc).__name__)
        raise refuse("speech_allowed_set_invalid") from None
    if isinstance(problems, (list, tuple, set, frozenset)) and problems:
        log.warning("the allowed set was refused (%d problems)", len(problems))
        raise refuse("speech_allowed_set_invalid")
    return allowed, family


def _allowed_revision(allowed, family: str) -> str:
    payload = json.dumps(
        [family, list(allowed)], ensure_ascii=False, separators=(",", ":")
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


# The most steps a task set may carry (``speech_match.MAX_SPOKEN_STEPS``).
TASK_SET_MAX_STEPS = 12


def _check_task_set(result: dict, allowed: tuple) -> None:
    """The route's own check of the matcher's answer before it leaves: every
    sentence it names (the best and the alternatives of the result and of every
    task set step) is an element of the allowed list, which is the list the
    result says it used; a vetoed or refused result has no steps; a task set is
    present and has at most ``TASK_SET_MAX_STEPS`` steps. The task set is a
    preview, never a command; this is the second lock on what it can offer.
    Raises ``ValueError`` or ``TypeError`` (the caller answers ``speech_failed``)."""
    known = list(allowed)
    if result.get("allowed") != known:
        raise ValueError("the result names another allowed list")

    def sentence(item) -> bool:
        return (
            isinstance(item, dict)
            and isinstance(item.get("prompt"), str)
            and item["prompt"] in known
        )

    def offered(best, alternatives) -> None:
        if best is not None and not sentence(best):
            raise ValueError("a sentence outside the allowed list")
        if not isinstance(alternatives, list) or not all(
            sentence(item) for item in alternatives
        ):
            raise ValueError("an alternative outside the allowed list")

    offered(result.get("best"), result.get("alternatives"))
    task_set = result.get("task_set")
    if not isinstance(task_set, dict) or not isinstance(task_set.get("steps"), list):
        raise TypeError("the result has no task set")
    steps = task_set["steps"]
    if len(steps) > TASK_SET_MAX_STEPS:
        raise ValueError("a task set with too many steps")
    vetoed = result.get("flag") is not None or result.get("tier") == "V"
    if steps and (vetoed or task_set.get("refused") is not None):
        raise ValueError("a vetoed or refused utterance has a task set")
    for step in steps:
        if not isinstance(step, dict):
            raise TypeError("a task set step is not an object")
        offered(step.get("best"), step.get("alternatives"))


def _match(
    transcript: str, allowed: tuple, family: str, translator=None, as_heard=None
):
    try:
        result = _matcher().match_transcript(transcript, allowed, family=family)
        _check_task_set(result, allowed)
        return {
            **result,
            "allowed_revision": _allowed_revision(allowed, family),
            "generated": _generated(transcript, family, translator),
            "as_heard": as_heard,
        }
    except Exception as exc:  # noqa: BLE001 - the text is not in the log, only the kind
        log.warning("matching failed (%s)", type(exc).__name__)
        raise refuse("speech_failed") from None


# ------------------------------------------------------------- as heard ----
_SENTENCE_END = re.compile(r"[\s.!?\u3002\uff01\uff1f]+$")


def as_heard_sentence(transcript: str) -> str:
    """What the person said as a task instruction would be written: white
    space trimmed and folded, sentence-ending punctuation (. ! ? and the
    full-width 。！？) dropped, lower case (the datasets' instructions are
    lower case). Chinese stays as it is. Empty when nothing is left."""
    folded = " ".join(transcript.split())
    return _SENTENCE_END.sub("", folded).lower()


def _as_heard(site, model_id, transcript: str) -> dict | None:
    """``{"prompt", "problem"}`` for the sentence as heard, or ``None`` when
    nothing is left of it (or the check itself broke: it never fails a match).
    ``problem`` is the reason the client command card would refuse it for this
    model (``command.prompt_problem``; with no model, the same text rule the
    card applies first), else ``None``."""
    sentence = as_heard_sentence(transcript)
    if not sentence:
        return None
    try:
        model = models.get(site, model_id) if model_id else None
        problem = (
            command.prompt_problem(sentence, site, model)
            if model is not None
            else marvel0_site.prompt_reason(sentence, site.caps.prompt_max_chars)
        )
    except Exception as exc:  # noqa: BLE001 - the text is not in the log, only the kind
        log.warning("the sentence as heard was not checked (%s)", type(exc).__name__)
        return None
    return {"prompt": sentence, "problem": problem}


# ------------------------------------------------------------ generated ----
# The datasets' instructions with their episode counts, read once per catalog
# revision: the frames a spoken task is written in (speech_template).
_frames_lock = threading.Lock()
_frames_cache: tuple[tuple, object] | None = None


def _counted_datasets(items: dict) -> list[tuple[str, dict]]:
    """The catalog entries whose instructions count: not a namespace (it
    shares its base's episodes), and with a folder to read."""
    return [
        (name, entry)
        for name, entry in sorted(items.items())
        if isinstance(entry, dict)
        and not entry.get("base")
        and (entry.get("view") or entry.get("path"))
    ]


def _catalog_key(counted: list[tuple[str, dict]]) -> tuple:
    return tuple((name, str(entry.get("revision"))) for name, entry in counted)


def _dataset_instructions() -> tuple[tuple, dict[str, int]]:
    """``(catalog key, {instruction: episodes})`` over the registered datasets
    (a namespace shares its base's episodes and is not counted twice)."""
    from pathlib import Path

    from levi import catalog

    from . import speech_template

    counted = _counted_datasets(catalog.datasets())
    rows: list[tuple[str, int]] = []
    for _name, entry in counted:
        rows.extend(_episode_tasks(Path(entry.get("view") or entry.get("path"))))
    return _catalog_key(counted), speech_template.counts_from(rows)


def _task_strings(tasks) -> list[str]:
    """The instructions of one episode row: a list of strings, else none (a
    lone string is not iterated letter by letter)."""
    if not isinstance(tasks, (list, tuple)):
        return []
    return [task for task in tasks if isinstance(task, str)]


def _episode_tasks(root) -> list[tuple[str, int]]:
    """(instruction, episodes) of one dataset; a malformed row is skipped, an
    unreadable dataset gives none, and neither stops the others."""
    from collections import Counter

    counts: Counter[str] = Counter()
    try:
        episodes = root / "meta/episodes.jsonl"
        if episodes.is_file():
            with episodes.open(encoding="utf-8") as handle:
                for line in handle:
                    try:
                        row = json.loads(line) if line.strip() else None
                    except ValueError:
                        continue
                    if isinstance(row, dict):
                        counts.update(_task_strings(row.get("tasks")))
            return list(counts.items())
        files = sorted((root / "meta/episodes").glob("chunk-*/file-*.parquet"))
        if files:
            import pyarrow.parquet as pq

            for file in files:
                table = pq.read_table(file, columns=["tasks"])
                for tasks in table.column("tasks").to_pylist():
                    counts.update(_task_strings(tasks))
    except Exception as exc:  # noqa: BLE001 - one dataset never stops the others
        log.warning("a dataset's instructions were not read (%s)", type(exc).__name__)
        return []
    return list(counts.items())


def _frames():
    global _frames_cache
    from levi import catalog

    from . import speech_template

    key = _catalog_key(_counted_datasets(catalog.datasets()))
    with _frames_lock:
        if _frames_cache is not None and _frames_cache[0] == key:
            return _frames_cache[1]
    key, counts = _dataset_instructions()
    frames = speech_template.learn_frames(counts)
    with _frames_lock:
        _frames_cache = (key, frames)
    return frames


def _generated(transcript: str, family: str, translator=None) -> dict:
    """A sentence in the datasets' most common phrasing (labelled generated),
    or the reason there is none. Its failure never fails the match.
    ``translator`` (``_translator``) answers for Chinese object names outside
    the lexicon; without it they stay untranslated."""
    from . import speech_template

    try:
        frames = _frames()
        result = speech_template.generate(transcript, frames, family=family)
        verdicts: dict = {}
        why = None
        # The model is asked only when names are all that is missing.
        if result["status"] == "untranslated" and translator is not None:
            verdicts, why = translator(result["untranslated"])
            if any(v.ok for v in verdicts.values()):
                result = speech_template.generate(
                    transcript,
                    frames,
                    family=family,
                    translate=lambda said: (
                        verdicts[said].english
                        if said in verdicts and verdicts[said].ok
                        else None
                    ),
                )
        return {
            **result,
            "translations": [_verdict_view(v) for v in verdicts.values()],
            "untranslated_why": why if result["untranslated"] else None,
        }
    except Exception as exc:  # noqa: BLE001 - the match stands without it
        log.warning("generation failed (%s)", type(exc).__name__)
        return {
            "status": "no_frame",
            "prompt": None,
            "frames": [],
            "episodes": 0,
            "slots": [],
            "untranslated": [],
            "dataset_original": None,
            "repairs": [],
            "translations": [],
            "untranslated_why": None,
        }


# ------------------------------------------------------------ translation ----
_TRANSLATED_MAX = 256
_translated: OrderedDict = OrderedDict()  # (text model, name) -> Verdict
_translated_lock = threading.Lock()
# SttError codes of ``Manager.translate`` -> ``untranslated_why``.
TRANSLATE_WHY = {
    "busy": "busy",
    "not_loaded": "not_loaded",
    "translate_unavailable": "not_installed",
    "translate_invalid": "failed",
    "translate_blocked": "blocked",
    "translate_gpu": "gpu_memory",
    "no_time": "no_time",
}
# Each translation is up to 12 short generations on the GPU; the match route
# has no rate limit of its own, so translations get one (as transcriptions).
TRANSLATE_RATE = RateLimit(stt_settings.RATE_PER_MINUTE, 60.0)


def _verdict_view(verdict) -> dict:
    return {
        "said": verdict.said,
        "english": verdict.english,
        "back": verdict.back,
        "check": verdict.check or None,
        "ok": verdict.ok,
        "reason": verdict.reason,
        "known_as": list(verdict.known_as),
    }


def _text_model_check(site) -> Callable[[], None]:
    """``may_load`` for ``Manager.translate``: the gate is open and the GPU has
    room for the text model (its ``TRANSLATE_VRAM_MIB`` plus the site margin). The
    status is read fresh: the cached one may be from before the speech worker
    itself loaded (a cold start takes about a second), and would count its
    memory as free."""

    def check() -> None:
        try:
            deploy_api.supervisor().invalidate()
        except Exception as exc:  # noqa: BLE001 - no fresh reading, no load
            log.warning(
                "the policy status cache could not be cleared (%s)", type(exc).__name__
            )
            raise SttError(
                "translate_gpu", "the GPU memory cannot be read now"
            ) from None
        status = _policy_status()
        if gate(site, status, loaded=True):
            raise SttError("translate_blocked", "the speech gate is closed")
        gpu = status.get("gpu") if isinstance(status, dict) else None
        if _gpu_reasons(site, gpu, stt_settings.translate_vram_mib()):
            raise SttError(
                "translate_gpu", "too little free GPU memory for the text model"
            )

    return check


def _translator(site, request_id: str, budget_s: float) -> Callable:
    """``names -> ({name: Verdict}, why)`` for ``_generated``: the checked
    translations of the Chinese object names the template could not fill
    (``speech_template.generate``'s ``untranslated``), and, when some got none,
    why (``untranslated_why``: ``off``, ``not_installed``, ``too_many``,
    ``blocked``, ``not_loaded``, ``busy``, ``rate_limit``, ``gpu_memory``,
    ``no_time`` or ``failed``). ``budget_s`` counts from now: what is left of it when the
    names are asked bounds the translation."""
    deadline = time.monotonic() + budget_s

    def translate(names: list[str]) -> tuple[dict, str | None]:
        from . import speech_translate

        state = stt_settings.translation_state()
        if state != "ready":
            return {}, "off" if state == "off" else "not_installed"
        model = stt_settings.translate_model_name()
        verdicts: dict = {}
        with _translated_lock:
            for name in names:
                if (model, name) in _translated:
                    _translated.move_to_end((model, name))
                    verdicts[name] = _translated[(model, name)]
        missing = [name for name in names if name not in verdicts]
        if not missing:
            return verdicts, None
        if len(missing) > stt_settings.TRANSLATE_MAX_NAMES or any(
            len(name) > stt_settings.TRANSLATE_MAX_CHARS for name in missing
        ):
            return verdicts, "too_many"
        if gate(site, _policy_status(), loaded=True):
            return verdicts, "blocked"
        left = deadline - time.monotonic()
        if left < stt_settings.TRANSLATE_MIN_S:
            return verdicts, "no_time"
        refused = manager().can_translate()
        if refused is not None:
            return verdicts, TRANSLATE_WHY.get(refused, "failed")
        if TRANSLATE_RATE.take():
            return verdicts, "rate_limit"
        try:
            answer = manager().translate(
                request_id, missing, _text_model_check(site), timeout_s=left
            )
        except SttError as exc:
            return verdicts, TRANSLATE_WHY.get(exc.code, "failed")
        with _translated_lock:
            for item in answer.items:
                verdict = speech_translate.judge(
                    item["name"], item["english"], item["chinese"], item["same"]
                )
                verdicts[item["name"]] = verdict
                _translated[(model, item["name"])] = verdict
                _translated.move_to_end((model, item["name"]))
            while len(_translated) > _TRANSLATED_MAX:
                _translated.popitem(last=False)
        log.info(
            "speech translate names=%d passed=%d loaded_now=%s infer_ms=%d",
            len(missing),
            sum(verdicts[n].ok for n in missing),
            answer.loaded_now,
            answer.infer_ms,
        )
        return {name: verdicts[name] for name in names}, None

    return translate


# ---------------------------------------------------------------- reading a request


def _declared_over(request: Request, limit: int) -> bool:
    declared = request.headers.get("content-length", "")
    return declared.isdigit() and int(declared) > limit


async def _read_limited(request: Request, limit: int, code: str) -> bytes:
    """The body, at most ``limit`` bytes: a larger ``Content-Length`` is refused
    before anything is read, and the stream is counted as it arrives, so a
    sender that lies or sends no length is stopped at the cap too."""
    if _declared_over(request, limit):
        raise refuse(code)
    chunks, total = [], 0
    try:
        async for chunk in request.stream():
            total += len(chunk)
            if total > limit:
                raise refuse(code)
            chunks.append(chunk)
    except ClientDisconnect:
        raise refuse("speech_body_invalid") from None
    return b"".join(chunks)


# ---------------------------------------------------------------- routes


def _view(site, model_id=None) -> dict:
    mgr = manager()
    state = mgr.status()
    present = mgr.installed()
    reasons = [r for r, _ in gate(site, _policy_status(), _loaded(state))]
    revision = None
    try:
        allowed, family = _allowed(site, model_id)
        revision = _allowed_revision(allowed, family)
    except HTTPException as exc:
        if exc.detail.get("code") != "speech_allowed_set_invalid":
            raise
        reasons.append("allowed_set_invalid")
    shown, reason = state["state"], state["reason"]
    if not (present.worker and present.model):
        code = "speech_not_installed" if not present.worker else "speech_model_missing"
        shown, reason = "unavailable", {"code": code, "text": SPEECH_REFUSALS[code][1]}
    return {
        "schema": STATUS_SCHEMA,
        "allowed_revision": revision,
        "state": shown,
        "reason": reason,
        "installed": {"worker": present.worker, "model": present.model},
        "model": state["model"],
        "device": state["device"],
        "limits": {
            "max_seconds": stt_settings.MAX_SECONDS,
            "max_bytes": stt_settings.MAX_BYTES,
        },
        "idle_seconds": stt_settings.IDLE_SECONDS,
        "gate": {"allowed": not reasons, "reasons": reasons},
    }


@router.get("/speech", dependencies=[Depends(person_only)])
def speech_status(model_id: str | None = None):
    """What speech input can do now (for the model of the form, when
    ``model_id`` is given). Passive: starts nothing."""
    if model_id is not None and len(model_id) > MODEL_ID_MAX:
        raise fail(422, "model_unknown", "this model is not offered", field="model_id")
    return _view(marvel0_site.require(), model_id or None)


@router.post("/speech/release", dependencies=[Depends(person_only)])
def speech_release():
    """Stop the speech worker and free its GPU memory (idempotent)."""
    marvel0_site.require()
    manager().release()
    return {"state": "off", "released": True}


@router.post("/speech/match", dependencies=[Depends(person_only)])
async def speech_match_text(request: Request):
    """Match a transcript the person edited. Text only: no audio, and no
    worker is started (a loaded one may translate object names)."""
    site = await run_in_threadpool(marvel0_site.require)
    raw = await _read_limited(request, MATCH_MAX_BYTES, "speech_body_invalid")
    try:
        body = json.loads(raw)
    except ValueError:
        raise refuse("speech_body_invalid") from None
    transcript = body.get("transcript") if isinstance(body, dict) else None
    model_id = body.get("model_id") if isinstance(body, dict) else None
    if (
        not isinstance(transcript, str)
        or not transcript.strip()
        or len(transcript) > MATCH_MAX_CHARS
        or set(body) - {"transcript", "model_id"}
        or not (model_id is None or isinstance(model_id, str))
        or (model_id is not None and len(model_id) > MODEL_ID_MAX)
    ):
        raise refuse("speech_body_invalid")
    return await run_in_threadpool(_match_text, site, transcript, model_id or None)


def _match_text(site, transcript: str, model_id) -> dict:
    translator = _translator(
        site, f"match:{secrets.token_hex(6)}", stt_settings.MATCH_BUDGET_S
    )
    allowed, family = _allowed(site, model_id)
    started = time.monotonic()
    match = _match(
        transcript,
        allowed,
        family,
        translator,
        _as_heard(site, model_id, transcript),
    )
    took = _ms(time.monotonic() - started)
    return {
        "schema": MATCH_SCHEMA,
        "match": match,
        "timing_ms": {"match": took, "total": took},
    }


@router.post("/speech/transcribe", dependencies=[Depends(person_only)])
async def speech_transcribe(request: Request):
    """One recording in, the transcript and the closest allowed instruction out."""
    site = await run_in_threadpool(marvel0_site.require)
    request_id = request.query_params.get("request_id", "")
    if not REQUEST_ID.fullmatch(request_id):
        raise refuse("request_id_invalid")
    model_id = request.query_params.get("model_id") or None
    if model_id is not None and len(model_id) > MODEL_ID_MAX:
        raise fail(422, "model_unknown", "this model is not offered", field="model_id")
    media = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if media != stt_wav.CONTENT_TYPE:
        _audit(request_id, "audio_format")
        raise refuse("audio_format")
    if _declared_over(request, stt_settings.MAX_BYTES):
        _audit(request_id, "audio_too_large")
        raise refuse("audio_too_large")
    wait = RATE.take()
    if wait:
        _audit(request_id, "speech_busy", reason="rate_limit")
        raise refuse("speech_busy", reason="rate_limit", retry_after_s=round(wait, 1))
    try:
        body = await _read_limited(request, stt_settings.MAX_BYTES, "audio_too_large")
    except HTTPException as exc:
        _audit(request_id, exc.detail["code"])
        raise
    return await run_in_threadpool(_transcribe, site, request_id, model_id, body)


def _transcribe(site, request_id: str, model_id, body: bytes) -> dict:
    facts = {"audio_bytes": len(body), "audio_mac": _fingerprint(body)}
    try:
        answer = _run(site, request_id, model_id, body, facts)
    except HTTPException as exc:
        _audit(request_id, exc.detail["code"], **facts)
        raise
    _audit(request_id, "heard" if answer["heard"] else "not_heard", **facts)
    return answer


def _ms(seconds: float) -> int:
    return max(0, round(seconds * 1000))


def _run(site, request_id: str, model_id, body: bytes, facts: dict) -> dict:
    began = time.monotonic()
    # The translation's share of the page's wait starts now, not after the
    # transcription.
    translator = _translator(
        site, f"{request_id}:names", stt_settings.TRANSCRIBE_BUDGET_S
    )
    try:
        stt_wav.parse(body)
    except stt_wav.WavError as exc:
        raise refuse(WAV_CODES[exc.code]) from None
    allowed, family = _allowed(site, model_id)
    mgr = manager()
    present = mgr.installed()
    if not present.worker:
        raise refuse("speech_not_installed")
    if not present.model:
        raise refuse("speech_model_missing")
    blocked = gate(site, _policy_status(), _loaded(mgr.status()))
    if blocked:
        reason, extra = blocked[0]
        raise refuse(GATE_CODES[reason], reasons=[r for r, _ in blocked], **extra)
    try:
        result = mgr.transcribe(
            request_id, body, site.unit.cpu_affinity, _cold_start_check(site)
        )
    except SttError as exc:
        if exc.code == "busy":
            raise refuse("speech_busy", reason="in_flight") from None
        raise refuse(STT_CODES.get(exc.code, "speech_failed")) from None
    match = None
    match_ms = 0
    if result.heard:
        facts.update(
            chars=len(result.text), text_mac=_fingerprint(result.text.encode())
        )
        matching = time.monotonic()
        match = _match(
            result.text,
            allowed,
            family,
            translator,
            _as_heard(site, model_id, result.text),
        )
        match_ms = _ms(time.monotonic() - matching)
    total_ms = _ms(time.monotonic() - began)
    # Numbers only: where the wait went (the page shows them).
    facts.update(
        load_ms=result.load_ms,
        infer_ms=result.infer_ms,
        match_ms=match_ms,
        total_ms=total_ms,
    )
    return {
        "schema": RESULT_SCHEMA,
        "ok": True,
        "request_id": request_id,
        "heard": result.heard,
        "reason": result.reason,
        "transcript": result.text,
        "language": result.language,
        "match": match,
        "engine": {
            "model": stt_settings.model_name(),
            "device": stt_settings.DEVICE,
            "loaded_now": result.loaded_now,
        },
        "timing_ms": {
            "load": result.load_ms,
            "infer": result.infer_ms,
            "match": match_ms,
            "total": total_ms,
        },
    }
