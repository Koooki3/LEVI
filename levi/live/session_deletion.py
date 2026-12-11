"""Read-only source ownership planning; this is not deletion permission.

The existing person API remains record-only. Physical application, shared
membership updates and writer-descendant proof are deliberately unavailable.
"""

from __future__ import annotations

import contextlib
import socket
import stat
from pathlib import Path
from types import SimpleNamespace

from .. import dataset_management as data_management
from . import criteria, management, mirror, session_deletion_members, sessions
from .session_deletion_io import BudgetExceeded, RequestBudget, Snapshot, stamp

SCHEMA = "levi.live.session-data-plan.v1"
MAX_FILES = 4096
MAX_SESSIONS = 256


def _physical(path):
    if not isinstance(path, str) or not path or not Path(path).is_absolute():
        raise data_management.ManagementError(
            400, "A canonical absolute root is required"
        )
    path = Path(path).absolute()
    if any(p.is_symlink() for p in (*path.parents, path)):
        raise data_management.ManagementError(
            409, "A source path contains a symbolic link"
        )
    return path


PROTECTED_EXACT = ("gold",)
PROTECTED_PREFIX = ("data_robot", "online_rollout_data")


def _protected(path):
    """The first protected path component, or None.

    Components are compared one at a time, never as substrings of the whole
    path and ignoring case: ``gold`` must equal a component, while a component
    that starts with ``data_robot`` or ``online_rollout_data`` (so also
    ``data_robot2`` and ``online_rollout_data_x``) is source data. A component
    that merely contains such a name (``my_data_robot``) is not.
    """
    for part in Path(path).parts:
        lowered = part.lower()
        if lowered in PROTECTED_EXACT or lowered.startswith(PROTECTED_PREFIX):
            return part
    return None


def _assert_unprotected(path):
    part = _protected(path)
    if part is not None:
        raise data_management.ManagementError(
            409,
            f"Source data is protected ({part}): rollouts under data_robot, "
            "online_rollout_data* or gold are never listed for deletion",
        )


def _confine_scope(workspace, source, candidates, derived):
    """Every listed deletion path lies in its source folder; derived ones in the workspace."""
    for path in candidates:
        if Path(path).parent != source or Path(path).is_symlink():
            raise data_management.ManagementError(
                409, "A source candidate lies outside its session source folder"
            )
    for key in ("exclusive", "member_updates"):
        for row in derived[key]:
            path = Path(row["path"])
            if (
                not path.is_absolute()
                or ".." in path.parts
                or not path.is_relative_to(workspace)
                or "gold" in path.relative_to(workspace).parts
            ):
                raise data_management.ManagementError(
                    409, "A derived deletion path lies outside the live workspace"
                )


def _row(path, st):
    values = stamp(st)
    return [str(path), *values[:5], values[6], values[5]]


def _manifest(directory, snapshot):
    rows, pending = [], [directory]
    while pending:
        path = pending.pop()
        st = snapshot.stat(path, optional=path == directory)
        if st is None:
            continue
        rows.append(_row(path, st))
        if stat.S_ISDIR(st.st_mode):
            pending.extend(path / name for name in reversed(snapshot.listdir(path)))
    return sorted(rows)


def _source_manifest(source, candidates, snapshot):
    """Shallow rows for the source folder and its entries, deep rows only for candidates.

    Other runs' trees are not walked, so they neither consume the scan budget
    nor change the fingerprint.
    """
    rows = {}
    st = snapshot.stat(source, optional=True)
    if st is not None:
        rows[str(source)] = _row(source, st)
        for name in snapshot.listdir(source):
            rows[str(source / name)] = _row(source / name, snapshot.stat(source / name))
    for path in candidates:
        for row in _manifest(path, snapshot):
            rows[row[0]] = row
    return sorted(rows.values())


def _session(config, identity, snapshot):
    root = Path(identity["root"]).absolute()
    if str(root) not in {
        str(Path(r).expanduser().absolute()) for r in config.watch.roots
    }:
        raise data_management.ManagementError(404, "Unknown evaluation root")
    group = management._component(identity["group"], "evaluation group")
    task = management._component(identity["task_folder"], "task folder")
    path = root / sessions.SESSION_DIR / f"{group}__{task}.json"
    value = snapshot.json(path)
    if not isinstance(value, dict) or value.get("schema") != "levi.eval.session.v1":
        raise data_management.ManagementError(
            409, "The canonical session cannot be verified"
        )
    if value.get("group") != group or value.get("task_folder") != task:
        raise data_management.ManagementError(
            409, "The canonical session identity changed"
        )
    sid = value.get("session_id")
    if sid is not None and not isinstance(sid, str):
        raise data_management.ManagementError(
            409, "The canonical session identity changed"
        )
    sid = sid or ""
    run = value.get("run_id")
    if (
        not isinstance(run, str)
        or not run
        or run != identity["run_id"]
        or sid != identity["session_id"]
    ):
        raise data_management.ManagementError(
            409, "The session run or session identity changed"
        )
    return SimpleNamespace(
        root=str(root),
        group=group,
        task_folder=task,
        path=str(path),
        run_id=run,
        session_id=sid,
    ), value


def _states(config, session, snapshot):
    folder = config.live_dir / "datasets"
    all_states, related = {}, {}
    for file in snapshot.listdir(folder, optional=True):
        if not file.endswith(".json"):
            continue
        name = management._component(file[:-5], "live dataset")
        value = snapshot.json(folder / file)
        if (
            not isinstance(value, dict)
            or value.get("schema") != mirror.SCHEMA
            or value.get("name") != name
        ):
            raise data_management.ManagementError(
                409, "The live dataset identity is unknown"
            )
        all_states[name] = value
        if (
            value.get("root") == session.root
            and value.get("group") == session.group
            and value.get("task_folder") == session.task_folder
        ):
            if value.get("source") != str(
                Path(session.root) / session.group / session.task_folder
            ):
                raise data_management.ManagementError(
                    409, "The pipeline source identity changed"
                )
            related[name] = value
    base = mirror.dataset_name(session.group, session.task_folder)
    if not related and base in all_states:
        raise data_management.ManagementError(
            409, "The pipeline source cannot be resolved exactly"
        )
    return related, set(related) or {base}


def _writer_stopped(value):
    pid = value.get("pid")
    if (
        isinstance(pid, bool)
        or not isinstance(pid, int)
        or pid <= 0
        or value.get("host") != socket.gethostname()
        or sessions._alive(pid, value.get("host")) is not False
    ):
        raise data_management.Busy(
            "The evaluation writer is alive or cannot be verified stopped"
        )
    if value.get("state") not in management.TERMINAL:
        raise data_management.Busy("A terminal evaluation session is required")


def _duplicates(root, session, snapshot):
    directory = root / sessions.SESSION_DIR
    rows = [
        directory / name
        for name in snapshot.listdir(directory)
        if name.endswith(".json")
    ]
    if len(rows) > MAX_SESSIONS:
        raise data_management.ManagementError(
            409, "Session planning scan limit exceeded"
        )
    evidence = []
    for path in rows:
        raw = snapshot.json(path)
        if not isinstance(raw, dict):
            raise data_management.ManagementError(
                409, "A session pointer cannot be verified"
            )
        if path != Path(session.path) and raw.get("run_id") == session.run_id:
            raise data_management.ManagementError(
                409, "The run is referenced by another session pointer"
            )
        evidence.append([str(path), raw])
    return evidence


def plan(config, identity):
    """Plan exact rollout candidates and shared retention, without deleting files."""
    if not isinstance(identity, dict) or not all(
        k in identity for k in ("root", "group", "task_folder", "run_id", "session_id")
    ):
        raise data_management.ManagementError(
            400, "The complete session identity is required"
        )
    root = _physical(identity["root"])
    workspace = _physical(str(config.workspace.absolute()))
    if workspace != management._workspace(config):
        raise data_management.ManagementError(
            409, "The live workspace identity changed"
        )
    budget = RequestBudget(max_entries=MAX_FILES)
    first = Snapshot([root, workspace], max_entries=MAX_FILES, budget=budget)
    session, _ = _session(config, identity, first)
    _assert_unprotected(Path(session.root) / session.group / session.task_folder)
    related, names = _states(config, session, first)
    first.assert_unchanged()
    locks = [
        workspace / "live/datasets" / f"{name}.catalogue.lock" for name in sorted(names)
    ]
    with contextlib.ExitStack() as stack:
        for path in locks:
            stack.enter_context(first.lock(path))
        first.assert_unchanged(added_locks=locks)
        snapshot = Snapshot([root, workspace], max_entries=MAX_FILES, budget=budget)
        session, value = _session(config, identity, snapshot)
        if (
            not isinstance(identity["run_id"], str)
            or not identity["run_id"]
            or identity["run_id"] != session.run_id
        ):
            raise data_management.ManagementError(
                409, "The session run identity changed"
            )
        if identity["session_id"] != session.session_id or str(root) != session.root:
            raise data_management.ManagementError(
                409, "The canonical session identity changed"
            )
        _writer_stopped(value)
        current_related, current_names = _states(config, session, snapshot)
        if current_names != names or current_related != related:
            raise data_management.ManagementError(
                409, "Pipeline identity changed while planning"
            )
        pointers = _duplicates(root, session, snapshot)
        source = data_management.confined(
            root / session.group / session.task_folder, root
        )
        data_management.assert_idle(workspace, names, [source])
        candidates, retained = [], []
        for path in [source / name for name in snapshot.listdir(source, optional=True)]:
            if not stat.S_ISDIR(snapshot.stat(path).st_mode) or criteria.kind_of(
                path.name
            ) not in {
                "demo",
                "incomplete",
            }:
                retained.append(
                    {"path": str(path), "reason": "not_an_episode_directory"}
                )
                continue
            metadata_path = data_management.confined(path / "metadata.json", root)
            metadata = snapshot.json(metadata_path, optional=True)
            capture = metadata.get("eval") if isinstance(metadata, dict) else None
            if (
                not isinstance(capture, dict)
                or not isinstance(capture.get("run_id"), str)
                or not capture["run_id"]
            ):
                raise data_management.ManagementError(
                    409, "An episode has unknown session ownership"
                )
            if capture["run_id"] != session.run_id:
                retained.append({"path": str(path), "reason": "another_run"})
                continue
            if "session_id" in capture and capture["session_id"] != session.session_id:
                raise data_management.ManagementError(
                    409, "An episode session identity does not match"
                )
            for state in related.values():
                demos = state.get("demos")
                if not isinstance(demos, dict):
                    raise data_management.ManagementError(
                        409, "The mirrored episode ownership is unknown"
                    )
                row = demos.get(path.name)
                if row is not None and (
                    not isinstance(row, dict) or row.get("run_id") != session.run_id
                ):
                    raise data_management.ManagementError(
                        409, "The mirrored episode run identity does not match"
                    )
            candidates.append(path)
        data_management._protect(candidates)
        try:
            derived = session_deletion_members.preview(
                snapshot,
                workspace,
                related,
                candidates,
                identity,
                live_dir=config.live_dir,
            )
        except BudgetExceeded:
            raise
        except data_management.ManagementError as exc:
            derived = {
                "exclusive": [],
                "member_updates": [],
                "retained": [],
                "pending": ["derived_membership_unverified"],
                "reason": str(exc.detail),
            }
        _confine_scope(workspace, source, candidates, derived)
        snapshot.assert_unchanged()
        manifest = _source_manifest(source, candidates, snapshot)
        shared = [
            {
                "kind": "canonical_session",
                "path": session.path,
                "reason": "exact_revision_application_pending",
            },
            {
                "kind": "analysis_log",
                "path": str(config.live_dir / "analysis.jsonl"),
                "reason": "shared_membership_update_pending",
            },
            {
                "kind": "statistics_log",
                "path": str(config.live_dir / "stats.jsonl"),
                "reason": "shared_membership_update_pending",
            },
        ]
        for name in sorted(names):
            shared.extend(
                {
                    "kind": kind,
                    "path": str(workspace / relative / name),
                    "reason": "shared_membership_update_pending",
                }
                for kind, relative in (
                    ("mirror", "captures"),
                    ("viewer", "outputs/LEVI/workbench/views"),
                    ("value", "outputs/LEVI/workbench/recap_values"),
                )
            )
        shared.append(
            {
                "kind": "published_analysis",
                "path": str(workspace / "outputs/LEVI/evaluation-results"),
                "reason": "reference_and_manifest_ownership_verification_pending",
            }
        )
        scope = {
            k: identity[k]
            for k in ("root", "group", "task_folder", "run_id", "session_id")
        }
        source_rows = [
            r for r in manifest if any(Path(r[0]).is_relative_to(p) for p in candidates)
        ]
        return {
            "schema": SCHEMA,
            "identity": scope,
            "ready_for_deletion": False,
            "source_candidates": [str(p) for p in candidates],
            "derived": derived,
            "source_files": [r[0] for r in source_rows if stat.S_ISREG(r[-1])],
            "files": sum(stat.S_ISREG(r[-1]) for r in source_rows),
            "bytes": sum(r[3] for r in source_rows if stat.S_ISREG(r[-1])),
            "retained": retained + shared,
            "blockers": [
                "writer_descendants_not_verified",
                "exclusive_derived_membership_not_implemented",
                "staging_and_recovery_not_implemented",
                "rescan_tombstones_not_implemented",
                *derived["pending"],
            ],
            "plan_fingerprint": data_management.fingerprint(
                {
                    "identity": scope,
                    "session": value,
                    "pointers": pointers,
                    "related": related,
                    "source": manifest,
                    "pinned": snapshot.checkpoint(),
                }
            ),
        }


def assert_current(config, identity, fingerprint):
    """Recheck a planning checkpoint; never authorize or perform application."""
    current = plan(config, identity)
    management._confirm(current["plan_fingerprint"], fingerprint)
    return current
