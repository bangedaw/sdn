"""Static consistency of hand-written lab references; no FRR execution is claimed."""

import re
from pathlib import Path

import pytest
import yaml

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"


@pytest.mark.parametrize(
    "fixture,names", [("golden", {"r1", "r2", "r3", "r4"}), ("smoke", {"r1", "r2"})]
)
def test_manual_wiring_matches_ir(topology, fixture, names):
    lab = yaml.safe_load((FIXTURES / f"{fixture}_lab/topology.clab.yml").read_text())
    assert lab["name"] == f"twin-{fixture}"
    defaults = lab["topology"]["defaults"]
    assert defaults["kind"] == "linux"
    assert defaults["image"] == "${FRR_IMAGE}"
    assert defaults["sysctls"]["net.ipv4.ip_forward"] == "1"
    assert defaults["sysctls"]["net.ipv4.conf.all.rp_filter"] == "0"
    assert set(lab["topology"]["nodes"]) == names
    expected = {
        (f"{link.a.node}:{link.a.interface}", f"{link.b.node}:{link.b.interface}")
        for link in topology.links
        if link.a.node in names and link.b.node in names
    }
    actual = {tuple(link["endpoints"]) for link in lab["topology"]["links"]}
    assert actual == expected
    assert len(actual) == len(lab["topology"]["links"])


@pytest.mark.parametrize("fixture", ["golden", "smoke"])
def test_mounts_and_daemons_are_self_contained(fixture):
    root = FIXTURES / f"{fixture}_lab"
    lab = yaml.safe_load((root / "topology.clab.yml").read_text())
    assert lab["topology"]["defaults"]["labels"]["twinci.fixture"] == fixture
    for name, node in lab["topology"]["nodes"].items():
        assert node["labels"]["twinci.node"] == name
        mounts = {}
        for bind in node["binds"]:
            source, destination, mode = bind.split(":")
            assert mode == "ro"
            path = (root / source).resolve()
            assert path.is_relative_to(root.resolve())
            assert path.is_file()
            assert b"\r" not in path.read_bytes(), "FRR/shell inputs must use LF"
            assert destination not in mounts
            mounts[destination] = path
        assert set(mounts) == {"/etc/frr/frr.conf", "/etc/frr/daemons", "/etc/frr/vtysh.conf"}
        daemons = mounts["/etc/frr/daemons"].read_text().splitlines()
        assert "bgpd=yes" in daemons
        assert "zebra=yes" in daemons
        assert "vtysh_enable=yes" in daemons
        assert (
            mounts["/etc/frr/vtysh.conf"].read_text().strip() == "service integrated-vtysh-config"
        )


@pytest.mark.parametrize("fixture", ["golden", "smoke"])
def test_manual_router_configuration_matches_candidate(topology, fixture):
    root = FIXTURES / f"{fixture}_lab"
    lab = yaml.safe_load((root / "topology.clab.yml").read_text())
    names = set(lab["topology"]["nodes"])
    wired = {endpoint for link in lab["topology"]["links"] for endpoint in link["endpoints"]}
    for name in names:
        node = topology.node(name)
        text = (root / f"configs/{name}/frr.conf").read_text()
        assert re.findall(r"^hostname (\S+)$", text, re.M) == [name]
        assert re.findall(r"^router bgp (\d+)$", text, re.M) == [str(node.asn)]
        assert re.findall(r"^ bgp router-id (\S+)$", text, re.M) == [str(node.router_id)]
        assert " no bgp ebgp-requires-policy\n" in text
        # A management default route must not be mistaken for a BGP default.
        assert "redistribute" not in text
        assert "ip route " not in text
        assert re.findall(r"^  network (\S+)$", text, re.M) == [str(node.loopback)]
        interfaces = dict(re.findall(r"^interface (\S+)\n ip address (\S+)\n!", text, re.M))
        assert interfaces == {
            interface.name: str(interface.ipv4)
            for interface in node.interfaces
            if interface.name == "lo" or f"{name}:{interface.name}" in wired
        }
        sessions = [s for s in topology.sessions_of(name) if s.remote_node in names]
        neighbors = re.findall(r"^ neighbor (\S+) remote-as (\d+)$", text, re.M)
        assert sorted(neighbors) == sorted((str(s.remote_ip), str(s.remote_asn)) for s in sessions)
        sources = re.findall(r"^ neighbor (\S+) update-source (\S+)$", text, re.M)
        assert sorted(sources) == sorted((str(s.remote_ip), str(s.local_ip)) for s in sessions)
        active = re.findall(r"^  neighbor (\S+) activate$", text, re.M)
        assert sorted(active) == sorted(str(s.remote_ip) for s in sessions)
        defaults = re.findall(r"^  neighbor (\S+) default-originate$", text, re.M)
        assert sorted(defaults) == (sorted(active) if node.default_originate else [])
