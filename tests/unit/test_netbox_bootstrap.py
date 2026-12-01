import json
from ipaddress import IPv4Interface
from pathlib import Path

import pytest

from twinci.api.webhook import WEBHOOK_OBJECT_TYPES
from twinci.netbox.bootstrap import (
    BootstrapSettings,
    event_rule_data,
    update_env_file,
    webhook_data,
)
from twinci.netbox.golden import asns_of, cable_interface_ids, interface_type
from twinci.netbox.sync import SyncLog, same_members

API = Path(__file__).resolve().parents[2] / "fixtures" / "netbox_api"


def recorded(name: str) -> list[dict]:
    return json.loads((API / f"{name}.json").read_text(encoding="utf-8"))


def test_env_update_replaces_dedupes_and_appends(tmp_path):
    env = tmp_path / ".env"
    env.write_text(
        "# keep me\nWEBHOOK_SECRET=abc\nNETBOX_TOKEN=\nAPI_PORT=8001\nNETBOX_TOKEN=\n",
        encoding="utf-8",
    )
    update_env_file(env, {"NETBOX_TOKEN": "nbt_k.t", "NETBOX_OPERATOR_TOKEN": "nbt_o.p"})
    assert env.read_text(encoding="utf-8").splitlines() == [
        "# keep me",
        "WEBHOOK_SECRET=abc",
        "NETBOX_TOKEN=nbt_k.t",
        "API_PORT=8001",
        "NETBOX_OPERATOR_TOKEN=nbt_o.p",
    ]


def test_env_update_creates_missing_file(tmp_path):
    env = tmp_path / ".env"
    update_env_file(env, {"NETBOX_TOKEN": "nbt_k.t"})
    assert env.read_text(encoding="utf-8") == "NETBOX_TOKEN=nbt_k.t\n"


@pytest.mark.parametrize(
    ("desired", "current", "expected"),
    [
        (["b", "a"], ["a", "b"], True),
        ([3, 2], [2, 3], True),
        (["a"], ["a", "b"], False),
        (["a"], None, False),
        ("a", "a", False),
    ],
)
def test_list_order_is_not_a_change(desired, current, expected):
    assert same_members(desired, current) is expected


def test_sync_log_summary():
    log = SyncLog()
    log.add("created", "x")
    log.add("unchanged", "y")
    assert log.changed() == [("created", "x")]
    assert log.summary() == "created=1, updated=0, deleted=0, unchanged=1"


def test_golden_helpers(topology):
    assert asns_of(topology) == [65001, 65002, 65003, 65004]
    assert interface_type("lo") == "virtual"
    assert interface_type("eth1") == "1000base-t"


def test_cable_terminations_from_recording():
    for cable in recorded("cables"):
        assert len(cable_interface_ids(cable)) == 2


def test_recording_matches_golden_topology(topology):
    devices = {d["id"]: d for d in recorded("devices")}
    assert sorted(d["name"] for d in devices.values()) == [n.name for n in topology.nodes]
    for device in devices.values():
        node = topology.node(device["name"])
        assert device["site"]["slug"] == node.site
        assert device["custom_fields"]["twin_default_originate"] is node.default_originate
        assert [t["slug"] for t in device["tags"]] == ["twin"]
        assert device["status"]["value"] == "active"

    interfaces = {i["id"]: i for i in recorded("interfaces")}
    for ip in recorded("ip_addresses"):
        interface = interfaces[ip["assigned_object_id"]]
        node = topology.node(devices[interface["device"]["id"]]["name"])
        assert node.interface(interface["name"]).ipv4 == IPv4Interface(ip["address"])

    links = {
        frozenset(
            (devices[interfaces[i]["device"]["id"]]["name"], interfaces[i]["name"])
            for i in cable_interface_ids(cable)
        )
        for cable in recorded("cables")
    }
    assert links == {frozenset((link.a.key, link.b.key)) for link in topology.links}

    sessions = {s["name"]: s for s in recorded("bgp_sessions")}
    assert sorted(sessions) == sorted(s.name for s in topology.bgp_sessions)
    for expected in topology.bgp_sessions:
        actual = sessions[expected.name]
        assert actual["device"]["name"] == expected.node
        assert actual["local_as"]["asn"] == expected.local_asn
        assert actual["remote_as"]["asn"] == expected.remote_asn
        assert IPv4Interface(actual["local_address"]["address"]).ip == expected.local_ip
        assert IPv4Interface(actual["remote_address"]["address"]).ip == expected.remote_ip


def test_event_rule_matches_ingress_scope():
    rule = event_rule_data(7)
    assert rule["object_types"] == sorted(WEBHOOK_OBJECT_TYPES)
    assert "extras.journalentry" not in rule["object_types"]
    assert rule["event_types"] == ["object_created", "object_deleted", "object_updated"]
    assert (rule["action_type"], rule["action_object_type"], rule["action_object_id"]) == (
        "webhook",
        "extras.webhook",
        7,
    )


def test_webhook_signs_json_posts():
    hook = webhook_data("http://host.docker.internal:8001/webhook/netbox", "s3cret")
    assert (hook["http_method"], hook["http_content_type"], hook["secret"]) == (
        "POST",
        "application/json",
        "s3cret",
    )
    assert hook["body_template"] == ""


def test_webhook_url_defaults_to_host_gateway_and_api_port():
    settings = BootstrapSettings(_env_file=None, api_port=9001)
    assert settings.resolved_webhook_url() == "http://host.docker.internal:9001/webhook/netbox"
    custom = BootstrapSettings(_env_file=None, webhook_url="http://10.0.0.5:8001/webhook/netbox")
    assert custom.resolved_webhook_url() == "http://10.0.0.5:8001/webhook/netbox"
