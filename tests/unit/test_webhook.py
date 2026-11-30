import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from twinci.api.webhook import WebhookPayload, sign, verify_signature

PAYLOADS = Path(__file__).resolve().parents[2] / "fixtures" / "webhook_payloads"


def load(name: str) -> dict:
    return json.loads((PAYLOADS / name).read_text(encoding="utf-8"))


def test_signature_matches_netbox_hmac_sha512_hex():
    body = b'{"event": "updated"}'
    expected = sign(body, "s3cret")
    assert len(expected) == 128
    assert verify_signature(body, expected, "s3cret")
    assert verify_signature(body, expected.upper(), "s3cret")


@pytest.mark.parametrize(
    ("body", "header", "secret"),
    [
        (b"{}", None, "s3cret"),
        (b"{}", "", "s3cret"),
        (b"{}", sign(b"{}", "other"), "s3cret"),
        (b"{ }", sign(b"{}", "s3cret"), "s3cret"),
        (b"{}", sign(b"{}", ""), ""),
    ],
)
def test_signature_rejects_missing_wrong_or_tampered(body, header, secret):
    assert not verify_signature(body, header, secret)


def test_normalizes_default_netbox_body():
    event = WebhookPayload.model_validate(load("ipaddress_updated.json")).to_event()
    assert event.event == "updated"
    assert event.object_type == "ipam.ipaddress"
    assert event.object_id == 17
    assert event.user == "operator"
    assert event.request_id == "6a1f0c52-4c1e-4f7e-9f64-0b7c1d3e2a10"
    assert event.timestamp.utcoffset() is not None


def test_request_object_wins_over_deprecated_top_level_keys():
    data = load("ipaddress_updated.json")
    data["username"] = "stale"
    data["request_id"] = "stale-id"
    event = WebhookPayload.model_validate(data).to_event()
    assert event.user == "operator"
    assert event.request_id == data["request"]["id"]


def test_falls_back_to_top_level_keys_without_request_object():
    data = load("ipaddress_updated.json")
    del data["request"]
    event = WebhookPayload.model_validate(data).to_event()
    assert event.user == "operator"
    assert event.request_id == data["request_id"]


@pytest.mark.parametrize("object_id", [None, "17", 0, True])
def test_missing_or_invalid_object_id_becomes_none(object_id):
    data = load("ipaddress_updated.json")
    data["data"] = None if object_id is None else {"id": object_id}
    assert WebhookPayload.model_validate(data).to_event().object_id is None


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("event", "object_created"),
        ("timestamp", "2026-12-01T03:15:00"),
        ("object_type", None),
    ],
)
def test_rejects_unknown_event_naive_timestamp_or_missing_type(field, value):
    data = load("ipaddress_updated.json")
    data[field] = value
    with pytest.raises(ValidationError):
        WebhookPayload.model_validate(data).to_event()
