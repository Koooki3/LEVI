"""Where a model call's time goes on LEVI's side (L2-PERF-TRACE).

One accumulator per call (a context variable, so concurrent calls in other
threads or tasks do not mix): ``encode_image`` adds the time it spent reading
and re-encoding evidence images and how many bytes it handed over, the
transport adds the request's wall time and the bytes it received. The provider
opens the accumulator around one call and puts the totals into that call's
usage record under ``timing``; ``levi.performance.trace`` reads them. Nothing
is stored here and no process outside this one is looked at.
"""

import contextlib
import contextvars

_METER = contextvars.ContextVar("levi_inference_meter", default=None)
FIELDS = (
    "encode_seconds",
    "images_encoded",
    "image_bytes",
    "request_seconds",
    "requests_sent",
    "bytes_in",
)


@contextlib.contextmanager
def meter():
    """Collect the timing of everything this call does until the block ends."""
    box = dict.fromkeys(FIELDS, 0)
    token = _METER.set(box)
    try:
        yield box
    finally:
        _METER.reset(token)


def add(**values):
    """Add to the current call's totals; outside a call this does nothing."""
    box = _METER.get()
    if box is None:
        return
    for key, value in values.items():
        box[key] = box.get(key, 0) + value


def summary(box) -> dict:
    """The ``timing`` block of a usage record: seconds rounded to 0.1 ms."""
    return {
        key: round(value, 4) if isinstance(value, float) else value
        for key, value in box.items()
    }


def start():
    """Begin a call without a ``with`` block: returns ``(box, token)`` for ``finish``. A call that raises before
    ``finish`` leaves its box set until the next ``start`` replaces it; nothing reads an unfinished box."""
    box = dict.fromkeys(FIELDS, 0)
    return box, _METER.set(box)


def finish(box, token) -> dict:
    """End the call begun by ``start`` and return its ``timing`` block."""
    with contextlib.suppress(
        ValueError
    ):  # a token from another context: just stop collecting here
        _METER.reset(token)
    return summary(box)
