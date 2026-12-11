"""Deletion scope invariants on temporary data: nothing outside its own root is listed."""

from pathlib import Path

import pytest
import test_session_deletion_plan

from levi import dataset_management as dm
from levi.live import jsonio, management, session_deletion, session_deletion_members

planned = test_session_deletion_plan.planned
live = test_session_deletion_plan.live
live_http = test_session_deletion_plan.test_live_management.live_http
ENDPOINT = "/api/levi/live/sessions"
HEADERS = {"x-levi-ui-token": "test-mgmt-ui"}


@pytest.mark.parametrize(
    "path,part",
    [
        ("/x/data_robot/a/b", "data_robot"),
        ("/x/data_robot2/a/b", "data_robot2"),
        ("/x/Data_Robot_backup/a", "Data_Robot_backup"),
        ("/x/online_rollout_data/models/m/t", "online_rollout_data"),
        ("/x/online_rollout_data_x/models/m/t", "online_rollout_data_x"),
        ("/x/lab/levi-hub/gold/set", "gold"),
        ("/x/GOLD/set", "GOLD"),
        ("/x/captures/m/t", None),
        ("/x/my_data_robot/m/t", None),
        ("/x/golden/m/t", None),
        ("/x/rollouts_online_rollout_data/m/t", None),
    ],
)
def test_protected_means_a_component_prefix_never_a_substring(path, part):
    assert session_deletion._protected(path) == part


@pytest.mark.parametrize("name", ["data_robot", "data_robot2", "online_rollout_data_x"])
def test_protected_source_root_refuses_the_preview_with_its_reason(
    planned, monkeypatch, name
):
    data, identity, _, _ = planned
    real = Path(data["source"]).name
    monkeypatch.setattr(
        session_deletion,
        "_protected",
        lambda p, _real=session_deletion._protected: _real(str(p).replace(real, name)),
    )
    with pytest.raises(dm.ManagementError, match=name) as raised:
        session_deletion.plan(data["config"], identity)
    assert raised.value.status_code == 409
    assert "never listed for deletion" in str(raised.value.detail)
    assert data["source"].joinpath("demo_0000/metadata.json").exists()


def test_protected_source_root_is_refused_through_the_person_route(
    planned, live_http, monkeypatch
):
    _, identity, _, _ = planned
    monkeypatch.setattr(session_deletion, "_protected", lambda p: "data_robot2")
    response = live_http.post(
        ENDPOINT + "/deletion-plan",
        json={**identity, "delete_data": True},
        headers=HEADERS,
    )
    assert response.status_code == 409 and "data_robot2" in response.json()["detail"]
    # the record-only preview is not a data scope and still works
    legacy = {k: v for k, v in identity.items() if k != "run_id"}
    assert (
        live_http.post(
            ENDPOINT + "/deletion-plan", json=legacy, headers=HEADERS
        ).status_code
        == 200
    )


def test_other_runs_trees_do_not_consume_the_scan_budget_or_the_fingerprint(
    planned, monkeypatch
):
    data, identity, _, _ = planned
    other = data["source"] / "demo_0001"
    other.mkdir()
    jsonio.write(other / "metadata.json", {"eval": {"run_id": "other-run"}})
    for n in range(300):
        (other / f"f{n}.bin").write_bytes(b"x")
    monkeypatch.setattr(session_deletion, "MAX_FILES", 200)
    plan = session_deletion.plan(data["config"], identity)
    assert plan["source_candidates"] == [str(data["source"] / "demo_0000")]
    (other / "f0.bin").write_bytes(b"changed")
    again = session_deletion.plan(data["config"], identity)
    assert again["plan_fingerprint"] == plan["plan_fingerprint"]


def test_run_id_must_be_a_single_path_component(planned):
    _, identity, _, _ = planned
    with pytest.raises(dm.ManagementError):
        session_deletion_members.report_versions(
            None, None, {**identity, "run_id": "../x"}, {}, set(), live_dir=None
        )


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
