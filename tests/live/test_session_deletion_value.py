"""True store.publish outputs, only private temporary data and in-memory filtering."""

import hashlib
import json

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from levi.dataset_management import ManagementError
from levi.live import session_deletion_value as value
from levi.live.session_deletion_io import Snapshot
from levi.recap import store


def columns(n, *, value_only=False):
    frame = np.arange(n)
    blank = np.full(n, np.nan)
    return {
        "frame_index": frame,
        "timestamp": frame / 10,
        "value": -0.5 + frame / 100,
        "value_next": blank if value_only else np.zeros(n),
        "return": blank if value_only else -np.arange(n, 0, -1),
        "advantage": blank if value_only else np.where(frame % 2 == 0, 0.03, -0.01),
        "reward_sum": blank if value_only else -np.ones(n),
        "reward_sum_raw": blank if value_only else -np.ones(n),
        "num_valid_rewards": np.zeros(n, dtype=np.int64)
        if value_only
        else np.ones(n, dtype=np.int64),
        "positive": None if value_only else frame % 2 == 0,
        "episode_frames": n + 1,
    }


@pytest.fixture
def published(tmp_path, monkeypatch):
    root = tmp_path / "values"
    monkeypatch.setattr(store, "root", lambda name: root)
    monkeypatch.setattr(store.links, "source_name", lambda name: name)

    def publish(*, layout="models", value_only=False):
        record = store.publish(
            "ds",
            {
                0: columns(3, value_only=value_only),
                1: columns(2, value_only=value_only),
            },
            {
                "checkpoint": {"name": "r1"},
                "dataset_type": "value_only" if value_only else "rollout",
                "outcomes": {} if value_only else {"0": "success", "1": "failure"},
                "skipped_episodes": {"2": "fake skipped"},
                "static_filter": {"mode": "auto", "applied": True},
            },
            dataset_name="capture-name",
            layout=layout,
        )
        folder = (
            root / "models/r1/v" / record["version"]
            if layout == "models"
            else root / "revisions" / record["revision_id"]
        )
        return root, folder, record

    return publish


def filtered(root, folder, selected=(0,), *, snapshot=None, **kwargs):
    return value.filter_members(
        snapshot or Snapshot([root]),
        folder,
        dataset="ds",
        dataset_name="capture-name",
        selected=list(selected),
        known_indices=[0, 1, 2],
        **kwargs,
    )


def test_verified_mixed_value_removes_only_selected_members_without_writing(published):
    root, folder, _ = published()
    before = {
        str(p): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in root.rglob("*")
        if p.is_file()
    }
    result = filtered(root, folder)
    assert result["retain_indices"] == [1] and result["remove_indices"] == [0]
    assert set(result["episode_tables"]) == {1}
    assert result["advantages"]["episode_index"].to_pylist() == [1, 1]
    assert set(result["summary"]["episodes"]) == {"1"}
    assert result["record"]["episode_indices"] == [1]
    assert (
        result["record"]["frames"] == 2 and result["record"]["positive_fraction"] == 0.5
    )
    assert result["record"]["outcomes"] == {"1": "failure"}
    assert result["record"]["skipped_episodes"] == {"2": "fake skipped"}
    assert result["record"]["static_filter"]["frames"] == 3
    assert result["publication_ready"] is False and result["pending"]
    after = {
        str(p): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in root.rglob("*")
        if p.is_file()
    }
    assert after == before


@pytest.mark.parametrize("layout", ["models", "revisions"])
def test_all_selected_produces_empty_members_not_an_empty_library_delete(
    published, layout
):
    root, folder, _ = published(layout=layout)
    result = filtered(root, folder, selected=(0, 1, 2))
    assert result["advantages"].num_rows == 0 and result["episode_tables"] == {}
    assert result["record"]["frames"] == 0 and result["record"]["episodes"] == 0
    assert result["record"]["skipped_episodes"] == {}
    assert folder.is_dir()


def test_value_only_nan_placeholders_do_not_invent_labels(published):
    root, folder, _ = published(value_only=True)
    result = filtered(root, folder)
    assert "advantage" not in result["advantages"].column_names
    assert result["record"]["positive_fraction"] is None


@pytest.mark.parametrize(
    "change",
    [
        "foreign_dataset",
        "foreign_index",
        "duplicate_frame",
        "missing_frame",
        "wrong_value",
        "wrong_schema",
        "broken_parquet",
    ],
)
def test_unproven_shared_payload_is_rejected(published, change):
    root, folder, _ = published()
    path = folder / "advantages.parquet"
    table = pq.read_table(path)
    if change == "broken_parquet":
        path.write_bytes(b"not a parquet file")
    else:
        if change == "foreign_dataset":
            table = table.set_column(
                table.schema.get_field_index("dataset_name"),
                "dataset_name",
                pa.array(["foreign"] * table.num_rows),
            )
        elif change == "foreign_index":
            table = table.set_column(
                0, "episode_index", pa.array([9] * table.num_rows, pa.int64())
            )
        elif change == "duplicate_frame":
            table = pa.concat_tables([table, table.slice(0, 1)])
        elif change == "missing_frame":
            table = table.slice(1)
        elif change == "wrong_value":
            table = table.set_column(
                table.schema.get_field_index("value_current"),
                "value_current",
                pa.array([-0.9] * table.num_rows),
            )
        else:
            table = table.drop(["frame_index"])
        pq.write_table(table, path)
    with pytest.raises(ManagementError):
        filtered(root, folder)


@pytest.mark.parametrize(
    "change",
    ["wrong_episode", "unknown_file", "wrong_summary", "symlink", "foreign_metadata"],
)
def test_unproven_episode_or_publication_rejected(published, change):
    root, folder, record = published()
    path = folder / "episode-000000.parquet"
    if change == "wrong_episode":
        table = pq.read_table(path)
        pq.write_table(
            table.set_column(
                0, "episode_index", pa.array([1] * table.num_rows, pa.int64())
            ),
            path,
        )
    elif change == "unknown_file":
        (folder / "new-part.parquet").write_bytes(b"unknown")
    elif change == "wrong_summary":
        summary = json.loads((folder / "summary.json").read_text())
        summary["episodes"]["0"]["frames"] = 73
        (folder / "summary.json").write_text(json.dumps(summary))
    elif change == "symlink":
        path.unlink()
        path.symlink_to(folder / "episode-000001.parquet")
    else:
        record["dataset"] = "foreign"
        (folder / "result.json").write_text(json.dumps(record))
    with pytest.raises(ManagementError):
        filtered(root, folder)


@pytest.mark.parametrize("budget", ["rows", "bytes", "compressed"])
def test_payload_budgets_reject_before_arrow_read(published, monkeypatch, budget):
    root, folder, _ = published()
    if budget == "compressed":
        from levi.live import session_deletion_io

        monkeypatch.setattr(session_deletion_io, "MAX_JSON_BYTES", 1)
    else:
        monkeypatch.setattr(
            value, "MAX_TABLE_ROWS" if budget == "rows" else "MAX_TABLE_BYTES", 1
        )

    def unexpected(*args, **kwargs):
        pytest.fail("table decode must not start beyond budget")

    monkeypatch.setattr(value.pq.ParquetFile, "read", unexpected)
    with pytest.raises(ManagementError, match="budget"):
        filtered(root, folder)


def test_payload_rows_charged_across_shared_request_snapshots(published, monkeypatch):
    root, folder, _ = published()
    snap = Snapshot([root])
    filtered(root, folder, snapshot=snap)
    assert snap.budget.value_rows == 10
    monkeypatch.setattr(value, "MAX_TABLE_ROWS", 14)
    with pytest.raises(ManagementError, match="budget"):
        filtered(root, folder, snapshot=Snapshot([root], budget=snap.budget))


def test_same_snapshot_generation_rebind_rejected_after_decode(published, monkeypatch):
    root, folder, _ = published()
    actual = value._table
    calls = []

    def changed(*args, **kwargs):
        table = actual(*args, **kwargs)
        if not calls:
            path = folder / "summary.json"
            path.rename(folder / "old-summary.json")
            path.write_text("{}")
        calls.append(True)
        return table

    monkeypatch.setattr(value, "_table", changed)
    with pytest.raises(ManagementError):
        filtered(root, folder)


def test_summary_fraction_must_match_actual_frame_labels(published):
    root, folder, _ = published()
    path = folder / "summary.json"
    summary = json.loads(path.read_text())
    summary["episodes"]["1"]["positive_fraction"] = 1.0
    path.write_text(json.dumps(summary))
    with pytest.raises(ManagementError, match="actual frames"):
        filtered(root, folder)


@pytest.mark.parametrize("change", ["omitted", "repeated", "foreign"])
def test_computation_provenance_exact_member_coverage(published, change):
    root, folder, record = published()
    rows = record["merged_from"]
    if change == "omitted":
        rows[0]["episodes"] = [0]
    elif change == "repeated":
        rows.append(rows[0].copy())
    else:
        rows[0]["episodes"] = [0, 9]
    (folder / "result.json").write_text(json.dumps(record))
    with pytest.raises(ManagementError, match="provenance"):
        filtered(root, folder)


def test_dictionary_expansion_is_rejected_before_complete_decode(tmp_path, monkeypatch):
    path = tmp_path / "advantages.parquet"
    count = 100
    table = pa.table(
        {
            field.name: pa.array(["x" * 1000] * count, field.type)
            if pa.types.is_string(field.type)
            else pa.array([False] * count, field.type)
            if pa.types.is_boolean(field.type)
            else pa.array([0] * count, field.type)
            for field in store.RLINF_SCHEMA
        },
        schema=store.RLINF_SCHEMA,
    )
    pq.write_table(table, path, use_dictionary=True)
    metadata = pq.ParquetFile(path).metadata
    encoded = sum(
        metadata.row_group(i).total_byte_size for i in range(metadata.num_row_groups)
    )
    assert table.nbytes > encoded
    monkeypatch.setattr(value, "MAX_TABLE_BYTES", encoded + 1)
    calls = []
    original = value.pq.ParquetFile.read

    def tracked(*args, **kwargs):
        calls.append(True)
        return original(*args, **kwargs)

    monkeypatch.setattr(value.pq.ParquetFile, "read", tracked)
    with pytest.raises(ManagementError, match="budget"):
        value._table(Snapshot([tmp_path]), path, [store.RLINF_SCHEMA])
    assert not calls


def test_row_group_bound_covers_real_publisher_decoded_buffers(published):
    root, folder, _ = published()
    for path in folder.glob("*.parquet"):
        parquet = pq.ParquetFile(path)
        rows, bound = value._decoded_bound(parquet.metadata, parquet.schema_arrow)
        table = parquet.read(use_threads=False)
        assert rows == table.num_rows and bound >= table.nbytes
    assert filtered(root, folder)["publication_ready"] is False


@pytest.mark.parametrize(
    "change",
    [
        "negative",
        "zero_size",
        "too_large",
        "row_mismatch",
        "column_mismatch",
        "values_mismatch",
    ],
)
def test_invalid_metadata_cannot_lower_predecode_bound(published, change):
    from types import SimpleNamespace

    _root, folder, _ = published()
    path = folder / "advantages.parquet"
    parquet = pq.ParquetFile(path)
    metadata = parquet.metadata
    group = metadata.row_group(0)
    columns = [
        SimpleNamespace(
            total_uncompressed_size=group.column(i).total_uncompressed_size,
            num_values=group.column(i).num_values,
        )
        for i in range(group.num_columns)
    ]
    count, column_count = group.num_rows, group.num_columns
    total = metadata.num_rows
    if change == "negative":
        columns[0].total_uncompressed_size = -1
    elif change == "zero_size":
        columns[0].total_uncompressed_size = 0
    elif change == "too_large":
        columns[0].total_uncompressed_size = 1 << 64
    elif change == "row_mismatch":
        total = 0
    elif change == "column_mismatch":
        column_count = 0
    else:
        columns[0].num_values = 0
    proxy = SimpleNamespace(
        num_row_groups=1,
        num_rows=total,
        num_columns=group.num_columns,
        row_group=lambda n: SimpleNamespace(
            num_rows=count, num_columns=column_count, column=lambda n: columns[n]
        ),
    )
    with pytest.raises(ManagementError):
        value._decoded_bound(proxy, parquet.schema_arrow)


@pytest.mark.parametrize(
    "column,shared",
    [
        ("timestamp", None),
        ("value", "value_current"),
        ("value_next", "value_next"),
        ("return", "return"),
        ("advantage", "advantage_continuous"),
        ("reward_sum", "reward_sum"),
    ],
)
@pytest.mark.parametrize("bad", [float("inf"), float("nan"), None])
def test_labelled_same_direction_numeric_corruption_is_rejected(
    published, column, shared, bad
):
    root, folder, _ = published()
    members = [(folder / "episode-000001.parquet", column)]
    if shared:
        members.append((folder / "advantages.parquet", shared))
    for path, name in members:
        table = pq.read_table(path)
        numbers = table[name].to_pylist()
        for row, index in enumerate(table["episode_index"].to_pylist()):
            if index == 1:
                numbers[row] = bad
        pq.write_table(
            table.set_column(
                table.schema.get_field_index(name),
                name,
                pa.array(numbers, table[name].type),
            ),
            path,
        )
    with pytest.raises(ManagementError, match="numeric"):
        filtered(root, folder)


@pytest.mark.parametrize("bad", [float("inf"), float("nan"), None])
def test_labelled_shared_raw_reward_must_be_finite(published, bad):
    root, folder, _ = published()
    path = folder / "advantages.parquet"
    table = pq.read_table(path)
    name = "reward_sum_raw"
    pq.write_table(
        table.set_column(
            table.schema.get_field_index(name),
            name,
            pa.array([bad] * table.num_rows, table[name].type),
        ),
        path,
    )
    with pytest.raises(ManagementError, match="numeric"):
        filtered(root, folder)


@pytest.mark.parametrize("layout", ["models", "revisions"])
def test_real_value_only_publisher_schema_preserves_only_known_nan_placeholders(
    published, layout
):
    root, folder, _ = published(layout=layout, value_only=True)
    result = filtered(root, folder)
    episode, aggregate = result["episode_tables"][1], result["advantages"]
    for name in ("value_next", "return", "reward_sum", "advantage"):
        assert episode[name].null_count == 0 and np.all(
            np.isnan(episode[name].to_numpy())
        )
    for name in (
        "value_next",
        "return",
        "reward_sum",
        "reward_sum_raw",
        "advantage_continuous",
    ):
        assert aggregate[name].null_count == 0 and np.all(
            np.isnan(aggregate[name].to_numpy())
        )
    assert np.all(np.isfinite(episode["timestamp"].to_numpy()))
    assert np.all(np.isfinite(episode["value"].to_numpy()))
    assert aggregate["num_valid_rewards"].to_pylist() == [0, 0]
    assert episode["positive"].to_pylist() == [None, None]
    assert "advantage" not in aggregate.column_names


@pytest.mark.parametrize(
    "name,bad",
    [
        ("return", float("inf")),
        ("return", None),
        ("return", 0.0),
        ("timestamp", float("nan")),
        ("value", float("nan")),
    ],
)
def test_value_only_does_not_allow_other_invalid_numbers(published, name, bad):
    root, folder, _ = published(value_only=True)
    path = folder / "episode-000001.parquet"
    table = pq.read_table(path)
    pq.write_table(
        table.set_column(
            table.schema.get_field_index(name),
            name,
            pa.array([bad] * table.num_rows, table[name].type),
        ),
        path,
    )
    with pytest.raises(ManagementError, match="numeric"):
        filtered(root, folder)


@pytest.mark.parametrize("value_only", [False, True])
def test_result_type_must_match_actual_label_schema(published, value_only):
    root, folder, record = published(value_only=value_only)
    record["dataset_type"] = "rollout" if value_only else "value_only"
    (folder / "result.json").write_text(json.dumps(record))
    with pytest.raises(ManagementError, match="schema disagree"):
        filtered(root, folder)


@pytest.mark.parametrize("dataset_type", [None, [], {}, "unknown"])
def test_unknown_result_type_is_rejected_without_inference(published, dataset_type):
    root, folder, record = published()
    record["dataset_type"] = dataset_type
    (folder / "result.json").write_text(json.dumps(record))
    with pytest.raises(ManagementError, match="type cannot be verified"):
        filtered(root, folder)
