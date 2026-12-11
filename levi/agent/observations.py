"""Deterministic observation policy and bounded, exact evidence retrieval."""

import json
import math
from itertools import pairwise
from pathlib import Path

import numpy as np

from . import media
from .formats import DATASETS
from .planning import Workflow
from .store import digest, file_hash


class Overflow(ValueError):
    """Observation coverage beyond a limit: the plan's frame cap or what the
    model's context holds."""


class ContextOverflow(Overflow):
    """More images than the model's context window holds."""


class Candidate:
    """Boundary-only stand-in for a proposal, used by the refinement policy."""

    def __init__(self, seconds: float):
        self.start = float(seconds)
        self.end = None
        self.boundary_candidates: list[float] = []


def skills(context):
    flow = Workflow.model_validate(context.workflow)
    names = [
        "levi-overview",
        "annotation-validation",
        {
            "review": "dataset-review",
            "temporal": "temporal-annotation",
            "objects": "object-annotation",
        }[flow.kind],
    ]
    return {
        name: (Path(__file__).parent / "skills" / name / "SKILL.md").read_text()
        for name in names
    }


def episode_times(context, root, episode):
    """The episode's frame table and its timestamps, which must increase."""
    table = media.episode_table(media.snapshot_state(context, root), episode)
    times = table.timestamp.to_numpy(dtype=float)
    if len(times) > 1 and (np.diff(times) <= 0).any():
        raise ValueError(
            "Non-monotonic or duplicate timestamps require a corrected source ledger"
        )
    return table, times


def coarse_positions(times, step):
    """Frame positions of a coarse pass: the frame nearest each grid target
    (``step`` apart from the first frame) plus the last one."""
    targets = list(np.arange(times[0], times[-1], step)) + [times[-1]]
    return sorted({int(np.abs(times - t).argmin()) for t in targets})


def frame_scope(
    context, root, episode, proposals=None, spacing=None, limit=None, cap=None
):
    """Frame indices of one observation: the coarse grid (``spacing`` stands in
    for the plan's coarse step, see ``fit_coarse_step``) or, given
    ``proposals``, the windows around their boundaries sampled ``spacing``
    apart."""
    flow = Workflow.model_validate(context.workflow)
    table, times = episode_times(context, root, episode)
    if proposals is None:
        positions = coarse_positions(times, spacing or flow.coarse_step_seconds)
    else:
        targets = []
        for p in proposals:
            for boundary in [p.start, p.end, *p.boundary_candidates]:
                if boundary is not None:
                    targets += list(
                        np.arange(
                            max(times[0], boundary - flow.boundary_window_seconds),
                            min(times[-1], boundary + flow.boundary_window_seconds)
                            + 1e-8,
                            spacing or flow.boundary_tolerance_seconds / 2,
                        )
                    )
        if not targets:
            targets = [times[0], times[-1]]
        positions = sorted({int(np.abs(times - t).argmin()) for t in targets})
    # Never silently thin a policy that does not fit the approved resource cap.
    cap = flow.max_evidence_frames if cap is None else cap
    if len(positions) * max(1, len(context.cameras)) > cap:
        raise Overflow(
            "Observation coverage exceeds approved frame cap; revise the plan, do not silently undersample"
        )
    images = len(positions) * max(1, len(context.cameras))
    if limit is not None and images > limit:
        raise ContextOverflow(
            f"{images} images exceed the {limit} the model's context holds"
        )
    return [int(table.iloc[i].frame_index) for i in positions]


def fit_coarse_step(context, root, episode, max_images):
    """The coarse step that keeps an episode's frames within the provider's
    ``max_images``, or None when the plan's own step already does.

    A long episode at the plan's step can carry more images than one request
    may (167 against 128 at 0.5 s); the provider refuses that before the GPU
    is touched, which used to block the whole run. The step is widened
    instead -- the smallest step, in 0.01 s, whose grid (all cameras
    together) fits, so the frames stay evenly spread -- and the caller records
    it (``coarse_step_adjusted``). An episode that fits is untouched. When not
    even the first and last frame of every camera fit, there is nothing to
    thin: ContextOverflow says so. Returns the step with the numbers for the
    record.
    """
    if not max_images:
        return None
    nominal = Workflow.model_validate(context.workflow).coarse_step_seconds
    _, times = episode_times(context, root, episode)
    cameras = max(1, len(context.cameras))
    images = len(coarse_positions(times, nominal)) * cameras
    if images <= max_images:
        return None
    per_camera = max_images // cameras
    if per_camera < 2:
        raise ContextOverflow(
            f"{images} images at the plan's {nominal:g} s coarse step exceed the "
            f"{max_images} this model accepts per request (max_images), and even "
            f"the first and last frame of each of {cameras} cameras do not fit; "
            "raise max_images with the server's limit or select fewer cameras"
        )
    step = max(
        nominal, math.ceil((times[-1] - times[0]) / (per_camera - 1) * 100) / 100
    )
    for _ in range(200):
        fitted = len(coarse_positions(times, step)) * cameras
        if fitted <= max_images:
            return {
                "step_seconds": step,
                "from_step_seconds": nominal,
                "images": fitted,
                "from_images": images,
                "max_images": max_images,
            }
        step = math.ceil(step * 1.02 * 100) / 100
    raise ContextOverflow(
        f"No coarse step brings {images} images under the {max_images} this "
        "model accepts per request (max_images); raise max_images with the "
        "server's limit"
    )


def image_limit(config, usage, evidence, draft, prompt_chars=None, costs=None):
    """How many images the next request can carry.

    With ``costs`` -- (tokens per character, tokens per image) fitted from
    this model's metered requests -- the next prompt is priced directly.
    Otherwise the last call is split: its reported tokens minus its text
    (counted at 4 characters a token, so images come out dear) over its image
    count; the next prompt's text is counted at 3 (so it comes out long).
    Without reported usage there is nothing to learn from: no limit.
    ``prompt_chars`` estimates the text of a call made before providers
    reported it. A profile's ``max_images`` caps the result either way.
    """
    tokens = usage.get("reported_tokens")
    images = sum(1 for row in evidence if row.get("artifact"))
    chars = usage.get("prompt_chars") or prompt_chars or 0
    text = chars + len(json.dumps(draft, ensure_ascii=False))
    from levi.inference.provider import output_allowance

    expected = len(draft.get("proposals", [])) if isinstance(draft, dict) else None
    room = config.context_tokens * 0.85 - output_allowance(config, expected)
    # A server's own per-request image limit caps whatever the context holds.
    cap = getattr(config, "max_images", None)
    if costs:
        from levi.inference.provider import model_view

        per_char, per_image = costs
        # Each image also brings its row in the evidence text.
        row = len(json.dumps(model_view(evidence[:1]), ensure_ascii=False))
        fits = max(0, int((room - text * per_char) // (per_image + row * per_char)))
        return min(fits, cap) if cap else fits
    if not tokens or not images:
        return cap
    per_image = max(1.0, (tokens - chars / 4) / images)
    fits = max(0, int((room - text / 3) // per_image))
    return min(fits, cap) if cap else fits


def refine_spacings(context):
    """Boundary sampling from finest to coarsest that still meets tolerance."""
    tolerance = Workflow.model_validate(context.workflow).boundary_tolerance_seconds
    return [tolerance / 2, tolerance, tolerance * 2]


def fit_refinement(wb, run, episode, proposals, limit, cap=None, *, events=None):
    """(boundaries, windows, spacing) for a refinement the model can read.

    At each spacing, finest first, change windows are trimmed (least changed
    first) to fit the plan's frame cap and the model's context; the model's
    own boundaries are never dropped, and a coarser spacing is logged. When even the
    coarsest spacing does not fit, the run stops with the numbers.
    ``events``: see ``harness_windows`` (its ``"plan"`` is the one of the
    spacing returned).
    """
    from .schema import TaskContext

    context = TaskContext.model_validate(run["context"])
    root = wb.store.run_dir(run["id"]) / "input"
    for spacing in refine_spacings(context):
        try:
            # With event intelligence the windows' own planning may already
            # say the draft does not fit (see ``event_windows``).
            boundaries, windows = harness_windows(
                wb, run, episode, proposals, spacing, limit, cap, events=events
            )
            frame_scope(context, root, episode, boundaries, spacing, limit, cap)
        except Overflow:
            continue
        return boundaries, windows, spacing
    cap = Workflow.model_validate(context.workflow).max_evidence_frames
    raise ContextOverflow(
        f"Boundary refinement does not fit the frame cap ({cap}) or the model "
        f"context ({limit} images) even at {spacing:g} s spacing; revise the "
        "plan's cap, narrow the episode scope or use a provider with a larger "
        "context"
    )


class Batch:
    """One refinement request: the proposals starting in [start, end), the
    boundaries whose frames it carries and the spacing they are sampled at.
    ``start`` is None when a single request refines the whole draft.
    ``proposals``: the draft's own proposals among ``boundaries`` (the rest
    stand for windows), which the request asks the model to return; all of
    them when not given."""

    def __init__(
        self, boundaries, windows, spacing, start=None, end=None, *, proposals=None
    ):
        self.boundaries = boundaries
        self.windows = windows
        self.spacing = spacing
        self.start = start
        self.end = end
        self.proposals = list(boundaries) if proposals is None else proposals
        # With event intelligence: the summary of how this batch's frames
        # were shared (``levi.events.sampling``); None otherwise.
        self.plan = None
        # Batches of an episode plan (``episode_batches``): the episode's
        # three accounts, the same dict on every batch; None otherwise.
        self.episode = None


def plan_refinement(wb, run, episode, proposals, limit, observed, *, candidates=None):
    """The requests that refine a draft within the model's context and the
    plan's frame cap (less the ``observed`` coarse frames already spent).

    One request when the whole draft fits (see ``fit_refinement``). A long
    episode that does not is refined in consecutive batches: at the finest
    spacing whose frames fit the cap in total, proposals are grouped in time
    order while a group's frames fit the context. Each batch costs the prompt
    text again, so batches are as large as the context allows.

    With ``workflow.event_intelligence`` the single request also reads the
    windows of the most salient event ``candidates`` (computed from the
    snapshot when None), and the batch's ``plan`` says how its frames were
    shared. Batches of a long draft read the windows of an episode plan
    (``episode_batches``) when the plan froze a planner that makes one
    (``levi.events.sampling.plans_episode``); a plan approved with an older
    planner keeps its batches without windows.
    """
    from .schema import TaskContext

    cap = Workflow.model_validate(run["context"]["workflow"]).max_evidence_frames
    cap = max(0, cap - observed)
    events = {"candidates": candidates}
    try:
        batch = Batch(
            *fit_refinement(wb, run, episode, proposals, limit, cap, events=events)
        )
        batch.plan = events.get("plan")
        return [batch]
    except ContextOverflow:
        if limit is None:
            raise
    context = TaskContext.model_validate(run["context"])
    root = wb.store.run_dir(run["id"]) / "input"
    ordered = sorted(proposals, key=lambda p: p.start)
    for spacing in refine_spacings(context):
        try:
            frame_scope(context, root, episode, ordered, spacing, None, cap)
        except Overflow:
            continue
        batches, group = [], []
        for proposal in ordered:
            try:
                frame_scope(context, root, episode, [*group, proposal], spacing, limit)
                group.append(proposal)
            except ContextOverflow:
                if not group:
                    break
                # A split does not make an oversized proposal fit. Retry the
                # whole partition at a coarser spacing before returning batches.
                try:
                    frame_scope(context, root, episode, [proposal], spacing, limit)
                except ContextOverflow:
                    break
                batches.append(group)
                group = [proposal]
        else:
            batches.append(group)
            if episode_level(run):
                try:
                    return episode_batches(
                        wb, run, episode, batches, spacing, limit, cap, events
                    )
                except Overflow:
                    # What the evidence ledger may still take: as a draft
                    # that does not fit, try a coarser spacing.
                    continue
            starts = [group[0].start for group in batches]
            ends = [*starts[1:], float("inf")]
            return [
                Batch(group, [], spacing, start, end)
                for group, start, end in zip(batches, starts, ends, strict=True)
            ]
    raise ContextOverflow(
        f"Boundary refinement does not fit the frame cap ({cap} after the "
        f"coarse pass) or, even one attempt at a time, the model context "
        f"({limit} images); revise the plan's cap or use a provider with a "
        "larger context"
    )


def episode_level(run):
    """Whether this run plans a batched refinement on the whole episode: an
    on plan whose frozen planner version makes one (``event_algorithm``,
    approved with the plan; ``levi.events.sampling.plans_episode``)."""
    from levi.events import sampling

    return event_settings(run) is not None and sampling.plans_episode(
        (run.get("event_algorithm") or {}).get("version")
    )


def _instants(proposal):
    return [
        b
        for b in [proposal.start, proposal.end, *proposal.boundary_candidates]
        if b is not None
    ]


def episode_batches(wb, run, episode, groups, spacing, limit, cap, events=None):
    """The batches of a draft too long for one request, from one evidence
    plan of the whole episode (L2-EVT-EPISODE-PLAN).

    ``groups``: the draft's proposals in time order, grouped while each
    group's frames fit ``limit`` (how many requests the draft alone needs).
    The episode plan (``event_plan`` without an image limit) chooses the
    windows within the frame cap and the evidence ledger;
    ``sampling.episode_batches`` then places the seams for as many requests
    and gives each the windows in its time range, and a window across a
    seam to both sides. Raises ``Overflow`` when the draft's boundaries
    alone do not fit what the ledger may still take.
    """
    from levi.events import sampling

    events = {} if events is None else events
    proposals = [p for group in groups for p in group]
    plan, _, times, flow, cameras = event_plan(
        wb, run, episode, proposals, spacing, None, cap, events.get("candidates")
    )
    cuts = [0]
    for group in groups:
        cuts.append(cuts[-1] + len(group))
    delivery = sampling.episode_batches(
        times,
        plan,
        [(p.start, _instants(p)) for p in proposals],
        cuts,
        window=flow.boundary_window_seconds,
        spacing=spacing,
        cameras=cameras,
        limit=limit,
    )
    starts = [proposals[i].start for i in delivery.cuts[:-1]]
    ends = [*starts[1:], float("inf")]
    out = []
    for k, (start, end) in enumerate(zip(starts, ends, strict=True)):
        group = proposals[delivery.cuts[k] : delivery.cuts[k + 1]]
        read_at = delivery.read_at[k]
        batch = Batch(
            group + [Candidate(t) for t in read_at],
            read_at,
            spacing,
            start,
            end,
            proposals=group,
        )
        batch.plan = {"spacing_seconds": spacing, **delivery.plans[k].summary()}
        batch.episode = delivery.accounting
        out.append(batch)
    return out


def evidence_accounting(batches, image_max_side=None):
    """The three accounts of one episode's refinement -- unique evidence
    (distinct source frames x cameras), requests (images sent, summed over
    the batches, and at what size) and acquisition (decoding; unmeasured
    here, see L2-PERF-TRACE) -- or None when the batches carry no plan
    (event intelligence off, or a plan approved with an older planner)."""
    from levi.events import sampling

    if not batches:
        return None
    if batches[0].episode is not None:
        accounting = dict(batches[0].episode)
    elif len(batches) == 1 and batches[0].plan:
        accounting = sampling.single_accounting(batches[0].plan)
    else:
        return None
    # The longer side images are scaled to before they are sent (None: the
    # evidence files' native size).
    accounting["requests"] = {
        **accounting["requests"],
        "image_max_side": image_max_side,
    }
    return accounting


def seam(proposals):
    """Batches are refined apart, so an interval can run past where the next
    batch's first one now starts: within a layer the earlier one ends there."""
    last = {}
    out = []
    for p in proposals:
        before = last.get(p.layer)
        if (
            before is not None
            and out[before].end is not None
            and out[before].end > p.start > out[before].start
        ):
            out[before] = out[before].model_copy(update={"end": p.start})
        if p.end is not None:
            last[p.layer] = len(out)
        out.append(p)
    return out


def merge(draft, part, batch):
    """The draft with the proposals of one batch's window replaced by the
    refined ones."""

    def inside(p):
        return batch.start <= p.start < batch.end

    proposals = [p for p in draft.proposals if not inside(p)]
    proposals += [p for p in part.proposals if inside(p)]
    proposals = seam(sorted(proposals, key=lambda p: p.start))
    return draft.model_copy(
        update={
            "proposals": proposals,
            "warnings": list(dict.fromkeys(draft.warnings + part.warnings))[:50],
        }
    )


def observe(context, root, episode, folder, proposals=None, spacing=None):
    """Evidence for one episode, following the plan's declared policy.

    Temporal and object work both state a coarse step in their workflow, so
    both get frames at that cadence (and, for temporal refinement, around the
    proposed boundaries). Only a plain review run falls back to the plan's
    sample count.
    """
    from .formats import DATASETS

    adapter = DATASETS[context.dataset_adapter]
    if context.workflow["kind"] not in {"temporal", "objects"}:
        return adapter.sample(context, root, episode, folder)
    temporal = getattr(adapter, "sample_temporal", None)
    if temporal is None:
        raise ValueError(
            "Dataset adapter has no declared temporal-window observation support"
        )
    return temporal(context, root, episode, folder, proposals, spacing)


class CapExceeded(ValueError):
    """More evidence than the plan's frame cap allows for one episode."""


def persist(wb, id, episode, summary, evidence):
    try:
        record = wb.store.get("evidence", f"{id}:{episode}")
        old = record["items"]
        # A later pass's summary must not forget a widened coarse step.
        widened = record["summary"].get("coarse_step_seconds")
        if widened and "coarse_step_seconds" not in summary:
            summary = {**summary, "coarse_step_seconds": widened}
    except KeyError:
        old = []
    combined = {r["id"]: r for r in old}
    combined.update({r["id"]: r for r in evidence})
    flow = wb.store.get("runs", id)["context"]["workflow"]
    if flow["kind"] == "temporal" and len(combined) > flow["max_evidence_frames"]:
        raise CapExceeded(
            "Combined observation/refinement coverage exceeds the approved frame cap"
        )
    # Readers page through this ledger: keep it in playback order, whatever
    # order coarse passes and refinements arrived in.
    ordered = sorted(
        combined.values(),
        key=lambda row: (row.get("camera_key") or "", row["timestamp"], row["id"]),
    )
    wb.store.put("evidence", f"{id}:{episode}", {"summary": summary, "items": ordered})
    # Full exact evidence ledger stays outside the model context.
    path = wb.store.run_dir(id) / f"episode_{episode:06d}-observations.json"
    path.write_text(
        json.dumps({"summary": summary, "items": ordered}, ensure_ascii=False)
    )
    return ordered


def text_page(wb, run, episode, offset, limit):
    """A page of the evidence ledger as text only: what each frame is, never
    the frame. The MCP bridge attaches no image to it."""
    if episode not in run["context"]["episodes"]:
        raise ValueError("Episode outside approved scope")
    record = wb.store.get("evidence", f"{run['id']}:{episode}")
    rows = record["items"][offset : offset + limit]
    return {
        "items": [
            {
                "id": row["id"],
                "timestamp": round(row["timestamp"], 3),
                "frame_index": row.get("frame_index"),
                "camera_key": row.get("camera_key"),
            }
            for row in rows
        ],
        "total": len(record["items"]),
        "next_offset": offset + len(rows),
        "ledger_digest": digest(record),
        "summary": record["summary"],
        "images": False,
    }


def recall(wb, run, episode, offset, limit, layout="single", tile_width=320):
    if episode not in run["context"]["episodes"]:
        raise ValueError("Episode outside approved scope")
    record = wb.store.get("evidence", f"{run['id']}:{episode}")
    # Copied: this page is annotated for the reader, and the stored ledger --
    # what was read and its hashes -- must stay exactly as it was written.
    rows = [dict(row) for row in record["items"][offset : offset + limit]]
    folder = wb.store.run_dir(run["id"]) / "evidence"
    # The ledger outlives the images it describes: workspace.clean deletes the
    # frames of a finished run and keeps what was read and its hashes. So a
    # missing file is reported, not treated as tampering, and only a file whose
    # content changed fails closed.
    gone = []
    for row in rows:
        if not row["artifact"]:
            continue
        path = folder / row["artifact"]
        if not path.exists():
            gone.append(row["artifact"])
            row["image_available"] = False
            continue
        if file_hash(path) != row["sha256"]:
            raise ValueError("Evidence was modified")
    value = {
        "items": rows,
        "total": len(record["items"]),
        "next_offset": offset + len(rows),
        "ledger_digest": digest(record),
        "summary": record["summary"],
    }
    if gone:
        value["images_removed"] = len(gone)
        value["note"] = (
            "This run's evidence images were cleaned up; the ledger, its "
            "hashes and any committed annotations are intact. Run runs.prepare "
            "on this episode to regenerate the frames before reading them."
            if run.get("evidence_cleaned")
            else "Evidence images are missing from the workspace and were not "
            "removed by a recorded cleanup; regenerate with runs.prepare and "
            "check the workspace before trusting new reads."
        )
    if layout == "mosaic":
        # One sheet instead of N images: same frames, same ids, far fewer tokens.
        pictures = [
            row
            for row in rows
            if row.get("artifact") and (folder / row["artifact"]).exists()
        ]
        if not pictures:
            raise ValueError(
                "This page has no image evidence to lay out"
                + (" (its frames were cleaned up)" if gone else "")
            )
        # One readable name per page of a given episode, so a reviewer can
        # find the sheet that backs a suggestion without a lookup table.
        name = (
            f"episode_{episode:06d}--sheet-{offset:04d}-{len(pictures):03d}"
            f"-w{tile_width}.jpg"
        )
        # Six to a row, like a reader's own contact sheet of the video.
        value["mosaic"] = media.mosaic(
            pictures, folder, folder / name, tile_width=tile_width, columns=6
        )
        # Sheets are served through the same explicit artifact allowlist as
        # single frames; nothing is readable by name pattern alone.
        wb.store.mutate(
            "runs",
            run["id"],
            lambda record: record.update(
                sheets=sorted({*record.get("sheets", []), name})
            ),
        )
        # The sheet shows each tile's frame and time; the hashes and decoder
        # bookkeeping stay in the ledger (ledger_digest pins it) instead of
        # being paid for as text on every page.
        value["items"] = [
            {
                key: round(row[key], 3) if key == "timestamp" else row[key]
                for key in (
                    "id",
                    "timestamp",
                    "frame_index",
                    "camera_key",
                    "image_available",
                )
                if key in row
            }
            for row in rows
        ]
        # The sheet lays the items out in list order, ``columns`` to a row:
        # a per-tile index would say what the items list already says.
        value["mosaic"].pop("tiles", None)
        value["mosaic"]["reading"] = (
            "Tiles follow the items list, left to right, "
            f"{value['mosaic']['columns']} per row; each is labelled with its "
            "frame and time"
        )
        if len(pictures) != len(rows):
            # Rows without an image have no tile: name the tiles in order.
            value["mosaic"]["tile_ids"] = [row["id"] for row in pictures]
            value["mosaic"]["reading"] = (
                "Tiles are the frames named in tile_ids, in that order, "
                f"{value['mosaic']['columns']} per row"
            )
    return value


def span_frames(context, root, episode, ranges, step):
    """Frame indices of each ``[from, to]`` span at ``step`` seconds (nearest
    recorded frame to each instant), one list per span."""
    table = media.episode_table(media.snapshot_state(context, root), episode)
    times = table.timestamp.to_numpy(dtype=float)
    out = []
    for start, end in ranges:
        lo, hi = max(float(start), times[0]), min(float(end), times[-1])
        if hi < lo:
            raise ValueError(
                f"Span [{start:g}, {end:g}] s is outside the episode "
                f"(0 to {times[-1]:.1f} s)"
            )
        # Both ends are watched: a span is asked for to see where it ends.
        targets = [*np.arange(lo, hi + 1e-8, step), hi]
        positions = sorted({int(np.abs(times - t).argmin()) for t in targets})
        out.append([int(table.iloc[i].frame_index) for i in positions])
    return out


def refine(
    wb,
    run,
    episode,
    around,
    cameras=None,
    layout="mosaic",
    tile_width=320,
    window=None,
    ranges=None,
    step=None,
):
    """Bounded extra frames around candidate boundaries, using the approved
    window/tolerance of the plan. External agents get the same two-pass policy
    the in-process runtime uses: one coarse pass, then a narrow refinement,
    instead of sampling everything densely.

    The added frames come back as one sheet (``layout="mosaic"``): reading
    them used to mean paging through the whole episode again. When the plan's
    frame cap cannot take every requested instant, the ones that fit are
    refined and the rest are named in ``skipped_around_seconds`` -- one call
    that does most of the work beats one that is refused outright."""
    from .schema import TaskContext

    if episode not in run["context"]["episodes"]:
        raise ValueError("Episode outside approved scope")
    if episode not in (run.get("prepared") or []) + run.get("completed", []):
        raise ValueError("Prepare this episode before refining its evidence")
    context = TaskContext.model_validate(run["context"])
    if cameras:
        unknown = set(cameras) - set(context.cameras)
        if unknown:
            raise ValueError(f"Cameras outside approved scope: {sorted(unknown)}")
        context = context.model_copy(update={"cameras": list(cameras)})
    if window is not None:
        planned = context.workflow["boundary_window_seconds"]
        if window > planned:
            raise ValueError(
                f"window_seconds is at most the plan's boundary window ({planned:g} s)"
            )
        context = context.model_copy(
            update={"workflow": {**context.workflow, "boundary_window_seconds": window}}
        )
    root = wb.store.run_dir(run["id"]) / "input"
    folder = wb.store.run_dir(run["id"]) / "evidence"
    kept = list(around)
    ranges = [tuple(r) for r in ranges or []]
    step = step or context.workflow["boundary_tolerance_seconds"]
    try:
        held = {
            row["artifact"]
            for row in wb.store.get("evidence", f"{run['id']}:{episode}")["items"]
            if row.get("artifact")
        }
    except KeyError:
        held = set()
    evidence, items = [], None
    while kept:
        boundaries = [Candidate(value) for value in kept]
        evidence = []
        try:
            # At the plan's boundary tolerance, not half of it: a reader
            # places a boundary to the tolerance, and twice the frames per
            # instant only spent the frame cap and the reader's image budget.
            summary, evidence = DATASETS[context.dataset_adapter].sample_temporal(
                context,
                root,
                episode,
                folder,
                boundaries,
                context.workflow["boundary_tolerance_seconds"],
            )
            items = persist(wb, run["id"], episode, summary, evidence)
            break
        except (CapExceeded, Overflow):
            # Frames sampled for an attempt the cap refused are in no ledger;
            # left on disk they would count against the storage budget.
            for row in evidence:
                if row.get("artifact") and row["artifact"] not in held:
                    (folder / row["artifact"]).unlink(missing_ok=True)
            if len(kept) == 1:
                cap = context.workflow["max_evidence_frames"]
                have = len(wb.store.get("evidence", f"{run['id']}:{episode}")["items"])
                raise ValueError(
                    f"Refining around {kept[0]:g} s would pass the plan's frame "
                    f"cap ({have} of {cap} frames are used); refine fewer or "
                    "closer instants"
                ) from None
            kept = kept[:-1]
    # Spans at a chosen step: what a reader asks for when it wants to watch a
    # stretch densely rather than confirm one instant.
    spanned = list(ranges)
    span_rows = []
    while spanned:
        frames = sorted(
            {
                f
                for part in span_frames(context, root, episode, spanned, step)
                for f in part
            }
        )
        sampled = []
        try:
            summary, sampled = DATASETS[context.dataset_adapter].sample_frames(
                context, root, episode, folder, frames
            )
            items = persist(wb, run["id"], episode, summary, sampled)
            span_rows = sampled
            break
        except CapExceeded:
            for row in sampled:
                if row.get("artifact") and row["artifact"] not in held:
                    (folder / row["artifact"]).unlink(missing_ok=True)
            if len(spanned) == 1:
                cap = context.workflow["max_evidence_frames"]
                have = len(wb.store.get("evidence", f"{run['id']}:{episode}")["items"])
                raise ValueError(
                    f"The span [{spanned[0][0]:g}, {spanned[0][1]:g}] s at "
                    f"{step:g} s would pass the plan's frame cap ({have} of "
                    f"{cap} frames are used); use a shorter span or a coarser step"
                ) from None
            spanned = spanned[:-1]
    evidence = [*evidence, *span_rows]
    new_ids = {row["id"] for row in evidence}
    added = [row for row in items if row["id"] in new_ids]
    window = context.workflow["boundary_window_seconds"]
    groups = []
    for at in kept:
        slack = context.workflow["boundary_tolerance_seconds"]
        near = [row for row in added if abs(row["timestamp"] - at) <= window + slack]
        groups.append((at, near))
    for start, end in spanned:
        near = [
            row for row in span_rows if start - 1e-6 <= row["timestamp"] <= end + 1e-6
        ]
        groups.append(((start, end), near))
    value = {
        "episode": episode,
        # One line per instant or span: how many frames it added and over what
        # span.
        # The ids are one `evidence.read` with images false away, and a
        # proposal may leave its citations to LEVI.
        "added": [
            {
                ("span" if isinstance(at, tuple) else "around"): list(at)
                if isinstance(at, tuple)
                else at,
                "frames": len(near),
                "from": round(min(r["timestamp"] for r in near), 3) if near else None,
                "to": round(max(r["timestamp"] for r in near), 3) if near else None,
            }
            for at, near in groups
        ],
        # Frames this episode holds, of the plan's cap.
        "total": len(items),
        "cap": context.workflow["max_evidence_frames"],
    }
    if len(kept) < len(around):
        value["skipped_around_seconds"] = list(around[len(kept) :])
    if len(spanned) < len(ranges):
        value["skipped_spans"] = [list(r) for r in ranges[len(spanned) :]]
    if "skipped_around_seconds" in value or "skipped_spans" in value:
        value["note"] = (
            "The plan's frame cap took only the first instants and spans; the "
            "skipped ones were not refined."
        )
    if layout == "mosaic":
        # The frames of every instant of this call on one sheet, six to a
        # row, split only past 30 tiles: one sheet per instant multiplied the
        # images an agent collects. Numbered per episode, so a later
        # refinement never replaces a sheet an earlier answer pointed to.
        prefix = f"episode_{episode:06d}--refine-"
        number = sum(
            1
            for sheet in wb.store.get("runs", run["id"]).get("sheets", [])
            if sheet.startswith(prefix)
        )
        seen, pictures = set(), []
        for _, near in groups:
            for row in near:
                if (
                    row["id"] not in seen
                    and row.get("artifact")
                    and (folder / row["artifact"]).exists()
                ):
                    seen.add(row["id"])
                    pictures.append(row)
        pictures.sort(key=lambda row: (row.get("camera_key") or "", row["timestamp"]))
        sheets = []
        for start in range(0, len(pictures), 30):
            chunk = pictures[start : start + 30]
            # Claim the name atomically: two refinements of one episode at
            # the same moment must not write the same sheet.
            while True:
                number += 1
                name = f"{prefix}{number:03d}-w{tile_width}.jpg"
                try:
                    (folder / name).open("x").close()
                    break
                except FileExistsError:
                    continue
            sheet = media.mosaic(
                chunk, folder, folder / name, tile_width=tile_width, columns=6
            )
            sheet.pop("tiles", None)
            # The answer's own `reading` says how to read these sheets.
            sheet.pop("reading", None)
            sheet["from"] = round(chunk[0]["timestamp"], 3)
            sheet["to"] = round(chunk[-1]["timestamp"], 3)
            sheets.append(sheet)
        if sheets:
            value["mosaics"] = sheets
            value["reading"] = (
                "Added frames in time order, six per row; each tile is "
                "labelled with its frame and time"
            )
            wb.store.mutate(
                "runs",
                run["id"],
                lambda record: record.update(
                    sheets=sorted(
                        {*record.get("sheets", []), *(s["artifact"] for s in sheets)}
                    )
                ),
            )
    return value


def rank_intervals(folder, rows, step):
    """Coarse intervals ordered by how much the picture changes across them.

    Two frames a coarse step apart that look alike rarely hide an event; two
    that differ a lot are where a short grasp or release most likely fell.
    Mean absolute difference of small grayscale thumbnails, per camera, so the
    ranking measures change and recognises nothing.
    """
    import cv2

    # Rebuild the coarse pass exactly as frame_scope took it: per camera, the
    # frame nearest each grid target plus the last frame. Refinement frames
    # sit inside the intervals being ranked and must not split them.
    cameras = {}
    for row in rows:
        if row.get("artifact") and (folder / row["artifact"]).exists():
            cameras.setdefault(row.get("camera_key") or "", []).append(row)
    coarse = {}
    for camera, frames in cameras.items():
        times = np.array([row["timestamp"] for row in frames])
        targets = list(np.arange(times.min(), times.max(), step)) + [times.max()]
        picked = {int(np.abs(times - target).argmin()) for target in targets}
        coarse[camera] = {frames[i]["timestamp"]: frames[i] for i in picked}
    scores = {}
    for frames in coarse.values():
        ordered = [frames[t] for t in sorted(frames)]
        pictures = []
        for row in ordered:
            image = cv2.imread(str(folder / row["artifact"]), cv2.IMREAD_GRAYSCALE)
            pictures.append(cv2.resize(image, (160, 120), interpolation=cv2.INTER_AREA))
        for a, b, first, second in zip(pictures, pictures[1:], ordered, ordered[1:]):
            span = (first["timestamp"], second["timestamp"])
            change = float(np.abs(a.astype(float) - b.astype(float)).mean())
            scores[span] = max(scores.get(span, 0.0), change)
    return [
        {
            "from": round(span[0], 3),
            "to": round(span[1], 3),
            "change": round(score, 2),
            "around_seconds": round((span[0] + span[1]) / 2, 3),
        }
        for span, score in sorted(scores.items(), key=lambda item: -item[1])
    ]


def model_workflow(workflow):
    """The workflow as the model's request states it: the plan's own, less
    ``event_intelligence`` -- LEVI's evidence policy, not something the
    model acts on (the candidates choose frames, they are never shown as
    findings). A workflow without it is returned as it is."""
    if "event_intelligence" not in workflow:
        return workflow
    return {k: v for k, v in workflow.items() if k != "event_intelligence"}


def event_settings(run):
    """The plan's ``workflow.event_intelligence`` block, or None when the
    plan does not turn it on (a key that is absent, as in every plan made
    before it existed)."""
    return (run["context"].get("workflow") or {}).get("event_intelligence") or None


def event_candidates(wb, run, episode):
    """Event candidates of one episode of a run, read from its snapshot with
    the plan's settings: ``{"candidates": [EventCandidate as dict], "error":
    None}`` in evidence priority (kept ones first, then merged ones), or no
    candidates and the reason when the signals cannot be read -- a dataset
    whose signals say nothing is still annotated from its pictures. Nothing
    is written: candidates are rebuilt from the snapshot whenever needed."""
    from .schema import TaskContext

    settings = event_settings(run)
    if settings is None:
        raise ValueError("This plan did not approve event intelligence")
    if episode not in run["context"]["episodes"]:
        raise ValueError("Episode outside approved scope")
    context = TaskContext.model_validate(run["context"])
    root = wb.store.run_dir(run["id"]) / "input"
    try:
        from levi.events import candidates, signal_profiles

        info = json.loads((root / "meta" / "info.json").read_text())
        stats = None
        if (root / "meta" / "stats.json").is_file():
            try:
                stats = json.loads((root / "meta" / "stats.json").read_text())
            except ValueError:
                stats = None
        table, _ = episode_times(context, root, episode)
        found = candidates.read(
            table,
            info,
            signal_profiles.for_dataset(root, info),
            stats,
            episode,
            sources=settings["sources"],
            merge_seconds=settings["merge_seconds"],
            change_point_penalty=settings["change_point_penalty"],
        )
    except Exception as exc:  # noqa: BLE001 - signals are an addition to the evidence
        # The run goes on from its pictures, but says why it had no
        # candidates: a reason code everywhere the result is recorded, and
        # the message without this machine's paths.
        if isinstance(exc, OSError) and exc.filename:
            message = f"{exc.strerror or 'unreadable'}: {Path(exc.filename).name}"
        else:
            message = str(exc).replace(str(wb.store.run_dir(run["id"])), "<run>")
            message = message.replace(str(wb.store.root), "<workspace>")
        return {
            "candidates": [],
            "error_code": candidate_error_code(exc),
            "error": f"{type(exc).__name__}: {message[:200]}",
            "error_type": type(exc).__name__,
        }
    kept = [c for c in found if c.status == "proposed"]
    return {
        "candidates": [c.model_dump() for c in found],
        "error_code": None if kept else "no_candidates",
        "error": None,
        "error_type": None,
    }


def candidate_error_code(exc):
    """Why an episode's candidates could not be read: ``unreadable`` (a
    file of the snapshot), ``invalid_signals`` (the table, ``meta`` or a
    signal declaration does not hold what the readers need) or
    ``internal_error`` (anything else, a defect in LEVI included). A read
    that worked but found nothing is ``no_candidates``."""
    if isinstance(exc, OSError):
        return "unreadable"
    if isinstance(exc, ValueError | KeyError | IndexError):
        return "invalid_signals"
    return "internal_error"


def candidate_counts(found):
    """What a run records of one episode's candidate read."""
    return {
        "proposed": sum(1 for c in found["candidates"] if c["status"] == "proposed"),
        "merged": sum(1 for c in found["candidates"] if c["status"] == "merged"),
        "error_code": found["error_code"],
        "error_type": found["error_type"],
        # Run events and shards only: provenance travels with the result.
        "error": found["error"],
    }


def event_focus(wb, run, episode):
    """An external agent's view of one episode's event candidates
    (``events.candidates``): the candidates, and the instants whose windows
    fit what is left of the plan's frame cap at the spacing
    ``evidence.refine`` samples (the boundary tolerance), most salient first,
    at most ``max_windows``. Text only: no frame is read or sampled here."""
    from levi.events import sampling

    from .schema import TaskContext

    settings = event_settings(run)
    if settings is None:
        raise ValueError("This plan did not approve event intelligence")
    if episode not in run["context"]["episodes"]:
        raise ValueError("Episode outside approved scope")
    if episode not in (run.get("prepared") or []) + run.get("completed", []):
        raise ValueError(
            "Prepare this episode (runs.prepare or evidence.read) before reading "
            "its event candidates"
        )
    context = TaskContext.model_validate(run["context"])
    flow = Workflow.model_validate(context.workflow)
    found = event_candidates(wb, run, episode)
    kept = [c for c in found["candidates"] if c["status"] == "proposed"]
    try:
        held = len(wb.store.get("evidence", f"{run['id']}:{episode}")["items"])
    except KeyError:
        held = 0
    root = wb.store.run_dir(run["id"]) / "input"
    _, times = episode_times(context, root, episode)
    left = max(0, flow.max_evidence_frames - held)
    try:
        suggested = sampling.plan(
            times,
            required=[],
            tiers=[
                (
                    sampling.CANDIDATES,
                    # Overlapping windows of different facts are read once.
                    sampling.candidate_windows(
                        [(c["center_time_s"], c["id"], {}) for c in kept],
                        settings["merge_seconds"],
                    ),
                )
            ],
            window=flow.boundary_window_seconds,
            spacing=flow.boundary_tolerance_seconds,
            cameras=len(context.cameras),
            # What the frame cap has left for this episode. A window frame the
            # ledger already holds is counted as new here (it would not be in
            # evidence.refine), so the suggestion errs on the side of fitting.
            cap=left,
            max_windows={sampling.CANDIDATES: settings["max_windows"]},
        ).windows()
    except Overflow:
        # Not one window fits what is left of the cap.
        suggested = []
    value = {
        "episode": episode,
        "candidates": [
            {
                "id": c["id"],
                "event_type": c["event_type"],
                "actor_id": c["actor_id"],
                "at": round(c["center_time_s"], 3),
                "window": [round(t, 3) for t in c["time_window_s"]],
                "salience": round(c["salience"], 3),
            }
            for c in kept
        ],
        "merged": len(found["candidates"]) - len(kept),
        "suggested_around_seconds": [round(t, 3) for t in suggested],
        "frames_left": left,
        "reading": (
            "Places where the robot's recorded signals changed, most salient "
            "first; salience orders where to look and is not a probability. "
            "A candidate is not a subtask boundary: refine around the "
            "suggested instants (evidence.refine) and place boundaries from "
            "what the frames show."
        ),
    }
    if found["error_code"]:
        value["error_code"] = found["error_code"]
    if found["error_type"]:
        # The type only: the message may name this machine's paths.
        value["error"] = found["error_type"]
    return value


def event_windows(
    wb, run, episode, proposals, spacing=None, limit=None, cap=None, candidates=None
):
    """Refinement targets of a plan with event intelligence on: the model's
    own boundaries (never dropped), then the windows around the most salient
    event candidates (at most ``max_windows``), then the published change
    windows, each whole or skipped, within the frame cap and the image limit
    (``levi.events.sampling.plan``).

    Returns (boundaries, window_seconds, plan summary). Raises
    ``Overflow`` when the model's own boundaries alone do not fit -- the
    refinement's cap, the image limit, or what the episode's evidence ledger
    may still take -- so ``fit_refinement`` tries a coarser spacing and, past
    the coarsest, stops with the numbers as before.

    The ledger: a refinement whose frames were persisted but whose request
    never finished (a provider error, the GPU gate, a pause) is planned again
    when the run resumes, under the image limit of that moment. The frames
    the ledger already holds are free; new ones count against the plan's
    frame cap, so the episode never passes it (``sampling.plan``,
    ``ledger_cap``). Which windows are read depends on the image limit: a
    resumed or repeated run reads the same frames only under the same limit.
    """
    plan, spacing, *_ = event_plan(
        wb, run, episode, proposals, spacing, limit, cap, candidates
    )
    # Every member's instant of a shared candidate window: the frames read
    # (``frame_scope`` around each) are then exactly the planned ones.
    windows = plan.read_at()
    summary = {"spacing_seconds": spacing, **plan.summary()}
    return list(proposals) + [Candidate(t) for t in windows], windows, summary


def event_plan(
    wb, run, episode, proposals, spacing=None, limit=None, cap=None, candidates=None
):
    """The ``levi.events.sampling.plan`` of a refinement with event
    intelligence on (see ``event_windows``): the draft's boundaries, then
    candidate and change windows, within ``cap``, ``limit`` (None: the whole
    episode, as ``episode_batches`` plans it) and the evidence ledger.
    Returns (plan, spacing, times, workflow, cameras)."""
    from levi.events import sampling

    from .schema import TaskContext

    settings = event_settings(run)
    context = TaskContext.model_validate(run["context"])
    flow = Workflow.model_validate(context.workflow)
    root = wb.store.run_dir(run["id"]) / "input"
    table, times = episode_times(context, root, episode)
    spacing = spacing or flow.boundary_tolerance_seconds / 2
    try:
        ledger = wb.store.get("evidence", f"{run['id']}:{episode}")["items"]
    except KeyError:
        ledger = []
    cameras = context.cameras or [None]
    have = {(row.get("camera_key"), row["frame_index"]) for row in ledger}
    held = frozenset(
        position
        for position, frame in enumerate(table.frame_index.to_numpy())
        if all((camera, int(frame)) in have for camera in cameras)
    )
    cap = flow.max_evidence_frames if cap is None else cap
    if candidates is None:
        candidates = event_candidates(wb, run, episode)["candidates"]
    top_k = (
        (run.get("harness") or {}).get("parameters", {}).get("evidence.refine_top_k", 0)
    )
    ranked = (
        changes(wb, run, episode, top_k)["suggested_around_seconds"] if top_k else []
    )
    required = [
        boundary
        for p in proposals
        for boundary in [p.start, p.end, *p.boundary_candidates]
        if boundary is not None
    ]
    tiers = [
        (
            sampling.CANDIDATES,
            # Kept candidates of different facts whose windows overlap share
            # one window: its frames are read once and it names every member
            # (``sampling.candidate_windows``).
            sampling.candidate_windows(
                [
                    (
                        c["center_time_s"],
                        c["id"],
                        {
                            "event_type": c["event_type"],
                            "actor_id": c.get("actor_id"),
                            "salience": round(c["salience"], 3),
                        },
                    )
                    for c in candidates
                    if c.get("status", "proposed") == "proposed"
                ],
                settings["merge_seconds"],
            ),
        ),
        (
            sampling.UNCERTAIN,
            [
                (t, f"change_{i}", {"source": "visual_change"})
                for i, t in enumerate(ranked)
            ],
        ),
    ]
    plan = sampling.plan(
        times,
        required=required,
        tiers=tiers,
        window=flow.boundary_window_seconds,
        spacing=spacing,
        cameras=len(context.cameras),
        cap=cap,
        limit=limit,
        max_windows={sampling.CANDIDATES: settings["max_windows"]},
        held=held,
        held_images=len(ledger),
        ledger_cap=flow.max_evidence_frames,
    )
    return plan, spacing, times, flow, len(context.cameras)


def harness_windows(
    wb, run, episode, proposals, spacing=None, limit=None, cap=None, *, events=None
):
    """Refinement targets for the in-process runtime: the model's proposals
    plus the published top-k change windows, trimmed to the frame cap.

    Returns (boundaries, window_seconds). Windows are dropped from the least
    changed first until the plan's frame cap holds; the model's own boundaries
    are never dropped. A run with no published value gets its proposals back.

    A plan with ``workflow.event_intelligence`` takes its windows from
    ``event_windows`` instead (event candidates first, then the change
    windows). ``events`` (a dict) passes that path its ``candidates`` and
    receives the plan's summary under ``"plan"``.
    """
    from .schema import TaskContext

    if event_settings(run) is not None:
        events = {} if events is None else events
        if events.get("candidates") is None:
            # Once per refinement, whatever spacings it then tries.
            found = event_candidates(wb, run, episode)
            events["candidates"] = found["candidates"]
            events["error"] = found["error"]
        boundaries, windows, summary = event_windows(
            wb,
            run,
            episode,
            proposals,
            spacing,
            limit,
            cap,
            events.get("candidates"),
        )
        events["plan"] = summary
        return boundaries, windows
    top_k = (
        (run.get("harness") or {}).get("parameters", {}).get("evidence.refine_top_k", 0)
    )
    if not top_k:
        return list(proposals), []
    ranked = changes(wb, run, episode, top_k)["suggested_around_seconds"]
    context = TaskContext.model_validate(run["context"])
    root = wb.store.run_dir(run["id"]) / "input"
    while ranked:
        boundaries = list(proposals) + [Candidate(t) for t in ranked]
        try:
            frame_scope(context, root, episode, boundaries, spacing, limit, cap)
            return boundaries, ranked
        except ValueError:
            ranked = ranked[:-1]
    return list(proposals), []


def changes(wb, run, episode, top_k=None):
    """Where to refine next: the coarse intervals that changed most."""
    if episode not in run["context"]["episodes"]:
        raise ValueError("Episode outside approved scope")
    record = wb.store.get("evidence", f"{run['id']}:{episode}")
    folder = wb.store.run_dir(run["id"]) / "evidence"
    # The step the coarse pass was widened to, when it did not fit max_images.
    step = (
        record["summary"].get("coarse_step_seconds")
        or run["context"]["workflow"]["coarse_step_seconds"]
    )
    ranked = rank_intervals(folder, record["items"], step)
    if top_k is None:
        top_k = (run.get("harness") or {}).get("parameters", {}).get(
            "evidence.refine_top_k", 0
        ) or 3
    return {
        "episode": episode,
        "intervals": ranked,
        "suggested_around_seconds": [row["around_seconds"] for row in ranked[:top_k]],
        "top_k": top_k,
        "method": "mean absolute difference of 160x120 grayscale coarse frames; "
        "a high score means the scene changed, not that a subtask boundary is there",
    }


def complete_external(proposals, evidence, summary):
    """What an external agent may leave to LEVI when it stages segments.

    Writing out evidence ids, repeating the description as an evidence note
    and hitting a float32 last-frame time exactly cost agents a helper script
    and a refused call each in the full-dataset runs. So, for proposals staged
    through ``annotations.propose_*`` only (never a model's own output):

    - no ``evidence_ids``: cite the observed frames inside ``[start, end)``,
      or the nearest observed frame to each boundary when none falls inside
      (at most 32, spread over the interval);
    - a ``success`` without ``evidence_note``: the description is the note;
    - a boundary within half a frame of the episode's first or last frame
      is that frame's time.
    """
    rows = sorted(
        (
            r
            for r in evidence
            if r.get("episode_index", summary["episode_index"])
            == summary["episode_index"]
        ),
        key=lambda r: r["timestamp"],
    )
    frames = summary.get("frames") or 0
    span = summary["end"] - summary["start"]
    half = span / (frames - 1) / 2 if frames > 1 and span > 0 else 0.05
    out = []
    for p in proposals:
        update = {}
        start, end = p.start, p.end
        if abs(start - summary["start"]) <= half:
            start = summary["start"]
        if end is not None and abs(end - summary["end"]) <= half:
            end = summary["end"]
        if (start, end) != (p.start, p.end):
            update.update(start=start, end=end)
        if not p.evidence_ids and rows:
            if end is None:
                inside = [r for r in rows if abs(r["timestamp"] - start) < 1e-6]
            else:
                # [start, end), and the last frame for a segment that ends there.
                closed = end >= summary["end"]
                inside = [
                    r
                    for r in rows
                    if start <= r["timestamp"] < end
                    or (closed and r["timestamp"] == end)
                ]
            stop = end if end is not None else start
            if not inside:
                inside = [
                    min(rows, key=lambda r: abs(r["timestamp"] - t))
                    for t in {start, stop}
                ]
            if len(inside) > 32:
                step = (len(inside) - 1) / 31
                inside = [inside[round(k * step)] for k in range(32)]
            update["evidence_ids"] = list(dict.fromkeys(r["id"] for r in inside))
        if p.outcome == "success" and not p.evidence_note:
            update["evidence_note"] = p.content[:1000]
        out.append(p.model_copy(update=update) if update else p)
    return out


def quality(context, proposals, evidence, summary):
    flow = Workflow.model_validate(context.workflow)
    warnings = []
    coverage = []
    known = {r["id"]: r for r in evidence}
    definitions = {d.id for d in flow.definitions}
    intervals = {}
    for i, p in enumerate(proposals):
        if flow.kind == "temporal" and p.kind == "segment":
            if p.subtask_id not in definitions and p.subtask_id not in {
                "unknown",
                "other",
                "background",
            }:
                # Name the rejected id and the approved set: an agent that has
                # to guess pays for another round trip, and the plan is the
                # only place these ids are defined.
                allowed = ", ".join(
                    sorted(definitions) + ["unknown", "other", "background"]
                )
                raise ValueError(
                    f"Unknown subtask identity {p.subtask_id!r} in proposal "
                    f"{i}; this plan defines: {allowed}. Use unknown/other/"
                    "background for unclassified behaviour, or plan the "
                    "subtask before proposing it."
                )
            if p.outcome is None:
                raise ValueError(
                    "Temporal attempts require success/failure/unknown outcome"
                )
            if p.outcome == "success" and not p.evidence_note:
                raise ValueError(
                    "Success requires a brief observable evidence statement"
                )
        if any(
            not np.isfinite(t) or t < summary["start"] or t > summary["end"]
            for t in p.boundary_candidates
        ):
            raise ValueError("Candidate boundary outside source time scope")
        if p.end is not None:
            coverage.append((p.start, p.end))
            for a, b in intervals.setdefault(p.layer, []):
                if (
                    flow.kind == "temporal"
                    and not flow.overlapping_layers
                    and p.start < b
                    and p.end > a
                ):
                    raise ValueError(
                        "Overlapping segments in an exclusive annotation layer"
                    )
            intervals[p.layer].append((p.start, p.end))
        if flow.kind == "temporal":
            points = [known[r]["timestamp"] for r in p.evidence_ids if r in known]
            for boundary in [p.start, p.end]:
                if boundary is not None and not any(
                    abs(t - boundary) <= flow.boundary_tolerance_seconds for t in points
                ):
                    warnings.append(
                        {
                            "proposal": i,
                            "reason": "boundary lacks nearby observed frame",
                            "boundary": boundary,
                        }
                    )
        if p.uncertainty:
            warnings.append({"proposal": i, "reason": p.uncertainty})
    # Dataset timestamps are float32 while these bounds are computed in
    # float64, so an interval that ends exactly at the episode's last frame can
    # leave a gap of a millionth of a second. A gap nobody could annotate is
    # not a gap; anything a single frame could cover is ignored.
    negligible = min(flow.boundary_tolerance_seconds, 1e-3)
    gaps = []
    cursor = summary["start"]
    for a, b in sorted(coverage):
        if a - cursor > negligible:
            gaps.append([cursor, a])
        cursor = max(cursor, b)
    if summary["end"] - cursor > negligible:
        gaps.append([cursor, summary["end"]])
    return {
        "warnings": warnings,
        "uncovered_intervals": gaps,
        "coverage_claim": "sampled; gaps are not evidence of inactivity",
        "human_review_required": bool(warnings or gaps),
    }


# Offsets (seconds) around a proposed boundary shown on a check row: the
# middle tile is the boundary, three frames on each side.
CHECK_OFFSETS = (-1.0, -0.6, -0.3, 0.0, 0.3, 0.6, 1.0)


def boundary_check(wb, run, episode, tile_width=224, offsets=CHECK_OFFSETS):
    """One sheet row per boundary of an episode's staged segments: the frames
    just before and after it, so the annotator checks each boundary against
    the definitions the plan states for the two subtasks it separates -- the
    look a careful reader gives every boundary, at one image per episode."""
    from .schema import TaskContext

    if episode not in run["completed"]:
        raise ValueError(f"Stage episode {episode} before checking its boundaries")
    shard = wb.store.get("shards", f"{run['id']}:{episode}")
    segments = sorted(
        (
            p
            for p in shard["output"]["proposals"]
            if p.get("kind") == "segment" and p.get("end") is not None
        ),
        key=lambda p: p["start"],
    )
    boundaries = [
        (b["start"], a.get("subtask_id"), b.get("subtask_id"))
        for a, b in pairwise(segments)
        if b["start"] > 0
    ]
    if not boundaries:
        return {"boundaries": []}, []
    context = TaskContext.model_validate(run["context"])
    if len(context.cameras) > 1:
        context = context.model_copy(update={"cameras": context.cameras[:1]})
    root = wb.store.run_dir(run["id"]) / "input"
    folder = wb.store.run_dir(run["id"]) / "evidence"
    table = media.episode_table(media.snapshot_state(context, root), episode)
    times = table.timestamp.to_numpy(dtype=float)
    grid = [
        [
            int(
                table.iloc[
                    int(np.abs(times - min(max(t + o, 0.0), times[-1])).argmin())
                ].frame_index
            )
            for o in offsets
        ]
        for t, _, _ in boundaries
    ]
    _, rows = DATASETS[context.dataset_adapter].sample_frames(
        context, root, episode, folder, sorted({f for row in grid for f in row})
    )
    by_frame = {row["frame_index"]: row for row in rows if row.get("artifact")}
    sheets = []
    prefix = f"episode_{episode:06d}--boundaries-"
    number = sum(
        1
        for sheet in wb.store.get("runs", run["id"]).get("sheets", [])
        if sheet.startswith(prefix)
    )
    per_sheet = 16
    for start in range(0, len(grid), per_sheet):
        tiles = [by_frame[f] for row in grid[start : start + per_sheet] for f in row]
        while True:
            number += 1
            name = f"{prefix}{number:03d}-w{tile_width}.jpg"
            try:
                (folder / name).open("x").close()
                break
            except FileExistsError:
                continue
        sheet = media.mosaic(
            tiles, folder, folder / name, tile_width=tile_width, columns=len(offsets)
        )
        for key in ("tiles", "reading"):
            sheet.pop(key, None)
        sheets.append(sheet)
    wb.store.mutate(
        "runs",
        run["id"],
        lambda record: record.update(
            sheets=sorted({*record.get("sheets", []), *(s["artifact"] for s in sheets)})
        ),
    )
    return {
        "boundaries": [[round(t, 3), a, b] for t, a, b in boundaries],
    }, sheets
