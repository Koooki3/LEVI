"""The hosted evaluation run of the marvel0 page (``run.py``):

- ``GET /api/levi/marvel0/run``: the ``levi.marvel0.run.v1`` document: the state
  of the client this page started, what each action would do and why it is not
  offered, the start checks, the open confirmation token;
- ``POST /api/levi/marvel0/run/challenge``: a one-time 30-second token for the
  next action (``start``, ``enter``, ``label``, ``exit_home``, ``end_at_gate``);
- ``POST /api/levi/marvel0/run/start``: start the client (off mode) for a form;
- ``POST /api/levi/marvel0/run/key``: press one key the state allows;
- ``POST /api/levi/marvel0/run/hold``: freeze the client (SIGSTOP of its group);
- ``POST /api/levi/marvel0/run/end``: end a held, lost or still starting client;
- ``GET /api/levi/marvel0/run/log``: the printable tail of the client's log;
- ``GET /api/levi/marvel0/run/frame?camera=side|wrist``: the newest camera frame of
  the episode being recorded, as a JPEG read from the client's raw video file
  (``live_frame.py``; a read, and no picture between episodes).

The writes are **a person's**: the same local authentication as the policy
deploy, and any Bearer credential is refused (``deploy_api.person_only``). Each
carries a ``request_id`` (answered again, never acted on twice), the typed
phrase it needs, and (start, keys) the token the page asked for a moment
before. Every write acts only in the product LEVI and holds the machine-wide
run lock; hold waits for neither. **These checks stop mistakes, not another
program of the same account**; the real barriers are Franka Desk and the
physical emergency stop, and no control here is one.

Errors have the shape of ``errors.fail``; FastAPI's own 422 answers a malformed
body. No answer names a path.
"""

import threading
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, ConfigDict, Field, FiniteFloat

from . import live_frame, run, stack_act
from .deploy_api import person_only
from .errors import fail

router = APIRouter(prefix="/api/levi/marvel0", tags=["marvel0"])

_LOCK = threading.Lock()
_SUPERVISOR: list = []  # the process's one Supervisor, built on first use


def supervisor() -> run.Supervisor:
    """The process's supervisor (tests replace this function)."""
    with _LOCK:
        if not _SUPERVISOR:
            _SUPERVISOR.append(run.Supervisor(run.production_host()))
        return _SUPERVISOR[0]


def active_job() -> dict | None:
    """The running client as a job row (``kind``, ``id``, ``running_seconds``)
    for ``levi stop`` and the deploy's stop, or None. Reads memory only."""
    return supervisor().active()


def adopt_on_start() -> None:
    """Take over what a restarted service finds: a client that outlived it is
    frozen at once. Never stops the service from starting."""
    try:
        supervisor().adopt()
    except Exception:  # noqa: BLE001
        return


def run_active() -> bool:
    """Whether a hosted client is on, for ``stack_act`` (it refuses to stop or
    start the arm stack meanwhile). Takes over what a restart left first, so
    the answer is right before anyone opened the run card. A supervisor that
    cannot answer raises, and the asker treats that as active."""
    sup = supervisor()
    sup.adopt()
    if sup.active() is not None:
        return True
    from . import aeri_run_api  # the hosted AERI terminal D shares the arm

    return aeri_run_api.active() is not None


def register() -> None:
    """Tell the arm stack how to ask whether a client is on (once, at import)."""
    stack_act.register_run_probe(run_active)


register()


class Closed(BaseModel):
    """Strict (``"true"`` is not true) and closed."""

    model_config = ConfigDict(extra="forbid", strict=True)


class ChallengeBody(Closed):
    purpose: Literal["start", "enter", "label", "exit_home", "end_at_gate"]
    form: dict | None = None


class Attest(Closed):
    estop: bool
    scene_reset: bool
    area_clear: bool


class StartBody(Closed):
    request_id: str
    form: dict
    challenge: str
    confirm: str
    attest: Attest


class KeyBody(Closed):
    request_id: str
    action: Literal[
        "enter", "end_at_gate", "success", "failure", "discard", "exit_home"
    ]
    challenge: str
    confirm: str = ""


class HoldBody(Closed):
    request_id: str


class EndBody(Closed):
    request_id: str
    confirm: str
    run_id: str | None = None


def _answer(call, body: dict):
    try:
        return call(body)
    except run.Refuse as exc:
        raise run.http(exc) from exc


@router.get("/run")
def run_view():
    """The run's state, what can be done and why not (polled once a second)."""
    return supervisor().view()


@router.post("/run/challenge", dependencies=[Depends(person_only)])
def run_challenge(body: ChallengeBody):
    """A one-time token for the next action of this purpose (person only)."""
    return _answer(supervisor().challenge, body.model_dump())


@router.post("/run/start", status_code=202, dependencies=[Depends(person_only)])
def run_start(body: StartBody):
    """Start the client for the form (person only, product LEVI only)."""
    return _answer(supervisor().start, body.model_dump())


@router.post("/run/key", status_code=202, dependencies=[Depends(person_only)])
def run_key(body: KeyBody):
    """Press the key of one action; only the state that allows it accepts it."""
    return _answer(supervisor().key, body.model_dump())


@router.post("/run/hold", dependencies=[Depends(person_only)])
def run_hold(body: HoldBody):
    """Freeze the client. Always allowed, idempotent, nothing resumes it."""
    return _answer(supervisor().hold, body.model_dump())


@router.post("/run/end", status_code=202, dependencies=[Depends(person_only)])
def run_end(body: EndBody):
    """End a held, lost or still starting client (SIGKILL; no further motion)."""
    return _answer(supervisor().end, body.model_dump())


@router.get("/run/log")
def run_log(lines: int = 80):
    """The last printable lines of the client's log (1-200)."""
    return supervisor().log(lines)


@router.get("/run/frame")
def run_frame(camera: Literal["side", "wrist"]):
    """The newest complete frame of one camera of the episode being recorded
    (``image/jpeg``). 404 with a reason code (``no_run``, ``no_episode``,
    ``no_frame``) when there is no picture; a camera other than ``side`` or
    ``wrist`` is a 422."""
    try:
        found = supervisor().frame(camera)
    except live_frame.NoFrame as exc:
        raise fail(404, exc.reason, exc.message) from exc
    return Response(
        content=found.jpeg,
        media_type="image/jpeg",
        headers={
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "X-Levi-Frame-Age-Ms": str(round(found.age_s * 1000)),
            "X-Levi-Frame-Episode": found.episode,
        },
    )


# Software-stage translation sessions share this process's Supervisor. Every
# transport is selected in Python; the production factory refuses stop_unproven.
Positive = Annotated[FiniteFloat, Field(gt=0)]
Point = Annotated[list[FiniteFloat], Field(min_length=3, max_length=3)]
Sequence = Annotated[int, Field(ge=0)]


class ManualLimits(Closed):
    box_min_m: Point
    box_max_m: Point
    max_delta_m: Positive
    max_step_m: Positive
    max_velocity_m_s: Positive
    period_s: Positive
    max_reading_age_s: Positive
    max_anchor_age_s: Positive
    deadman_timeout_s: Positive
    target_timeout_s: Positive
    max_orientation_drift_rad: Positive
    quaternion_norm_tolerance: Positive
    max_settle_age_s: Positive


class ManualStopLimits(Closed):
    settle_window_s: Positive
    settle_position_m: Positive
    settle_angle_rad: Positive
    gripper_settle_rad: Positive


class ManualChallenge(Closed):
    limits: ManualLimits
    stop_limits: ManualStopLimits | None = None


class ManualStart(ManualChallenge):
    request_id: str
    challenge: str
    confirm: str
    attest: Attest


class ManualIdentity(Closed):
    request_id: str
    session_id: str
    generation: Annotated[int, Field(gt=0)]


class ManualTarget(ManualIdentity):
    anchor_id: str
    sequence: Sequence
    delta_position_m: Point


class ManualGripper(ManualIdentity):
    sequence: Sequence
    opening_ratio: Annotated[FiniteFloat, Field(ge=0, le=1)]


class ManualDeadman(ManualIdentity):
    sequence: Sequence
    pressed: bool


@router.get("/arm/manual")
def manual_view():
    """Capability/stop evidence only; never opens a robot connection."""
    return supervisor().manual.view()


@router.post("/arm/manual/challenge", dependencies=[Depends(person_only)])
def manual_challenge(body: ManualChallenge):
    return _answer(supervisor().manual.challenge, body.model_dump())


@router.post("/arm/manual/start", status_code=202, dependencies=[Depends(person_only)])
def manual_start(body: ManualStart):
    return _answer(supervisor().manual.start, body.model_dump())


@router.post("/arm/manual/target", dependencies=[Depends(person_only)])
def manual_target(body: ManualTarget):
    return _answer(supervisor().manual.target, body.model_dump())


@router.post("/arm/manual/gripper", dependencies=[Depends(person_only)])
def manual_gripper(body: ManualGripper):
    return _answer(supervisor().manual.gripper, body.model_dump())


@router.post("/arm/manual/deadman", dependencies=[Depends(person_only)])
def manual_deadman(body: ManualDeadman):
    return _answer(supervisor().manual.deadman, body.model_dump())


@router.post("/arm/manual/stop", dependencies=[Depends(person_only)])
def manual_stop(body: ManualIdentity):
    return _answer(supervisor().manual.stop, body.model_dump())


@router.post("/arm/manual/end", dependencies=[Depends(person_only)])
def manual_end(body: ManualIdentity):
    return _answer(supervisor().manual.end, body.model_dump())
