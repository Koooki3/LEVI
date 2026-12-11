"""Deletion scope invariants on temporary data: nothing outside its own root is listed."""

from pathlib import Path

import pytest
import test_session_deletion_plan

from levi import dataset_management as dm
from levi.live import management, session_deletion

planned = test_session_deletion_plan.planned
live = test_session_deletion_plan.live
live_http = test_session_deletion_plan.test_live_management.live_http
ENDPOINT = "/api/levi/live/sessions"
HEADERS = {"x-levi-ui-token": "test-mgmt-ui"}


@pytest.mark.parametrize(
    "path,protected",
    [
        ("/x/data_robot/a/b", True),
        ("/x/online_rollout_data/models/m/t", True),
        ("/x/online_rollout_data_v2/models/m/t", True),
        ("/x/lab/levi-hub/gold/set", True),
        ("/x/captures/m/t", False),
    ],
)
def test_source_data_and_gold_trees_are_marked_protected(path, protected):
    assert session_deletion._protected(path) is protected


def test_protected_source_root_adds_a_blocker_and_stays_unconfirmable(
    planned, monkeypatch
):
    data, identity, _, _ = planned
    monkeypatch.setattr(
        session_deletion, "PROTECTED_SOURCE", (Path(data["source"]).name,)
    )
    plan = session_deletion.plan(data["config"], identity)
    assert "source_data_root_protected" in plan["blockers"]
    assert plan["ready_for_deletion"] is False and "confirmation" not in plan


def test_scope_refuses_derived_paths_outside_workspace_or_in_gold(tmp_path):
    workspace = tmp_path / "ws"
    root = tmp_path / "root"
    inside = {"exclusive": [{"path": str(workspace / "outputs/a.json")}]}
    inside["member_updates"] = []
    session_deletion._confine_scope(workspace, root, [], inside)
    for bad in (
        str(tmp_path / "elsewhere/a.json"),
        str(workspace / "outputs/gold/a.json"),
        str(workspace / "outputs/../../elsewhere/a.json"),
        "relative/a.json",
    ):
        for key in ("exclusive", "member_updates"):
            derived = {"exclusive": [], "member_updates": []}
            derived[key] = [{"path": bad}]
            with pytest.raises(dm.ManagementError, match="outside the live workspace"):
                session_deletion._confine_scope(workspace, root, [], derived)


def test_scope_refuses_source_candidates_outside_their_source_folder(tmp_path):
    source = tmp_path / "root/g/t"
    empty = {"exclusive": [], "member_updates": []}
    session_deletion._confine_scope(tmp_path / "ws", source, [source / "demo_0"], empty)
    for bad in (
        tmp_path / "other/g/t/demo_0",
        source / "demo_0/nested",
        source.parent / "t2/demo_0",
    ):
        with pytest.raises(dm.ManagementError, match="outside its session source"):
            session_deletion._confine_scope(tmp_path / "ws", source, [bad], empty)


@pytest.mark.parametrize("token", ["", "not-the-fingerprint", "0" * 64])
def test_source_delete_requires_the_exact_preview_token_and_removes_nothing(
    planned, live_http, token
):
    data, identity, _, _ = planned
    body = {**identity, "delete_data": True}
    plan = live_http.post(
        ENDPOINT + "/deletion-plan", json=body, headers=HEADERS
    ).json()
    assert token != plan["plan_fingerprint"]
    response = live_http.request(
        "DELETE", ENDPOINT, json={**body, "confirmation": token}, headers=HEADERS
    )
    assert response.status_code in {400, 409, 422}
    assert "unavailable" not in str(response.json())
    assert data["source"].joinpath("demo_0000/metadata.json").exists()
    assert not management.removed_sessions(data["config"])
