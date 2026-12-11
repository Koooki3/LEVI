"""Saved reviews are bounded data, never an execution or arbitrary-file API."""

import copy
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from levi.marvel0 import reset_harness_api as api
from levi.marvel0 import reset_harness_review as review
from levi.marvel0.reset_harness import HarnessError

BASE = "/api/levi/marvel0/reset-harness/reviews"
SAMPLE = (
    Path(__file__).parents[2]
    / "src/components/marvel0/__tests__/reset-harness-review.sample.json"
)


@pytest.fixture
def document():
    return json.loads(SAMPLE.read_text())


@pytest.fixture
def store(tmp_path):
    return review.ReviewStore(tmp_path / "harness")


def publish(store, document):
    path = store.harness_root / "reviews" / document["review_id"] / "review.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document))
    return path


@pytest.fixture
def client(store, monkeypatch):
    monkeypatch.setattr(
        api, "manager", lambda: SimpleNamespace(root=store.harness_root)
    )
    app = FastAPI()
    app.include_router(api.router)
    with TestClient(app) as served:
        yield served


def test_empty_read_creates_nothing(store, client):
    assert client.get(BASE).json() == {
        "schema": "levi.reset_harness.reviews.v1",
        "reviews": [],
        "issues": [],
    }
    assert not store.harness_root.exists()


def test_get_and_catalog_only_return_saved_offline_data(store, client, document):
    path = publish(store, document)
    before = path.read_bytes()
    assert client.get(BASE).json()["reviews"] == [document]
    assert client.get(f"{BASE}/{document['review_id']}").json() == document
    assert path.read_bytes() == before
    assert client.post(BASE, json={"path": "/etc/passwd"}).status_code == 405
    assert client.get(f"{BASE}/missing").status_code == 404


@pytest.mark.parametrize(
    "change",
    [
        lambda d: d.update(physical_execution=True),
        lambda d: d.update(physical_execution=0),
        lambda d: d.update(execution_mode="live"),
        lambda d: d.update(path="/etc/passwd"),
        lambda d: d.update(created_at="2026-11-16T01:00:00+01:00"),
        lambda d: d["recorded"].update(frames=399),
        lambda d: d["recorded"].update(frames=True),
        lambda d: d["recorded"]["episodes"][0]["breakpoints"][0].update(frame=401),
        lambda d: d["recorded"]["episodes"][0]["clock_gaps"][0].update(
            delta_ms=float("nan")
        ),
        lambda d: d["recorded"]["episodes"][0].update(source_hashes=[]),
        lambda d: d["contract"].update(
            source="fixture", production_contract_used=False
        ),
        lambda d: d["contract"].update(production_contract_used=False),
        lambda d: d["contract"]["checks"][0].update(status="unknown"),
        lambda d: d["policy_calls"].update(total_elapsed_ms=float("inf")),
        lambda d: d["policy_calls"].update(count=2**53),
        lambda d: d.update(limits=[]),
    ],
)
def test_rejects_unsupported_or_malformed_claims(store, document, change):
    change(document)
    publish(store, document)
    with pytest.raises(HarnessError, match="invalid_review"):
        store.get(document["review_id"])
    assert store.catalog()["reviews"] == []
    assert store.catalog()["issues"] == [
        {"review_id": document["review_id"], "code": "invalid_review"}
    ]


def test_unknown_fixture_is_readable_without_production_pass(store, document):
    document["contract"].update(
        source="fixture", production_contract_used=False, status="unknown"
    )
    document["contract"]["checks"][0]["status"] = "unknown"
    publish(store, document)
    assert store.get(document["review_id"])["contract"]["status"] == "unknown"


def test_corrupt_entry_does_not_hide_good_record(store, document):
    publish(store, document)
    bad = copy.deepcopy(document)
    bad["review_id"] = "bad"
    path = publish(store, bad)
    path.write_text('{"schema":1,"schema":2}')
    result = store.catalog()
    assert result["reviews"] == [document]
    assert result["issues"] == [{"review_id": "bad", "code": "invalid_review"}]


@pytest.mark.parametrize(
    "review_id", ["../outside", "/etc/passwd", ".", "a/b", "a%2fb", "a" * 81]
)
def test_ids_cannot_be_paths(store, review_id):
    with pytest.raises(HarnessError, match="invalid_review_id"):
        store.get(review_id)


@pytest.mark.parametrize("level", ["harness", "reviews", "directory", "file"])
def test_symlinks_rejected_at_every_untrusted_level(store, document, tmp_path, level):
    path = publish(store, document)
    selected = {
        "harness": store.harness_root,
        "reviews": path.parent.parent,
        "directory": path.parent,
        "file": path,
    }[level]
    moved = tmp_path / "outside"
    selected.rename(moved)
    selected.symlink_to(moved, target_is_directory=level != "file")
    with pytest.raises(HarnessError, match="invalid_review"):
        store.get(document["review_id"])


def test_file_type_size_and_identity_are_checked(store, document):
    path = publish(store, document)
    path.write_bytes(b" " * (review.MAX_REVIEW_BYTES + 1))
    with pytest.raises(HarnessError, match="invalid_review"):
        store.get(document["review_id"])
    path.unlink()
    os.mkfifo(path)
    with pytest.raises(HarnessError, match="invalid_review"):
        store.get(document["review_id"])
    path.unlink()
    wrong = copy.deepcopy(document)
    wrong["review_id"] = "wrong"
    path.write_text(json.dumps(wrong))
    with pytest.raises(HarnessError, match="invalid_review"):
        store.get(document["review_id"])


def test_names_that_are_not_review_ids_do_not_use_up_the_entry_limit(
    store, document, monkeypatch
):
    publish(store, document)
    reviews = store.harness_root / "reviews"
    for number in range(5):
        (reviews / f"not a review {number}").mkdir()
    monkeypatch.setattr(review, "MAX_REVIEWS", 1)
    assert [item["review_id"] for item in store.catalog()["reviews"]] == [
        document["review_id"]
    ]


def test_catalog_has_entry_and_byte_limits(store, document, monkeypatch):
    publish(store, document)
    monkeypatch.setattr(review, "MAX_CATALOG_BYTES", 1)
    assert store.catalog()["reviews"] == []
    monkeypatch.setattr(review, "MAX_REVIEWS", 0)
    with pytest.raises(HarnessError, match="review_store_limit"):
        store.catalog()
