import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from twinci.api.app import create_app
from twinci.api.queue import JobQueue
from twinci.api.webhook import SIGNATURE_HEADER, sign
from twinci.config import Settings
from twinci.errors import ConfigurationError

ROOT = Path(__file__).resolve().parents[2]
PAYLOADS = ROOT / "fixtures" / "webhook_payloads"
SECRET = "unit-test-secret"


def body(name: str) -> bytes:
    return (PAYLOADS / name).read_bytes()


def headers(raw: bytes, secret: str = SECRET) -> dict[str, str]:
    return {SIGNATURE_HEADER: sign(raw, secret), "Content-Type": "application/json"}


@pytest.fixture
def settings():
    return Settings(
        _env_file=None,
        webhook_secret=SECRET,
        validation_expectations_file=ROOT / "fixtures" / "golden_expectations.json",
    )


@pytest.fixture
def queue():
    return JobQueue(3)


@pytest.fixture
def client(settings, queue):
    with TestClient(create_app(settings, queue)) as client:
        yield client


def test_app_requires_webhook_secret():
    with pytest.raises(ConfigurationError):
        create_app(Settings(_env_file=None, webhook_secret=None))


def test_valid_event_is_accepted(client, queue):
    raw = body("ipaddress_updated.json")
    response = client.post("/webhook/netbox", content=raw, headers=headers(raw))
    assert response.status_code == 202
    payload = response.json()
    assert payload["accepted"] is True
    assert payload["coalesced"] is False
    run = queue.get(payload["run_id"])
    assert run.trigger[0].request_id == "ab5afe6e-cda9-40f4-a277-7af03af320b6"
    assert run.expectations.profile_id == "twin-default-required"


def test_second_object_of_same_change_is_coalesced(client):
    first_raw = body("ipaddress_updated.json")
    second_raw = body("bgpsession_updated.json")
    first = client.post("/webhook/netbox", content=first_raw, headers=headers(first_raw)).json()
    second = client.post("/webhook/netbox", content=second_raw, headers=headers(second_raw)).json()
    assert second["coalesced"] is True
    assert second["run_id"] == first["run_id"]
    assert client.get("/health").json() == {"status": "ok", "queue_depth": 1}


@pytest.mark.parametrize(
    "signature",
    [None, "", "deadbeef", sign(b"something else", SECRET), sign(b"x", "wrong")],
)
def test_bad_signature_is_unauthorized(client, queue, signature):
    raw = body("ipaddress_updated.json")
    sent = {} if signature is None else {SIGNATURE_HEADER: signature}
    response = client.post("/webhook/netbox", content=raw, headers=sent)
    assert response.status_code == 401
    assert queue.depth == 0


def test_pipeline_user_is_ignored(client, queue):
    raw = body("device_updated_by_twin_ci.json")
    response = client.post("/webhook/netbox", content=raw, headers=headers(raw))
    assert response.status_code == 200
    assert response.json() == {"accepted": False, "reason": "ignored_user"}
    assert queue.depth == 0


def test_out_of_scope_object_is_ignored(client, queue):
    raw = body("site_created.json")
    response = client.post("/webhook/netbox", content=raw, headers=headers(raw))
    assert response.status_code == 200
    assert response.json() == {"accepted": False, "reason": "out_of_scope"}
    assert queue.depth == 0


def test_signed_but_malformed_payload_is_unprocessable(client, queue):
    data = json.loads(body("ipaddress_updated.json"))
    data["event"] = "object_created"
    raw = json.dumps(data).encode()
    response = client.post("/webhook/netbox", content=raw, headers=headers(raw))
    assert response.status_code == 422
    assert queue.depth == 0


def test_broken_expectations_file_is_service_unavailable(settings, tmp_path):
    broken = tmp_path / "expectations.json"
    broken.write_text("{}", encoding="utf-8")
    settings.validation_expectations_file = broken
    with TestClient(create_app(settings, JobQueue(3))) as client:
        raw = body("ipaddress_updated.json")
        response = client.post("/webhook/netbox", content=raw, headers=headers(raw))
    assert response.status_code == 503


def test_manual_run_with_experiment_context(client):
    response = client.post(
        "/runs",
        json={
            "reason": "manual",
            "context": {
                "correlation_id": "exp-cr07-1",
                "scenario_id": "CR07",
                "repetition": 1,
                "expected_verdict": "FAIL",
            },
        },
    )
    assert response.status_code == 202
    run = client.get(f"/runs/{response.json()['run_id']}").json()
    assert run["trigger_reason"] == "manual"
    assert run["context"]["scenario_id"] == "CR07"
    assert run["expectations"]["require_default_route"] is True
    assert run["status"] == "queued"


def test_manual_run_rejects_empty_reason(client):
    assert client.post("/runs", json={"reason": ""}).status_code == 422


def test_list_runs_filters_and_requires_aware_time(client):
    client.post("/runs", json={"reason": "manual"})
    assert len(client.get("/runs").json()) == 1
    assert client.get("/runs", params={"triggered_after": "2999-01-01T00:00:00Z"}).json() == []
    assert client.get("/runs", params={"triggered_after": "2026-12-01T00:00:00"}).status_code == 422


def test_unknown_run_is_not_found(client):
    assert client.get("/runs/nope").status_code == 404


@pytest.mark.parametrize(
    ("name", "event", "object_type"),
    [
        ("interface_created.json", "created", "dcim.interface"),
        ("interface_deleted.json", "deleted", "dcim.interface"),
        ("bgpsession_updated.json", "updated", "netbox_bgp.bgpsession"),
    ],
)
def test_recorded_operator_changes_are_accepted(client, queue, name, event, object_type):
    raw = body(name)
    response = client.post("/webhook/netbox", content=raw, headers=headers(raw))
    assert response.status_code == 202
    trigger = queue.get(response.json()["run_id"]).trigger[0]
    assert (trigger.event, trigger.object_type, trigger.user) == (event, object_type, "operator")
    assert trigger.object_id == json.loads(raw)["data"]["id"]
