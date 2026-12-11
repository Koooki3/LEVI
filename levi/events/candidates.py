"""Event candidates of one episode from every signal source, merged.

``read`` turns what the readers found -- gripper crossings, height turns and
the edges of still spans (``facts``), penalised change points
(``change_points``) -- into ``EventCandidate``s, merges duplicate detections of
one fact and orders them for evidence gathering.

The order is a fixed rule, not a fitted model:

- each source has a priority (``PRIORITY``): a gripper crossing first (a
  grasp or release is the event subtask boundaries in manipulation most
  often sit on), then a change point (scaled by its own salience, the cost
  it saves against the penalty), a height turn, the edge of a still span;
- a candidate is merged only into a stronger one that is **the same fact**
  (``same_fact``): the same actor, the same event type (or one ``EQUIVALENT``
  declares the same; none is declared yet) and so the same source, within
  ``merge_seconds`` -- a duplicate detection, such as the measured and the
  commanded gripper of one arm crossing a moment apart. The stronger keeps
  its time, takes their sources and its window grows to cover theirs; the
  merged ones stay in the list with status ``merged``, so nothing found is
  lost from the record. Two arms closing together, one arm's close and
  open, a change point next to a gripper crossing: separate facts, never
  merged (before ``MERGE_VERSION`` v2 any candidate within ``merge_seconds``
  was folded into the stronger one, whatever its actor or type);
- ties: more detections merged into it first, then earlier, then by id.

Overlapping *evidence windows* of different facts are a separate matter:
``sampling.candidate_windows`` reads their frames once and keeps every
member's id.

``salience`` is this priority, on [0, 1]: an evidence ordering, **not a
probability**, and the constants were set by hand (not tuned on any gold
set). A candidate is a place to look, never a subtask boundary by itself.

Pure: a table, ``meta/info.json`` (and optionally a signal profile and
``meta/stats.json``) in, records out. No model, no files.
"""

import numpy as np

from .contracts import EventCandidate, window_at

SOURCES = ("gripper", "height", "still", "change_point")
# Evidence priority of each source (see the module docstring); a change
# point's own salience scales its share.
PRIORITY = {"gripper": 0.9, "change_point": 0.7, "height": 0.5, "still": 0.3}
MERGE_SECONDS = 0.5
# How candidates are merged, as an on plan freezes it (``algorithm``). v2
# (2026-10-15): only duplicate detections of one fact merge (``same_fact``);
# v1 merged any candidate within ``merge_seconds`` of a stronger one.
MERGE_VERSION = "levi.events.candidate_merge.v2"
# Event types that name the same fact, ``{type: canonical type}``. Empty: no
# two types are declared the same yet; a new entry is a new algorithm.
EQUIVALENT = {}


def _source_of(event_type):
    if event_type.startswith("gripper_"):
        return "gripper"
    if event_type.startswith("height_"):
        return "height"
    if event_type.startswith("still_"):
        return "still"
    return "change_point"


def _nearest(times, t):
    return int(np.abs(times - t).argmin())


def _from_facts(observations, times, episode_index, wanted):
    out, counts = [], {}

    def add(event_type, actor, row, sources, window=None):
        k = counts.get((event_type, actor), 0)
        counts[(event_type, actor)] = k + 1
        center = float(times[row])
        out.append(
            EventCandidate(
                id=f"{event_type}_{actor}_{k:03d}",
                episode_index=episode_index,
                event_type=event_type,
                actor_id=actor,
                center_time_s=center,
                time_window_s=window or window_at(times, row),
                source_frame_index=row,
                sources=sources,
                salience=PRIORITY[_source_of(event_type)],
            )
        )

    for fact in observations:
        source = _source_of(fact.kind)
        if source in {"gripper", "height"} and source in wanted:
            add(fact.kind, fact.actor_id, fact.source_frame_index, fact.sources)
        elif fact.kind == "still" and "still" in wanted:
            # A still span starts where a motion ended and ends where the
            # next began: both edges are places where something changed.
            start, end = fact.time_window_s
            add("still_start", fact.actor_id, _nearest(times, start), fact.sources)
            if end > start:
                add("still_end", fact.actor_id, _nearest(times, end), fact.sources)
    return out


def _fact(c):
    event_type = EQUIVALENT.get(c.event_type, c.event_type)
    return (c.actor_id, _source_of(event_type), event_type)


def same_fact(a, b):
    """Whether candidates ``a`` and ``b`` state the same fact (if they are
    close enough in time): the same actor, source and event type
    (``EQUIVALENT`` applied)."""
    return _fact(a) == _fact(b)


def merge(found, merge_seconds=MERGE_SECONDS):
    """``found`` in priority order; each candidate that is the same fact
    (``same_fact``) as a stronger kept one within ``merge_seconds`` is
    marked ``merged`` and folded into it (see the module docstring).
    Returns new records; the input is not changed."""

    def order(c):
        return (-c.salience, c.center_time_s, c.id)

    kept, absorbed = [], []
    groups = {}
    for c in sorted(found, key=order):
        home = next(
            (
                k
                for k in kept
                if same_fact(k, c)
                and abs(k.center_time_s - c.center_time_s) <= merge_seconds + 1e-9
            ),
            None,
        )
        if home is None:
            kept.append(c)
            groups[c.id] = [c]
        else:
            groups[home.id].append(c)
            absorbed.append(c.model_copy(update={"status": "merged"}))
    out = []
    for k in kept:
        members = groups[k.id]
        sources, seen = [], set()
        for m in members:
            for s in m.sources:
                key = s.model_dump_json()
                if key not in seen and len(sources) < 16:
                    seen.add(key)
                    sources.append(s)
        out.append(
            k.model_copy(
                update={
                    "sources": sources,
                    "time_window_s": (
                        min(m.time_window_s[0] for m in members),
                        max(m.time_window_s[1] for m in members),
                    ),
                }
            )
        )
    # Members share their source now, so a tie goes to the fact detected
    # more often.
    detections = {k.id: len(groups[k.id]) for k in kept}
    out.sort(key=lambda c: (-c.salience, -detections[c.id], c.center_time_s, c.id))
    return out + absorbed


def read(
    table,
    info,
    profile=None,
    stats=None,
    episode_index=0,
    sources=SOURCES,
    merge_seconds=MERGE_SECONDS,
    change_point_penalty=None,
):
    """``[EventCandidate]`` of one episode: the kept candidates first, in
    evidence priority, then the merged ones. ``sources`` picks the readers
    (``SOURCES``); ``change_point_penalty`` overrides the change-point
    detector's default penalty."""
    from . import change_points, facts

    unknown = set(sources) - set(SOURCES)
    if unknown:
        raise ValueError(f"Unknown event candidate sources: {sorted(unknown)}")
    times = table["timestamp"].to_numpy(dtype=float)
    found = []
    if set(sources) & {"gripper", "height", "still"}:
        found += _from_facts(
            facts.read(table, info, profile, stats, episode_index),
            times,
            episode_index,
            set(sources),
        )
    if "change_point" in sources:
        params = (
            {} if change_point_penalty is None else {"penalty": change_point_penalty}
        )
        for c in change_points.candidates(
            table, info, profile, stats, episode_index, **params
        ):
            found.append(
                c.model_copy(update={"salience": PRIORITY["change_point"] * c.salience})
            )
    return merge(found, merge_seconds)


def algorithm():
    """What decides an episode's candidates and the windows taken, as an on
    plan freezes it: the planner's version and the readers' constants, with
    the SHA-256 of their canonical JSON. ``planning.require`` compares it
    with the running code: a change voids the approval. Settings a plan
    names itself (``sources``, ``merge_seconds``, the change-point penalty,
    ``max_windows``) are in the plan already; the defaults here are the
    readers' own."""
    import hashlib
    import json

    from ..agent import signals
    from . import change_points, gripper, motion, sampling

    constants = {
        "candidates.PRIORITY": dict(PRIORITY),
        "candidates.SOURCES": list(SOURCES),
        "candidates.MERGE_SECONDS": MERGE_SECONDS,
        "candidates.MERGE_VERSION": MERGE_VERSION,
        "candidates.EQUIVALENT": dict(EQUIVALENT),
        "change_points.PENALTY": change_points.PENALTY,
        "change_points.MIN_SECONDS": change_points.MIN_SECONDS,
        "change_points.MAX_PER_MINUTE": change_points.MAX_PER_MINUTE,
        "change_points.MAX_ROWS": change_points.MAX_ROWS,
        "change_points.RAISE": change_points.RAISE,
        "change_points.MAX_RAISES": change_points.MAX_RAISES,
        "change_points.VERSION": change_points.VERSION,
        "gripper.LOW": gripper.LOW,
        "gripper.HIGH": gripper.HIGH,
        "gripper.START_SAMPLES": gripper.START_SAMPLES,
        "motion.STILL": motion.STILL,
        "motion.STILL_SECONDS": motion.STILL_SECONDS,
        "motion.EVEN": motion.EVEN,
        "signals.TURN": signals.TURN,
    }
    version = sampling.PLANNER_VERSION
    canonical = json.dumps(
        {"version": version, "constants": constants},
        sort_keys=True,
        separators=(",", ":"),
    )
    return {
        "version": version,
        "constants": constants,
        "sha256": hashlib.sha256(canonical.encode()).hexdigest(),
    }


def proposed(candidates):
    """The kept candidates (status ``proposed``), in the order given."""
    return [c for c in candidates if c.status == "proposed"]
