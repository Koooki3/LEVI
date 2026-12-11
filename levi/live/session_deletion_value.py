"""Bounded, pinned RECAP member verification/filtering; no publication.

The caller proves native/alias ownership via session_deletion_members first.
Returned tables and metadata are private candidate replacements, not a new
version, head switch, deletion permission or authorization to mutate history.
"""

from __future__ import annotations

import copy
import math

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from ..recap import store
from .session_deletion_io import MAX_JSON_BYTES, BudgetExceeded
from .session_deletion_members import _indices, _unknown

MAX_TABLE_ROWS = 100000
MAX_TABLE_BYTES = 32 * 1024 * 1024
MAX_PARQUET_FIELDS = 100000
MAX_ROW_GROUPS = 4096
MAX_METADATA_INTEGER = (1 << 63) - 1


def _decoded_bound(metadata, schema):
    """Conservative output bound for producer-compliant primitive Parquet.

    Uncompressed page bytes are not decoded Arrow bytes. A dictionary string
    may repeat on every row, so charge every row for the complete declared
    uncompressed column pages, plus offsets/validity/alignment. This estimate
    deliberately refuses some otherwise valid files. It is not a native
    allocator/process sandbox for maliciously false metadata.
    """

    def integer(number):
        if type(number) is not int or not 0 <= number <= MAX_METADATA_INTEGER:
            raise _unknown("Value parquet metadata is invalid")
        return number

    groups = integer(metadata.num_row_groups)
    total_rows = integer(metadata.num_rows)
    if integer(metadata.num_columns) != len(schema):
        raise _unknown("Value parquet metadata columns are invalid")
    if groups > MAX_ROW_GROUPS or total_rows > MAX_TABLE_ROWS:
        raise BudgetExceeded(409, "Deletion Value payload budget exceeded")
    size, rows = 0, 0
    for index in range(groups):
        group = metadata.row_group(index)
        count = integer(group.num_rows)
        if integer(group.num_columns) != len(schema):
            raise _unknown("Value parquet metadata is invalid")
        rows += count
        encoded = 0
        decoded = 0
        for column, field in enumerate(schema):
            member = group.column(column)
            declared = integer(member.total_uncompressed_size)
            if integer(member.num_values) != count or count > 0 and declared == 0:
                raise _unknown("Value parquet metadata is invalid")
            encoded += declared
            validity = (count + 7) // 8
            if pa.types.is_string(field.type):
                buffers = count * declared + 4 * (count + 1)
            else:
                buffers = (count * field.type.bit_width + 7) // 8
            decoded += buffers + validity + 128
        size += max(encoded, decoded)
    if rows != total_rows:
        raise _unknown("Value parquet metadata row count is invalid")
    return rows, size


def _table(snapshot, path, schemas):
    # One pinned physical descriptor, shared compressed byte budget and an
    # in-memory Arrow input; the decoder never reopens the requested path.
    raw = snapshot.read(path)
    try:
        parquet = pq.ParquetFile(
            pa.BufferReader(raw),
            thrift_string_size_limit=MAX_JSON_BYTES,
            thrift_container_size_limit=MAX_PARQUET_FIELDS,
        )
        schema = parquet.schema_arrow
        if not any(schema.equals(s, check_metadata=False) for s in schemas):
            raise _unknown("Value parquet schema cannot be verified")
        rows, size = _decoded_bound(parquet.metadata, schema)
        budget = snapshot.budget
        used_rows = getattr(budget, "value_rows", 0) + rows
        used_bytes = getattr(budget, "value_bytes", 0) + size
        if used_rows > MAX_TABLE_ROWS or used_bytes > MAX_TABLE_BYTES:
            raise BudgetExceeded(409, "Deletion Value payload budget exceeded")
        budget.value_rows, budget.value_bytes = used_rows, used_bytes
        table = parquet.read(use_threads=False)
        if table.num_rows != rows:
            raise _unknown("Value parquet row count changed")
        # A defensive postcondition, not the predecode allocation limit.
        if table.nbytes > size:
            raise BudgetExceeded(
                409, "Deletion Value payload exceeded its declared budget"
            )
        return table
    except (pa.ArrowException, OSError, ValueError) as exc:
        raise _unknown("Value parquet payload is invalid") from exc


def _pairs(table):
    episodes = table["episode_index"].to_pylist()
    frames = table["frame_index"].to_pylist()
    if any(type(n) is not int or n < 0 for n in episodes + frames):
        raise _unknown("Value parquet row identity is missing")
    pairs = list(zip(episodes, frames, strict=True))
    if len(pairs) != len(set(pairs)):
        raise _unknown("Value parquet frame identity is duplicated")
    return set(pairs)


def _mapping(value, known, removed):
    if value is None:
        return {}
    if not isinstance(value, dict) or any(
        not isinstance(k, str)
        or not k.isdecimal()
        or str(int(k)) != k
        or int(k) not in known
        for k in value
    ):
        raise _unknown("Value metadata contains unknown episode identities")
    return {k: copy.deepcopy(v) for k, v in value.items() if int(k) not in removed}


def _numeric(table, *, value_only, aggregate):
    # Value-only production writes NaN placeholders for quantities that need
    # outcomes/rewards; the value and timestamps remain finite. Null is not a
    # NaN placeholder. Labelled production requires every float to be finite.
    placeholders = (
        {"advantage_continuous", "return", "value_next", "reward_sum", "reward_sum_raw"}
        if aggregate
        else {"value_next", "return", "reward_sum", "advantage"}
    )
    for field in table.schema:
        if not pa.types.is_floating(field.type):
            continue
        column = table[field.name]
        if column.null_count:
            raise _unknown("Value payload numeric field is missing")
        numbers = column.to_numpy()
        valid = (
            np.isnan(numbers)
            if value_only and field.name in placeholders
            else np.isfinite(numbers)
        )
        if not np.all(valid):
            raise _unknown("Value payload contains invalid numeric fields")
    if aggregate:
        rewards = table["num_valid_rewards"].to_pylist()
        if any(type(n) is not int or n < 0 or value_only and n != 0 for n in rewards):
            raise _unknown("Value reward counts are invalid")


def _same_columns(episode, aggregate):
    names = {
        "value": "value_current",
        "value_next": "value_next",
        "return": "return",
        "advantage": "advantage_continuous",
        "reward_sum": "reward_sum",
    }
    episode = episode.sort_by([("frame_index", "ascending")])
    aggregate = aggregate.sort_by([("frame_index", "ascending")])
    for name, other in names.items():
        expected = episode[name].to_numpy()
        actual = aggregate[other].cast(episode[name].type).to_numpy()
        if not np.array_equal(expected, actual, equal_nan=True):
            raise _unknown("Value shared table differs from its episode payload")
    if "advantage" in aggregate.column_names:
        if episode["positive"].to_pylist() != aggregate["advantage"].to_pylist():
            raise _unknown("Value labels differ between shared and episode tables")
    elif episode["positive"].null_count != episode.num_rows:
        raise _unknown("Value-only shared table would hide episode labels")


def filter_members(snapshot, folder, *, dataset, dataset_name, selected, known_indices):
    """Verify all payloads and produce exact remaining members in memory.

    dataset is the proven catalog namespace; dataset_name is the capture name
    recorded by the real Value request, not a guessed viewer alias. Publication
    must still replace every history version and update its authenticated refs.
    """
    folder = snapshot._path(folder)
    known, removed = _indices(list(known_indices)), _indices(list(selected))
    if (
        not removed
        or not removed <= known
        or not isinstance(dataset_name, str)
        or not dataset_name
    ):
        raise _unknown()
    result = snapshot.json(folder / "result.json", optional=True)
    legacy = snapshot.json(folder / "revision.json", optional=True)
    if (result is None) == (legacy is None):
        raise _unknown("Value publication format is ambiguous")
    record = result if result is not None else legacy
    schema = store.RESULT_SCHEMA if result is not None else store.SCHEMA
    if (
        not isinstance(record, dict)
        or record.get("schema") != schema
        or record.get("dataset") != dataset
    ):
        raise _unknown("Value publication dataset changed")
    if result is not None:
        if (
            record.get("version") != folder.name
            or record.get("model") != folder.parent.parent.name
        ):
            raise _unknown("Value publication model/version changed")
    elif record.get("revision_id") != folder.name:
        raise _unknown("Value publication revision changed")
    indices = _indices(record.get("episode_indices"))
    if (
        not indices <= known
        or type(record.get("episodes")) is not int
        or record["episodes"] != len(indices)
    ):
        raise _unknown("Value publication contains unknown members")
    summary = snapshot.json(folder / "summary.json")
    if (
        not isinstance(summary, dict)
        or not isinstance(summary.get("episodes"), dict)
        or set(summary["episodes"]) != {str(i) for i in indices}
    ):
        raise _unknown("Value summary membership changed")
    expected_files = {
        "result.json" if result is not None else "revision.json",
        "summary.json",
        "advantages.parquet",
    } | {f"episode-{i:06d}.parquet" for i in indices}
    if set(snapshot.listdir(folder)) - {store.RETIRED} != expected_files:
        raise _unknown("Value version directory has unknown members")
    aggregate = _table(
        snapshot,
        folder / "advantages.parquet",
        [
            store.RLINF_SCHEMA,
            store.RLINF_SCHEMA.remove(store.RLINF_SCHEMA.get_field_index("advantage")),
        ],
    )
    dataset_type = record.get("dataset_type")
    if not isinstance(dataset_type, str) or dataset_type not in {
        "sft",
        "rollout",
        "value_only",
    }:
        raise _unknown("Value result type cannot be verified")
    value_only = dataset_type == "value_only"
    if ("advantage" not in aggregate.column_names) != value_only:
        raise _unknown("Value result type and label schema disagree")
    if "labels" in record and (
        type(record["labels"]) is not bool or record["labels"] != (not value_only)
    ):
        raise _unknown("Value result type and label metadata disagree")
    _numeric(aggregate, value_only=value_only, aggregate=True)
    aggregate_pairs = _pairs(aggregate)
    if set(aggregate["dataset_name"].to_pylist()) - {dataset_name}:
        raise _unknown("Value shared table belongs to another capture")
    tables, expected_pairs = {}, set()
    for index in sorted(indices):
        table = _table(
            snapshot, folder / f"episode-{index:06d}.parquet", [store.EPISODE_SCHEMA]
        )
        _numeric(table, value_only=value_only, aggregate=False)
        pairs = _pairs(table)
        if any(ep != index for ep, _ in pairs):
            raise _unknown("Value episode parquet belongs to another episode")
        row = summary["episodes"][str(index)]
        if (
            not isinstance(row, dict)
            or type(row.get("frames")) is not int
            or row["frames"] != table.num_rows
        ):
            raise _unknown("Value summary frame count differs from its payload")
        fraction = row.get("positive_fraction")
        if fraction is not None and (
            type(fraction) not in (int, float)
            or not math.isfinite(fraction)
            or not 0 <= fraction <= 1
        ):
            raise _unknown("Value summary fraction is invalid")
        labels = table["positive"].to_pylist()
        if any(label is None for label in labels) and not all(
            label is None for label in labels
        ):
            raise _unknown("Value episode labels mix missing and known values")
        labelled = not value_only
        if labelled and any(label is None for label in labels):
            raise _unknown("Labelled Value table has missing labels")
        expected_fraction = (
            (sum(bool(label) for label in labels) / len(labels) if labels else 0.0)
            if labelled
            else None
        )
        if (
            (fraction is None) != (expected_fraction is None)
            or fraction is not None
            and not math.isclose(
                fraction, expected_fraction, rel_tol=1e-12, abs_tol=1e-12
            )
        ):
            raise _unknown("Value summary labels differ from its actual frames")
        part = aggregate.filter(pc.equal(aggregate["episode_index"], index))
        if _pairs(part) != pairs:
            raise _unknown("Value shared table frame coverage differs from its episode")
        _same_columns(table, part)
        expected_pairs.update(pairs)
        if index not in removed:
            tables[index] = table
    if (
        type(record.get("frames")) is not int
        or aggregate_pairs != expected_pairs
        or record.get("frames")
        != sum(r["frames"] for r in summary["episodes"].values())
    ):
        raise _unknown("Value aggregate membership/frame count is inconsistent")
    remaining = indices - removed
    filtered = aggregate.filter(
        pc.is_in(aggregate["episode_index"], pa.array(sorted(remaining), pa.int64()))
    )
    next_summary = copy.deepcopy(summary)
    next_summary["episodes"] = {
        k: copy.deepcopy(v)
        for k, v in summary["episodes"].items()
        if int(k) in remaining
    }
    next_record = copy.deepcopy(record)
    for output in (next_record, next_summary):
        for key in ("outcomes", "skipped_episodes"):
            if key in output:
                output[key] = _mapping(output[key], known, removed)
    next_record.update(
        episode_indices=sorted(remaining),
        episodes=len(remaining),
        frames=sum(r["frames"] for r in next_summary["episodes"].values()),
        positive_fraction=store._positive_fraction(next_summary["episodes"]),
    )
    if "static_filter" in next_record:
        next_record["static_filter"] = store._merged_filter(
            next_record["static_filter"], next_summary["episodes"]
        )
    if "merged_from" in next_record:
        if not isinstance(next_record["merged_from"], list):
            raise _unknown("Value computation provenance is invalid")
        filtered_sources, covered = [], set()
        for source in next_record["merged_from"]:
            if (
                not isinstance(source, dict)
                or not _indices(source.get("episodes")) <= indices
            ):
                raise _unknown("Value computation provenance has unknown members")
            source_indices = set(source["episodes"])
            if covered & source_indices:
                raise _unknown("Value computation provenance repeats episode members")
            covered.update(source_indices)
            kept = sorted(source_indices - removed)
            if kept:
                filtered_sources.append({**source, "episodes": kept})
        if covered != indices:
            raise _unknown("Value computation provenance omits episode members")
        next_record["merged_from"] = filtered_sources
    # Historical requests, job records, pointers and previous-version refs need
    # publication-specific review; they are never silently rewritten here.
    snapshot.assert_unchanged()
    return {
        "record": next_record,
        "summary": next_summary,
        "advantages": filtered,
        "episode_tables": tables,
        "remove_indices": sorted(indices & removed),
        "retain_indices": sorted(remaining),
        "publication_ready": False,
        "pending": [
            "version_history_and_head_update",
            "job_plan_request_membership",
            "native_session_transaction",
        ],
    }
