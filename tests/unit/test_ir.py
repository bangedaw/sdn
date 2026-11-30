import copy
from ipaddress import IPv4Address

import pytest
from pydantic import ValidationError

from twinci.models.ir import Topology


def test_golden_nodes_and_lookup(topology):
    assert [n.name for n in topology.nodes] == ["r1", "r2", "r3", "r4"]
    assert [n.asn for n in topology.nodes] == [65001, 65002, 65003, 65004]
    assert [n.site for n in topology.nodes] == ["bdg", "jkt", "sby", "bdg"]
    assert topology.node("r1").router_id == IPv4Address("10.255.0.1")
    assert len(topology.sessions_of("r1")) == 2
    with pytest.raises(KeyError):
        topology.node("missing")
    with pytest.raises(KeyError):
        topology.node("r1").interface("missing")


def test_golden_references_and_reciprocal_sessions(topology):
    assert len(topology.links) == 4
    assert len(topology.bgp_sessions) == 8
    endpoint_pairs = set()
    for link in topology.links:
        left = topology.node(link.a.node).interface(link.a.interface).ipv4
        right = topology.node(link.b.node).interface(link.b.interface).ipv4
        assert left.network == right.network
        assert left.network.prefixlen == 31
        assert left.ip != right.ip
        endpoint_pairs.add((link.a.node, left.ip, link.b.node, right.ip))
        endpoint_pairs.add((link.b.node, right.ip, link.a.node, left.ip))
    actual_pairs = set()
    for session in topology.bgp_sessions:
        owner = topology.node(session.node)
        remote = topology.node(session.remote_node)
        assert session.local_asn == owner.asn
        assert session.remote_asn == remote.asn
        assert session.local_ip in {i.ipv4.ip for i in owner.interfaces}
        assert session.remote_ip in {i.ipv4.ip for i in remote.interfaces}
        actual_pairs.add((session.node, session.local_ip, session.remote_node, session.remote_ip))
    assert actual_pairs == endpoint_pairs


def test_order_is_deterministic(golden_data, topology):
    shuffled = copy.deepcopy(golden_data)
    shuffled["nodes"].reverse()
    shuffled["links"].reverse()
    shuffled["bgp_sessions"].reverse()
    for node in shuffled["nodes"]:
        node["interfaces"].reverse()
    for link in shuffled["links"]:
        link["a"], link["b"] = link["b"], link["a"]
    assert Topology.model_validate(shuffled).model_dump_json() == topology.model_dump_json()


@pytest.mark.parametrize("fault", ["interface", "node_ref", "local_asn", "timezone", "schema"])
def test_structural_errors_rejected(golden_data, fault):
    if fault == "interface":
        golden_data["nodes"][0]["interfaces"][0]["name"] = "eth0"
    elif fault == "node_ref":
        golden_data["links"][0]["a"]["node"] = "missing"
    elif fault == "local_asn":
        golden_data["bgp_sessions"][0]["local_asn"] = 65099
    elif fault == "timezone":
        golden_data["fetched_at"] = "2026-11-30T00:00:00"
    else:
        golden_data["schema_version"] = "99.0"
    with pytest.raises(ValidationError):
        Topology.model_validate(golden_data)


def test_routing_faults_survive_ir(golden_data):
    golden_data["nodes"][3]["loopback"] = "10.255.0.2/32"
    golden_data["nodes"][3]["interfaces"][2]["ipv4"] = "10.255.0.2/32"
    golden_data["bgp_sessions"][0]["remote_asn"] = 65099
    topo = Topology.model_validate(golden_data)
    assert topo.node("r4").loopback == topo.node("r2").loopback
    assert topo.bgp_sessions[0].remote_asn == 65099
