"""Pinned LeRobot evidence, including v3 shared video offsets. CPU decode only."""

import contextlib
import functools
import hashlib
import json
import shutil
import threading
import time
from contextvars import ContextVar
from pathlib import Path

import numpy as np
import pandas as pd

from .schema import EvidenceRef, TaskContext
from .store import Conflict, digest, file_hash

_LINKED_REPOS: ContextVar[dict | None] = ContextVar(
    "linked_media_repositories", default=None
)

# Seconds this process spent acquiring evidence, per episode index: ``decode_s``
# (opening the capture and decoding/seeking frames), ``pts_scan_s`` (the
# video's presentation-time index) and ``hash_s`` (SHA-256 of the video and of
# the evidence PNGs, cache checks included). A record of cost, never read to
# decide anything: the timed calls run exactly as they would untimed. The live
# worker writes it into ``live/stats.jsonl`` (``stages``).
ACQUISITION_KEYS = ("decode_s", "pts_scan_s", "hash_s")
_ACQUISITION: dict = {}
_ACQUISITION_LOCK = threading.Lock()


@contextlib.contextmanager
def _acquiring(episode, key):
    began = time.perf_counter()
    try:
        yield
    finally:
        took = time.perf_counter() - began
        with _ACQUISITION_LOCK:
            row = _ACQUISITION.setdefault(
                int(episode), dict.fromkeys(ACQUISITION_KEYS, 0.0)
            )
            row[key] += took


def acquisition_times() -> dict:
    """``{episode: {decode_s, pts_scan_s, hash_s}}`` summed so far (a copy)."""
    with _ACQUISITION_LOCK:
        return {ep: dict(row) for ep, row in _ACQUISITION.items()}


def reset_acquisition(carried=None) -> None:
    """Start the sums again, from ``carried`` (what ``acquisition_times`` gave,
    possibly through JSON: string keys) when given."""
    with _ACQUISITION_LOCK:
        _ACQUISITION.clear()
        for ep, row in (carried if isinstance(carried, dict) else {}).items():
            row = row if isinstance(row, dict) else {}
            with contextlib.suppress(TypeError, ValueError):
                _ACQUISITION[int(ep)] = {
                    k: float(row.get(k) or 0.0) for k in ACQUISITION_KEYS
                }


def in_workbench(fn):
    """Map old source repo IDs only within this request/execution context.

    Persisted runs keep their source context for the live worker. Concurrent
    workbenches never replace process-wide roots or environment variables.
    """

    @functools.wraps(fn)
    def wrapped(wb, *args, **kwargs):
        if getattr(wb, "source_link", None) is None:
            return fn(wb, *args, **kwargs)
        from levi import links

        source = wb.source_link
        home = wb.store.state.resolve()
        _check_link(source.name, home, source.source)
        mapping = {}
        for link in links.links().values():
            state, dataset = links.target(link.name, wb.store.state)
            if state.resolve() == home:
                identity = (link.name, home, dataset)
                mapping["local/" + link.source] = identity
                mapping["local/" + link.name] = identity
        token = _LINKED_REPOS.set(mapping)
        try:
            return fn(wb, *args, **kwargs)
        finally:
            _LINKED_REPOS.reset(token)

    return wrapped


def _check_link(name, home, dataset):
    from levi import links

    current = links.get(name)
    if current is None:
        raise Conflict("The pinned media source disappeared or changed")
    state, source = links.target(name, home)
    if state.resolve() != home or source != dataset:
        raise Conflict("The pinned media source disappeared or changed")


def backend():
    # Existing reader/validator is the authority for supported dataset versions.
    from backend import app

    return app


def state_for(context: TaskContext):
    app = backend()
    mapping = _LINKED_REPOS.get()
    if mapping is None:
        return app._ensure_state(
            app.DatasetRef(repo_id=context.repo_id, revision=context.revision)
        )
    identity = mapping.get(context.repo_id)
    if identity is None:
        raise Conflict("The media dataset is not mapped to this pinned workbench")
    name, home, dataset = identity
    _check_link(name, home, dataset)
    state = app._ensure_state(
        app.DatasetRef(repo_id="local/" + name, revision=context.revision)
    )
    _check_link(name, home, dataset)
    return state


def pin_remote(context: TaskContext):
    if context.repo_id.startswith("local/"):
        return context
    from huggingface_hub import HfApi

    from levi.auth import token

    commit = (
        HfApi(token=token())
        .dataset_info(context.repo_id, revision=context.revision or "main")
        .sha
    )
    return context.model_copy(update={"revision": commit})


def video_relative(state, episode, camera):
    row = (
        state.episodes_df[state.episodes_df.episode_index == episode].iloc[0].to_dict()
    )
    info = state.info
    if info["codebase_version"].startswith("v2"):
        chunk = episode // int(info.get("chunks_size", 1000))
        return info["video_path"].format(
            episode_chunk=chunk,
            chunk_index=chunk,
            episode_index=episode,
            video_key=camera,
        ), 0.0
    prefix = f"videos/{camera}"
    chunk = int(row[f"{prefix}/chunk_index"])
    file = int(row[f"{prefix}/file_index"])
    return info["video_path"].format(
        chunk_index=chunk,
        file_index=file,
        video_chunk_index=chunk,
        video_file_index=file,
        video_key=camera,
    ), float(row[f"{prefix}/from_timestamp"])


def inspect(context: TaskContext):
    state = state_for(context)
    known = set(map(int, state.episodes_df.episode_index))
    if not set(context.episodes) <= known:
        raise ValueError("Unknown episode in selected scope")
    for camera in context.cameras:
        if state.info.get("features", {}).get(camera, {}).get("dtype") != "video":
            raise ValueError("Selected camera is not a supported video feature")
    files = {
        p.relative_to(state.root).as_posix(): p.stat().st_size
        for p in (state.root / "meta").rglob("*")
        if p.is_file()
    }
    app = backend()
    for episode in context.episodes:
        path = app._episode_data_path(state, episode)
        if path is None:
            raise ValueError("Episode table unavailable")
        files[path.relative_to(state.root).as_posix()] = path.stat().st_size
        for camera in context.cameras:
            relative, _ = video_relative(state, episode, camera)
            path = app.inside(relative, state.root)
            if path.exists():
                files[relative] = path.stat().st_size
            elif state.repo_id:
                # Resolve size without downloading the video. Execution downloads
                # the same pinned commit only after the user accepts this plan.
                from huggingface_hub import HfApi

                from levi.auth import token

                rows = HfApi(token=token()).get_paths_info(
                    state.repo_id,
                    [relative],
                    repo_type="dataset",
                    revision=context.revision,
                )
                if not rows or not hasattr(rows[0], "size"):
                    raise ValueError("Pinned video is unavailable")
                files[relative] = rows[0].size
            else:
                raise ValueError("Selected video is missing")
    return state, files


def snapshot(
    context: TaskContext, destination: Path, expected_files: dict, expected_hashes=None
):
    app = backend()
    state, files = inspect(context)
    if files != expected_files:
        raise ValueError(
            "Input file set or sizes changed since planning; create a new plan"
        )
    if sum(files.values()) > context.budget.max_snapshot_bytes:
        raise ValueError("Snapshot exceeds storage budget")
    destination.mkdir(parents=True, exist_ok=False)
    manifest = {}
    for relative in sorted(files):
        source = app.inside(relative, state.root)
        if not source.exists() and state.repo_id:
            from huggingface_hub import hf_hub_download

            from levi.auth import token

            hf_hub_download(
                state.repo_id,
                filename=relative,
                repo_type="dataset",
                revision=context.revision,
                token=token(),
                local_dir=state.root,
            )
        if not source.is_file() or source.stat().st_size != files[relative]:
            raise ValueError("Input changed before snapshot")
        target = app.inside(relative, destination)
        target.parent.mkdir(parents=True, exist_ok=True)
        before = file_hash(source)
        if (
            expected_hashes
            and relative in expected_hashes
            and expected_hashes[relative] != before
        ):
            raise ValueError("Input content changed since planning; create a new plan")
        shutil.copyfile(source, target)
        if file_hash(target) != before or file_hash(source) != before:
            raise ValueError("Input changed during snapshot")
        manifest[relative] = before
    (destination.parent / "input-manifest.json").write_text(
        json.dumps(manifest, sort_keys=True)
    )
    return {"files": manifest, "sha256": digest(manifest)}


def verify_source(context, manifest):
    state = state_for(context)
    for relative, expected in manifest["files"].items():
        path = backend().inside(relative, state.root)
        if not path.is_file() or file_hash(path) != expected:
            raise ValueError("Source changed since snapshot; create a new run")


def snapshot_state(context, root):
    app = backend()
    # _load_state avoids the stat-only cache and works with private snapshot roots.
    return app._load_state(
        app.DatasetRef(local_path=str(root)), "agent::" + str(root), annotations=False
    )


def episode_table(state, episode):
    path = backend()._episode_data_path(state, episode)
    if path is None:
        raise ValueError("Episode table missing")
    df = pd.read_parquet(path)
    if "episode_index" in df:
        df = df[df.episode_index == episode]
    if df.empty or "timestamp" not in df or "frame_index" not in df:
        raise ValueError("Episode has no frame/timestamp ledger")
    if not np.isfinite(df.timestamp.to_numpy(dtype=float)).all():
        raise ValueError("Non-finite timestamps")
    return df.sort_values("frame_index").reset_index(drop=True)


# Seconds between the final-state samples of a review (``final_samples``).
FINAL_SPACING = 0.5
# Evidence frames this close ahead of the last one read are decoded on to,
# not sought (a seek decodes again from the previous keyframe).
SEEK_AHEAD = 64


class FrameReader:
    """Exact frames of one open capture, cheapest in increasing order.

    A frame a few ahead of the last one read is reached by decoding on
    (grab); anything else is sought. Either way the capture must then stand
    right after the requested frame, or the read fails."""

    def __init__(self, cap):
        self.cap = cap
        # The frame the capture returns next when read on without seeking.
        self.following = 0

    def read(self, frame):
        import cv2

        ahead = frame - self.following
        if 0 <= ahead <= SEEK_AHEAD:
            ok = all(self.cap.grab() for _ in range(ahead))
        else:
            ok = self.cap.set(cv2.CAP_PROP_POS_FRAMES, frame)
        ok, image = self.cap.read() if ok else (False, None)
        # A failed read leaves the position unknown: seek next time.
        self.following = frame + 1 if ok else -1
        if not ok or abs(self.cap.get(cv2.CAP_PROP_POS_FRAMES) - 1 - frame) > 0.5:
            raise ValueError("Evidence frame decoding/seek failed")
        return image


def sample(context, root, episode, artifact_dir, *, frame_indices=None):
    import cv2

    state = snapshot_state(context, root)
    table = episode_table(state, episode)
    final = min(
        int(context.workflow.get("final_samples") or 0), context.samples_per_episode
    )
    spread = context.samples_per_episode - final
    positions = set(np.linspace(0, len(table) - 1, spread).astype(int))
    times = table.timestamp.to_numpy(dtype=float)
    for k in range(final):
        positions.add(int(np.abs(times - (times[-1] - FINAL_SPACING * k)).argmin()))
    positions = sorted(positions)
    if frame_indices is not None:
        positions = [
            i for i, row in table.iterrows() if int(row.frame_index) in frame_indices
        ]
        if len(positions) != len(frame_indices):
            raise ValueError("Evidence frame missing from source")
    ledger_path = root / "meta/levi_provenance.jsonl"
    ledger = {}
    if ledger_path.exists():
        for line in ledger_path.read_text().splitlines():
            item = json.loads(line)
            if item.get("episode_index") == episode:
                ledger = item
                break
    artifact_dir.mkdir(parents=True, exist_ok=True)
    # The storage budget covers every artifact of the run; measured once and
    # then counted up, not re-listed per frame (that grew with the run).
    used = sum(p.stat().st_size for p in artifact_dir.iterdir() if p.is_file())
    evidence = []
    for camera in context.cameras or [None]:
        cap = None
        offset = 0.0
        if camera:
            relative, offset = video_relative(state, episode, camera)
            with _acquiring(episode, "decode_s"):
                cap = cv2.VideoCapture(str(backend().inside(relative, root)))
            if not cap.isOpened():
                raise ValueError("Cannot decode the selected video")
            reader = FrameReader(cap)
            from urllib.parse import quote

            from .video_evidence import frame_index

            with _acquiring(episode, "hash_s"):
                video_sha = file_hash(backend().inside(relative, root))
            with _acquiring(episode, "pts_scan_s"):
                pts = frame_index(
                    backend().inside(relative, root),
                    artifact_dir
                    / f"episode_{episode:06d}--{quote(camera, safe='._-')}--video-index.json",
                    checksum=video_sha,
                )
        try:
            for position in positions:
                row = table.iloc[position]
                timestamp = float(row.timestamp)
                frame = int(row.frame_index)
                from urllib.parse import quote

                evidence_id = f"episode_{episode:06d}--{quote(camera or 'table', safe='._-')}--frame_{frame:06d}"
                artifact = None
                size = None
                sha = digest({"frame": frame, "timestamp": timestamp})
                decoded_time = None
                decoded_frame = None
                if cap:
                    from .video_evidence import locate

                    decoded_frame, decoded_time = locate(
                        pts,
                        offset + timestamp,
                        context.workflow["boundary_tolerance_seconds"],
                    )
                    cache_path = artifact_dir / (evidence_id + ".json")
                    image_path = artifact_dir / (evidence_id + ".png")
                    cache_key = digest(
                        {
                            "video": video_sha,
                            "frame": decoded_frame,
                            "timestamp": timestamp,
                            "preprocess": "native-png-v1",
                        }
                    )
                    if cache_path.is_file() and image_path.is_file():
                        cached = json.loads(cache_path.read_text())
                        if cached["key"] == cache_key:
                            with _acquiring(episode, "hash_s"):
                                same = file_hash(image_path) == cached["row"]["sha256"]
                        else:
                            same = False
                        if same:
                            evidence.append(cached["row"])
                            continue
                    with _acquiring(episode, "decode_s"):
                        image = reader.read(decoded_frame)
                    size = [int(image.shape[0]), int(image.shape[1])]
                    # Lossless evidence; native coordinates are never resized.
                    ok, encoded = cv2.imencode(".png", image)
                    if not ok:
                        raise ValueError("Evidence PNG encoding failed")
                    data = encoded.tobytes()
                    if used + len(data) > context.budget.max_artifact_bytes:
                        raise ValueError(
                            "Evidence artifacts exceed the approved storage budget"
                        )
                    artifact = evidence_id + ".png"
                    (artifact_dir / artifact).write_bytes(data)
                    used += len(data)
                    with _acquiring(episode, "hash_s"):
                        sha = hashlib.sha256(data).hexdigest()
                evidence.append(
                    EvidenceRef(
                        id=evidence_id,
                        episode_index=episode,
                        camera_key=camera,
                        frame_index=frame,
                        timestamp=timestamp,
                        video_timestamp=offset + timestamp if camera else None,
                        artifact=artifact,
                        sha256=sha,
                        source_size=size,
                        decoded_video_timestamp=decoded_time,
                        decoded_video_frame=decoded_frame,
                        temporal_error_seconds=abs(decoded_time - offset - timestamp)
                        if decoded_time is not None
                        else None,
                        source_timestamp=(
                            ledger.get("source_capture_timestamps")
                            or [None] * len(table)
                        )[position],
                        source_frame_id=(
                            ledger.get("source_frame_ids") or [None] * len(table)
                        )[position],
                    ).model_dump()
                )
                if cap:
                    cache_path.write_text(
                        json.dumps({"key": cache_key, "row": evidence[-1]})
                    )
        finally:
            if cap:
                cap.release()
    # Model sees small summaries, never arbitrary local paths or raw video blobs.
    summary = {
        "episode_index": episode,
        "frames": len(table),
        "start": float(table.timestamp.min()),
        "end": float(table.timestamp.max()),
        "tasks": state.episodes_df[state.episodes_df.episode_index == episode]
        .iloc[0]
        .get("tasks", []),
    }
    if hasattr(summary["tasks"], "tolist"):
        summary["tasks"] = summary["tasks"].tolist()
    return summary, evidence


def mosaic(items, evidence_dir, destination, *, tile_width=320, columns=4):
    """One labelled contact sheet for a page of evidence frames.

    A coarse temporal pass needs to see many frames at once; sending them as
    separate images costs an order of magnitude more tokens than one sheet at
    the same effective resolution. Tiles keep their exact evidence id, frame
    index and timestamp, so a suggestion can still cite the individual frame
    it was read from.
    """
    import cv2
    import numpy as np

    if not items:
        raise ValueError("No evidence frames to lay out")
    tiles, index = [], []
    # Frames from more than one camera say which on their label.
    mixed = len({item.get("camera_key") for item in items}) > 1
    for position, item in enumerate(items):
        if not item.get("artifact"):
            raise ValueError("Table-only evidence has no image to lay out")
        image = cv2.imread(str(evidence_dir / item["artifact"]))
        if image is None:
            raise ValueError(f"Unreadable evidence artifact: {item['artifact']}")
        height = max(1, round(image.shape[0] * tile_width / image.shape[1]))
        image = cv2.resize(image, (tile_width, height))
        label = f"f{item['frame_index']} {item['timestamp']:.2f}s"
        if mixed and item.get("camera_key"):
            label += " " + str(item["camera_key"]).rsplit(".", 1)[-1]
        cv2.rectangle(image, (0, 0), (8 + 7 * len(label), 17), (0, 0, 0), -1)
        cv2.putText(
            image, label, (4, 13), cv2.FONT_HERSHEY_SIMPLEX, 0.42, (0, 255, 255), 1
        )
        tiles.append(image)
        index.append(
            {
                "evidence_id": item["id"],
                "row": position // columns,
                "column": position % columns,
                "frame_index": item["frame_index"],
                "timestamp": item["timestamp"],
                "camera_key": item.get("camera_key"),
            }
        )
    # Cameras with different aspect ratios give tiles of different heights;
    # pad them to one height so the rows can be stacked.
    tallest = max(tile.shape[0] for tile in tiles)
    tiles = [
        np.vstack(
            [tile, np.zeros((tallest - tile.shape[0], *tile.shape[1:]), tile.dtype)]
        )
        if tile.shape[0] < tallest
        else tile
        for tile in tiles
    ]
    blank = np.zeros_like(tiles[0])
    rows = [
        np.hstack(tiles[i : i + columns] + [blank] * ((-len(tiles)) % columns))
        if i + columns > len(tiles)
        else np.hstack(tiles[i : i + columns])
        for i in range(0, len(tiles), columns)
    ]
    destination.parent.mkdir(parents=True, exist_ok=True)
    sheet = np.vstack(rows)
    # A sheet is a reading aid derived from hashed frames, so it is JPEG: a
    # PNG sheet of 32 frames weighed 1-2.4 MB, and an agent's context of such
    # sheets passed the model's request size and lost its oldest images.
    params = (
        [cv2.IMWRITE_JPEG_QUALITY, 85]
        if destination.suffix.lower() in {".jpg", ".jpeg"}
        else []
    )
    if not cv2.imwrite(str(destination), sheet, params):
        raise ValueError("Could not write the evidence sheet")
    return {
        "artifact": destination.name,
        "width": int(sheet.shape[1]),
        "height": int(sheet.shape[0]),
        "tile_width": tile_width,
        "columns": columns,
        "tiles": index,
        "reading": "One sheet of the same evidence frames; cite the tile's evidence_id",
    }
