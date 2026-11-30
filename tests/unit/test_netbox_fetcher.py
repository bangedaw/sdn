import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from twinci.errors import DataContractError
from twinci.models.ir import Topology
from twinci.netbox.fetcher import NetBoxTopologyFetcher

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"
FETCHED_AT = datetime(2026, 11, 30, tzinfo=UTC)


class RecordedNetBox:
    def __init__(self) -> None:
        self.data = {
            name: json.loads((FIXTURES / "netbox_api" / f"{name}.json").read_text("utf-8"))
            for name in ("devices", "interfaces", "ip_addresses", "cables", "bgp_sessions")
        }
        self.calls: list[tuple[str, object]] = []

    def devices(self, tag: str) -> list[dict]:
        self.calls.append(("devices", tag))
        return [d for d in self.data["devices"] if tag in {t["slug"] for t in d["tags"]}]

    def interfaces(self, device_ids: list[int]) -> list[dict]:
        return self._scoped("interfaces", device_ids, lambda i: i["device"]["id"])

    def ip_addresses(self, device_ids: list[int]) -> list[dict]:
        owners = {i["id"]: i["device"]["id"] for i in self.data["interfaces"]}
        return self._scoped(
            "ip_addresses", device_ids, lambda ip: owners.get(ip["assigned_object_id"])
        )

    def cables(self, device_ids: list[int]) -> list[dict]:
        owners = {i["id"]: i["device"]["id"] for i in self.data["interfaces"]}

        def touches(cable: dict) -> set:
            return {
                owners.get(t["object_id"])
                for side in ("a_terminations", "b_terminations")
                for t in cable[side]
            }

        self.calls.append(("cables", device_ids))
        return [c for c in self.data["cables"] if touches(c) & set(device_ids)]

    def bgp_sessions(self, device_ids: list[int]) -> list[dict]:
        return self._scoped("bgp_sessions", device_ids, lambda s: (s["device"] or {}).get("id"))

    def _scoped(self, name: str, device_ids: list[int], owner) -> list[dict]:
        self.calls.append((name, device_ids))
        return [item for item in self.data[name] if owner(item) in set(device_ids)]

    def device(self, name: str) -> dict:
        return next(d for d in self.data["devices"] if d["name"] == name)

    def interface(self, device: str, name: str) -> dict:
        return next(
            i
            for i in self.data["interfaces"]
            if i["device"]["name"] == device and i["name"] == name
        )

    def ip_on(self, device: str, interface: str) -> dict:
        target = self.interface(device, interface)["id"]
        return next(ip for ip in self.data["ip_addresses"] if ip["assigned_object_id"] == target)

    def session(self, name: str) -> dict:
        return next(s for s in self.data["bgp_sessions"] if s["name"] == name)


@pytest.fixture
def netbox():
    return RecordedNetBox()


def fetch(netbox: RecordedNetBox) -> Topology:
    return NetBoxTopologyFetcher(netbox, "twin", now=lambda: FETCHED_AT).fetch()


def test_recorded_netbox_yields_golden_ir(netbox, topology):
    assert fetch(netbox) == topology


def test_fetch_is_deterministic_when_api_order_changes(netbox, topology):
    for items in netbox.data.values():
        items.reverse()
    assert fetch(netbox).model_dump_json() == topology.model_dump_json()


def test_scope_and_device_ids_are_passed_through(netbox):
    fetch(netbox)
    assert netbox.calls[0] == ("devices", "twin")
    ids = sorted(d["id"] for d in netbox.data["devices"])
    assert all(args == ids for name, args in netbox.calls[1:])


def test_wrong_remote_asn_reaches_the_twin(netbox):
    session = netbox.session("r1-r2")
    session["remote_as"] = {**session["remote_as"], "asn": 65099}
    topo = fetch(netbox)
    assert next(s for s in topo.bgp_sessions if s.name == "r1-r2").remote_asn == 65099


def test_duplicate_ip_reaches_the_twin_and_remote_node_follows_fk(netbox):
    duplicate = netbox.ip_on("r1", "eth1")["address"]
    netbox.ip_on("r2", "eth2")["address"] = duplicate
    topo = fetch(netbox)
    assert topo.node("r2").interface("eth2").ipv4 == topo.node("r1").interface("eth1").ipv4
    assert next(s for s in topo.bgp_sessions if s.name == "r1-r2").remote_node == "r2"


def test_default_originate_comes_from_custom_field(netbox):
    netbox.device("r1")["custom_fields"]["twin_default_originate"] = None
    netbox.device("r3")["custom_fields"]["twin_default_originate"] = True
    topo = fetch(netbox)
    assert [n.name for n in topo.nodes if n.default_originate] == ["r3"]


def test_inactive_sessions_are_ignored(netbox):
    netbox.session("r1-r2")["status"] = {"value": "offline", "label": "Offline"}
    names = [s.name for s in fetch(netbox).bgp_sessions]
    assert "r1-r2" not in names
    assert len(names) == 7


def test_unnamed_session_gets_stable_name(netbox):
    netbox.session("r1-r2")["name"] = None
    assert "r1-10.0.12.1" in [s.name for s in fetch(netbox).bgp_sessions]


def test_out_of_scope_ipv6_and_unassigned_addresses_are_ignored(netbox, topology):
    lo = netbox.interface("r1", "lo")["id"]
    netbox.data["ip_addresses"] += [
        {
            "id": 900,
            "address": "2001:db8::1/128",
            "family": {"value": 6},
            "assigned_object_type": "dcim.interface",
            "assigned_object_id": lo,
        },
        {
            "id": 901,
            "address": "192.0.2.1/32",
            "family": {"value": 4},
            "assigned_object_type": None,
            "assigned_object_id": None,
        },
    ]
    assert fetch(netbox) == topology


def contract_error(netbox: RecordedNetBox, match: str) -> None:
    with pytest.raises(DataContractError, match=match):
        fetch(netbox)


def test_rejects_non_contract_interface_name(netbox):
    netbox.interface("r2", "eth2")["name"] = "GigabitEthernet0/1"
    contract_error(netbox, "device r2 violates C1")


def test_rejects_eth0(netbox):
    netbox.interface("r2", "eth2")["name"] = "eth0"
    contract_error(netbox, "device r2 violates C1")


def test_rejects_inconsistent_local_as(netbox):
    session = netbox.session("r3-r4")
    session["local_as"] = {**session["local_as"], "asn": 65033}
    contract_error(netbox, r"device r3 needs exactly one local ASN.*65003, 65033")


def test_rejects_device_without_session(netbox):
    netbox.data["bgp_sessions"] = [
        s for s in netbox.data["bgp_sessions"] if s["device"]["name"] != "r4"
    ]
    contract_error(netbox, "device r4 needs exactly one local ASN, found no active BGP session")


def test_rejects_missing_loopback_address(netbox):
    lo = netbox.interface("r1", "lo")["id"]
    netbox.data["ip_addresses"] = [
        ip for ip in netbox.data["ip_addresses"] if ip["assigned_object_id"] != lo
    ]
    contract_error(netbox, "device r1 needs interface lo")


def test_rejects_loopback_that_is_not_host_route(netbox):
    netbox.ip_on("r1", "lo")["address"] = "10.255.0.1/24"
    contract_error(netbox, "device r1 violates C1")


def test_rejects_two_ipv4_on_one_interface(netbox):
    extra = dict(netbox.ip_on("r1", "eth1"), id=902, address="10.0.12.4/31")
    netbox.data["ip_addresses"].append(extra)
    contract_error(netbox, r"r1:eth1 has 2 IPv4 addresses")


def test_rejects_cable_leaving_the_scope(netbox):
    r4 = netbox.device("r4")
    r4["tags"] = []
    contract_error(netbox, "connects outside the twin scope")


def test_rejects_wrong_role_or_platform(netbox):
    netbox.device("r2")["platform"] = {"slug": "eos"}
    contract_error(netbox, "device r2 must have role router and platform frr")


def test_rejects_empty_scope(netbox):
    netbox.data["devices"] = []
    contract_error(netbox, "no active device tagged 'twin'")


def test_malformed_payload_is_a_contract_error(netbox):
    del netbox.session("r1-r2")["local_address"]
    contract_error(netbox, "unexpected NetBox payload")
