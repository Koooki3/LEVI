"""Pinned derived-member attribution; no mutation or deletion permission."""

from __future__ import annotations

import hashlib
import re
import stat
from pathlib import Path

from .. import dataset_management as dm
from . import management

EPISODE_FILE = re.compile(r"episode_(\d{6,})\.json")
HASH = re.compile(r"[0-9a-f]{64}")
REPORT_FILES = {
    "data/analysis.json",
    "data/records.json",
    "summary.en.md",
    "summary.zh-CN.md",
    "figures/success.svg",
}


def _unknown(message="Derived session membership cannot be verified"):
    return dm.ManagementError(409, message)


def episode_members(states, source_paths, identity):
    """Native dataset indices are owned only through exact state/demo/run rows."""
    expected = str(Path(identity["root"]) / identity["group"] / identity["task_folder"])
    if any(
        Path(path).parent != Path(expected) or ".." in Path(path).parts
        for path in source_paths
    ):
        raise _unknown("Episode path differs from its complete source identity")
    selected = {Path(path).name for path in source_paths}
    out = {}
    for name, state in states.items():
        management._component(name, "live dataset")
        if (
            state.get("root"),
            state.get("group"),
            state.get("task_folder"),
            state.get("source"),
        ) != (identity["root"], identity["group"], identity["task_folder"], expected):
            raise _unknown()
        demos = state.get("demos")
        if not isinstance(demos, dict):
            raise _unknown()
        by_index, indices = {}, []
        for demo, row in demos.items():
            if not isinstance(row, dict):
                raise _unknown()
            index = row.get("episode_index")
            if index is None:
                continue
            if (
                isinstance(index, bool)
                or not isinstance(index, int)
                or index < 0
                or index in by_index
            ):
                raise _unknown("Dataset episode indices have ambiguous ownership")
            by_index[index] = demo
            if demo in selected:
                if row.get("run_id") != identity["run_id"]:
                    raise _unknown()
                indices.append(index)
        out[name] = sorted(indices)
    return out


def catalog_members(snapshot, workspace, states, indices):
    """Namespaces follow their real native base and canonical capture/view mapping."""
    catalog = snapshot.json(
        workspace / "outputs/LEVI/workbench/datasets.json", optional=True
    )
    if catalog is None:
        if states:
            raise _unknown("The derived dataset catalog is missing")
        return {}
    if not isinstance(catalog, dict):
        raise _unknown()
    out = {}
    for name, item in catalog.items():
        if not isinstance(item, dict):
            raise _unknown()
        base = item.get("base") or name
        if base not in indices:
            continue
        management._component(name, "derived dataset")
        current = catalog.get(base)
        if not isinstance(current, dict) or current.get("base"):
            raise _unknown()
        capture = states[base].get("capture")
        if (
            not isinstance(capture, str)
            or not capture
            or current.get("path") != capture
            or item.get("path") != capture
            or item.get("view") != current.get("view")
        ):
            raise _unknown("Dataset alias differs from its recorded native source")
        snapshot._path(capture)
        if current.get("view"):
            snapshot._path(current["view"])
        out[name] = {"base": base, "indices": indices[base]}
    if not set(indices) <= set(out):
        raise _unknown("A live source is absent from the derived catalog")
    return out


def annotation_files(snapshot, folder, selected):
    """Attribute real per-episode language/outcome/status sidecars by their payload."""
    owned, retained = [], []
    for sub in (folder, folder / "outcomes", folder / "status"):
        for name in snapshot.listdir(sub, optional=True):
            path = sub / name
            if stat.S_ISDIR(snapshot.stat(path).st_mode):
                if sub == folder and name in {"outcomes", "status"}:
                    continue
                retained.append(
                    {"path": str(path), "reason": "unknown_annotation_membership"}
                )
                continue
            match = EPISODE_FILE.fullmatch(name)
            if not match:
                retained.append(
                    {
                        "path": str(path),
                        "reason": "shared_or_unknown_annotation_metadata",
                    }
                )
                continue
            index = int(match[1])
            if index not in selected:
                retained.append({"path": str(path), "reason": "another_episode"})
                continue
            value = snapshot.json(path)
            if (
                not isinstance(value, dict)
                or value.get("episode_index") != index
                or type(value.get("episode_index")) is not int
            ):
                raise _unknown("Annotation payload differs from its episode identity")
            owned.append(
                {"kind": "annotation", "path": str(path), "episode_index": index}
            )
    return owned, retained


def _indices(value):
    if (
        not isinstance(value, list)
        or any(isinstance(n, bool) or not isinstance(n, int) or n < 0 for n in value)
        or len(value) != len(set(value))
    ):
        raise _unknown("Value episode membership is invalid")
    return set(value)


def value_versions(snapshot, folder, dataset, selected, *, known_indices):
    """All real Value layouts/versions; shared advantages require member filtering."""
    versions = []
    for name in snapshot.listdir(folder / "revisions", optional=True):
        management._component(name, "Value revision")
        versions.append(
            (
                folder / "revisions" / name,
                "revision.json",
                "levi.recap_value.revision.v1",
            )
        )
    for model in snapshot.listdir(folder / "models", optional=True):
        management._component(model, "Value model")
        slot = folder / "models" / model
        head = snapshot.json(slot / "head.json", optional=True)
        names = snapshot.listdir(slot / "v", optional=True)
        if head is not None and (
            not isinstance(head, dict) or head.get("version") not in names
        ):
            raise _unknown("Value head points to an unverified version")
        for name in names:
            management._component(name, "Value version")
            versions.append(
                (slot / "v" / name, "result.json", "levi.recap_value.result.v1")
            )
    out = []
    for version, filename, schema in versions:
        record = snapshot.json(version / filename)
        summary = snapshot.json(version / "summary.json")
        if (
            not isinstance(record, dict)
            or record.get("schema") != schema
            or record.get("dataset") != dataset
            or not isinstance(summary, dict)
        ):
            raise _unknown("Value result differs from its native dataset")
        indices = _indices(record.get("episode_indices"))
        if (
            not indices <= set(known_indices)
            or type(record.get("episodes")) is not int
            or record["episodes"] != len(indices)
        ):
            raise _unknown("Value result contains unverified native source indices")
        if filename == "result.json" and (
            record.get("version") != version.name
            or record.get("model") != version.parent.parent.name
        ):
            raise _unknown("Value model/version differs from its publication")
        if filename == "revision.json" and record.get("revision_id") != version.name:
            raise _unknown("Value revision differs from its publication")
        rows = summary.get("episodes")
        if not isinstance(rows, dict) or set(rows) != {str(i) for i in indices}:
            raise _unknown("Value summary and result memberships disagree")
        removed = indices & set(selected)
        if not removed:
            continue
        files = []
        for index in sorted(removed):
            path = version / f"episode-{index:06d}.parquet"
            if not stat.S_ISREG(snapshot.stat(path).st_mode):
                raise _unknown()
            files.append(str(path))
        # Never select the whole Value library or an unfiltered shared table.
        aggregate = version / "advantages.parquet"
        if not stat.S_ISREG(snapshot.stat(aggregate).st_mode):
            raise _unknown()
        out.append(
            {
                "kind": "value_members",
                "path": str(version),
                "episode_files": files,
                "remove_indices": sorted(removed),
                "retain_indices": sorted(indices - removed),
                "metadata": [str(version / filename), str(version / "summary.json")],
                "shared_table": str(aggregate),
                "requires_member_filter": True,
                "requires_payload_verification": True,
            }
        )
    snapshot.assert_unchanged()
    return out


def report_versions(snapshot, root, identity, states, selected_demos, *, live_dir):
    """Verify real publish-live manifests and bytes, never infer from directory names."""
    management._component(identity["run_id"], "run id")
    source = Path(identity["root"]) / identity["group"] / identity["task_folder"]
    session_file = (
        Path(identity["root"])
        / ".eval_sessions"
        / f"{identity['group']}__{identity['task_folder']}.json"
    )
    session = snapshot.json(session_file)
    if (
        not isinstance(session, dict)
        or session.get("schema") != "levi.eval.session.v1"
        or (
            session.get("group"),
            session.get("task_folder"),
            session.get("run_id"),
            session.get("session_id") or "",
        )
        != (
            identity["group"],
            identity["task_folder"],
            identity["run_id"],
            identity["session_id"],
        )
    ):
        raise _unknown("Published analysis canonical session changed")
    session_hash = hashlib.sha256(snapshot.read(session_file)).hexdigest()
    target = (
        root
        / "models"
        / identity["group"]
        / identity["task_folder"]
        / "sessions"
        / identity["run_id"]
    )
    owned = []
    for name in snapshot.listdir(target / "versions", optional=True):
        if not HASH.fullmatch(name):
            raise _unknown("Published analysis has an unknown version identity")
        folder = target / "versions" / name
        raw = snapshot.read(folder / "manifest.json")
        manifest = snapshot.json(folder / "manifest.json")
        if hashlib.sha256(raw).hexdigest() != name or not isinstance(manifest, dict):
            raise _unknown("Published analysis manifest hash changed")
        provenance = manifest.get("source")
        if (
            manifest.get("schema") != "levi.live.analysis.export.v1"
            or (
                manifest.get("model"),
                manifest.get("task"),
                manifest.get("session"),
                manifest.get("session_id") or "",
            )
            != (
                identity["group"],
                identity["task_folder"],
                identity["run_id"],
                identity["session_id"],
            )
            or not isinstance(provenance, dict)
            or provenance.get("session_file") != str(session_file)
            or provenance.get("rollout_directory") != str(source)
            or provenance.get("session_sha256") != session_hash
        ):
            raise _unknown("Published analysis source revision cannot be verified")
        state_hashes = provenance.get("dataset_states")
        if (
            not isinstance(state_hashes, dict)
            or provenance.get("analysis_file") != str(live_dir / "analysis.jsonl")
            or provenance.get("analysis_sha256")
            != hashlib.sha256(snapshot.read(live_dir / "analysis.jsonl")).hexdigest()
        ):
            raise _unknown("Published analysis provenance generation changed")
        for state_file, digest in state_hashes.items():
            file = Path(state_file)
            if (
                file.parent != live_dir / "datasets"
                or file.suffix != ".json"
                or file.stem not in states
                or digest != hashlib.sha256(snapshot.read(file)).hexdigest()
            ):
                raise _unknown("Published analysis native state generation changed")
        files = manifest.get("files")
        if not isinstance(files, dict) or set(files) != REPORT_FILES:
            raise _unknown("Published analysis file membership is unknown")
        actual_files, pending = set(), [folder]
        while pending:
            current_path = pending.pop()
            for member_name in snapshot.listdir(current_path):
                member_path = current_path / member_name
                if stat.S_ISDIR(snapshot.stat(member_path).st_mode):
                    pending.append(member_path)
                else:
                    actual_files.add(str(member_path.relative_to(folder)))
        if actual_files != REPORT_FILES | {"manifest.json"}:
            raise _unknown("Published analysis directory membership changed")
        for relative, member in files.items():
            if not isinstance(member, dict):
                raise _unknown()
            content = snapshot.read(folder / relative)
            if member.get("sha256") != hashlib.sha256(
                content
            ).hexdigest() or member.get("bytes") != len(content):
                raise _unknown("Published analysis artifact changed")
        rows = snapshot.json(folder / "data/records.json")
        if not isinstance(rows, list) or not rows:
            raise _unknown()
        for row in rows:
            if (
                not isinstance(row, dict)
                or not isinstance(row.get("demo"), str)
                or not isinstance(row.get("dataset"), str)
            ):
                raise _unknown()
            management._component(row["demo"], "report demo")
            management._component(row["dataset"], "report dataset")
            if (
                not isinstance(row, dict)
                or (row.get("group"), row.get("task"), row.get("session"))
                != (identity["group"], identity["task_folder"], identity["run_id"])
                or row.get("demo") not in selected_demos
            ):
                raise _unknown("Published analysis mixes unowned session members")
            state = states.get(row.get("dataset"))
            current = ((state or {}).get("demos") or {}).get(row.get("demo"))
            if (
                not isinstance(state, dict)
                or state.get("source") != str(source)
                or (state.get("group"), state.get("task_folder"))
                != (identity["group"], identity["task_folder"])
            ):
                raise _unknown("Published analysis belongs to another physical source")
            if (
                str(live_dir / "datasets" / (row["dataset"] + ".json"))
                not in state_hashes
            ):
                raise _unknown("Published analysis has no native source manifest")
            header = snapshot.json(source / row["demo"] / "metadata.json")
            capture = header.get("eval") if isinstance(header, dict) else None
            if (
                not isinstance(capture, dict)
                or capture.get("run_id") != identity["run_id"]
                or (
                    "session_id" in capture
                    and capture["session_id"] != identity["session_id"]
                )
            ):
                raise _unknown("Published analysis episode capture identity changed")
            if (
                not isinstance(current, dict)
                or current.get("run_id") != identity["run_id"]
                or current.get("episode_index") != row.get("episode_index")
            ):
                raise _unknown(
                    "Published analysis record differs from the exact native source"
                )
        owned.append(
            {
                "kind": "published_analysis",
                "path": str(folder),
                "version": name,
                "requires_reference_update": True,
            }
        )
    snapshot.assert_unchanged()
    return owned


def preview(snapshot, workspace, states, source_paths, identity, *, live_dir):
    """Public member scope; incomplete storage operations explicitly block apply."""
    indices = episode_members(states, source_paths, identity)
    keys = catalog_members(snapshot, workspace, states, indices)
    state_root = workspace / "outputs/LEVI/workbench"
    owned, retained, updates, pending = [], [], [], []
    for name, entry in keys.items():
        selected = entry["indices"]
        annotations, kept = annotation_files(
            snapshot, state_root / "annotations" / name, selected
        )
        owned.extend(annotations)
        retained.extend(kept)
        revisions = state_root / "agent/datasets" / name / "revisions"
        for revision in snapshot.listdir(revisions, optional=True):
            management._component(revision, "annotation revision")
            annotations, kept = annotation_files(
                snapshot, revisions / revision / "annotations", selected
            )
            owned.extend(annotations)
            retained.extend(kept)
            if annotations:
                pending.append("annotation_publication_and_history_update_required")
        for path in (
            state_root / "object_annotations" / name,
            state_root / "reviews" / (name + ".json"),
        ):
            if snapshot.stat(path, optional=True) is not None:
                retained.append(
                    {
                        "path": str(path),
                        "reason": "shared_annotation_membership_update_required",
                    }
                )
                pending.append("shared_annotation_membership_update_required")
        base = entry["base"]
        known = [
            row["episode_index"]
            for row in states[base]["demos"].values()
            if isinstance(row, dict) and type(row.get("episode_index")) is int
        ]
        members = value_versions(
            snapshot,
            state_root / "recap_values" / name,
            name,
            selected,
            known_indices=known,
        )
        updates.extend(members)
        if members:
            pending.append("value_payload_filter_and_publication_required")
    owned.extend(
        report_versions(
            snapshot,
            workspace / "outputs/LEVI/evaluation-results",
            identity,
            states,
            {Path(p).name for p in source_paths},
            live_dir=live_dir,
        )
    )
    if any(row["kind"] == "published_analysis" for row in owned):
        pending.append("published_analysis_reference_update_required")
    if any("unknown" in row["reason"] for row in retained):
        pending.append("unknown_annotation_membership")
    snapshot.assert_unchanged()
    return {
        "exclusive": owned,
        "member_updates": updates,
        "retained": retained,
        "pending": sorted(set(pending)),
    }
