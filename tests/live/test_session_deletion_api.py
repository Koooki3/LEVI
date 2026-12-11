"""Human routes are exercised with temporary state and a synthetic UI credential."""

import pytest
import test_live_management
import test_session_deletion_plan

from levi.live import management

planned = test_session_deletion_plan.planned
live = test_live_management.live
live_http = test_live_management.live_http
ENDPOINT = "/api/levi/live/sessions"
HEADERS = {"x-levi-ui-token": "test-mgmt-ui"}


def test_data_preview_keeps_complete_scope_and_never_grants_confirmation(
    planned, live_http
):
    data, identity, _, _ = planned
    body = {**identity, "delete_data": True}
    assert live_http.post(ENDPOINT + "/deletion-plan", json=body).status_code == 401
    assert (
        live_http.post(
            ENDPOINT + "/deletion-plan",
            json=body,
            headers={**HEADERS, "authorization": "Bearer fake-agent"},
        ).status_code
        == 403
    )
    response = live_http.post(ENDPOINT + "/deletion-plan", json=body, headers=HEADERS)
    assert response.status_code == 200
    plan = response.json()
    assert plan["identity"] == identity and plan["ready_for_deletion"] is False
    assert "confirmation" not in plan and plan["source_files"]
    rejected = live_http.request(
        "DELETE",
        ENDPOINT,
        json={**body, "confirmation": plan["plan_fingerprint"]},
        headers=HEADERS,
    )
    assert rejected.status_code == 409 and "incomplete" in rejected.json()["detail"]
    assert data["source"].joinpath("demo_0000/metadata.json").exists()
    assert not management.removed_sessions(data["config"])


@pytest.mark.parametrize(
    "change", ["no_run", "no_session", "unknown_field", "bad_flag", "foreign_run"]
)
def test_source_request_schema_or_identity_cannot_be_weakened(
    planned, live_http, change
):
    data, identity, _, _ = planned
    body = {**identity, "delete_data": True}
    if change == "no_run":
        body.pop("run_id")
    elif change == "no_session":
        body.pop("session_id")
    elif change == "unknown_field":
        body["skip_writer_proof"] = True
    elif change == "bad_flag":
        body["delete_data"] = "true"
    else:
        body["run_id"] = "foreign"
    response = live_http.post(ENDPOINT + "/deletion-plan", json=body, headers=HEADERS)
    assert response.status_code in {409, 422}
    assert data["source"].joinpath("demo_0000/metadata.json").exists()


def test_source_outdated_preview_rejected_and_old_record_only_contract_preserved(
    planned, live_http
):
    data, identity, _, _ = planned
    body = {**identity, "delete_data": True}
    plan = live_http.post(
        ENDPOINT + "/deletion-plan", json=body, headers=HEADERS
    ).json()
    data["source"].joinpath("demo_0000/new.file").write_text("new")
    response = live_http.request(
        "DELETE",
        ENDPOINT,
        json={**body, "confirmation": plan["plan_fingerprint"]},
        headers=HEADERS,
    )
    assert response.status_code == 409 and "changed" in response.json()["detail"]
    assert not management.removed_sessions(data["config"])
    legacy = {k: v for k, v in identity.items() if k != "run_id"}
    plan = live_http.post(
        ENDPOINT + "/deletion-plan", json=legacy, headers=HEADERS
    ).json()
    assert "confirmation" in plan and plan["source_retained"] is True
    response = live_http.request(
        "DELETE",
        ENDPOINT,
        json={**legacy, "confirmation": plan["confirmation"]},
        headers=HEADERS,
    )
    assert response.status_code == 200 and response.json()["deleted"]
    assert data["source"].joinpath("demo_0000/new.file").read_text() == "new"


def test_optional_exact_run_protects_record_only_from_same_session_rebind(
    planned, live_http
):
    data, identity, _, _ = planned
    body = {**identity, "run_id": "foreign", "delete_data": False}
    response = live_http.post(ENDPOINT + "/deletion-plan", json=body, headers=HEADERS)
    assert response.status_code == 409
    assert not management.removed_sessions(data["config"])
