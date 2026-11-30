"""P2 file generation tests; no FRR/Containerlab execution or live output fixtures."""

from pathlib import Path

import pytest
import yaml
from jinja2 import DictLoader

from twinci.errors import RenderError
from twinci.models.ir import Topology
from twinci.models.lab import LabBundle
from twinci.synth.naming import InterfaceNameMapper
from twinci.synth.renderer import JinjaLabRenderer

IMAGE = "quay.io/frrouting/frr:10.7.1"  # Synthetic test input, not a registry verification.
GOLDEN = Path(__file__).resolve().parents[2] / "fixtures/golden_lab"


def snapshot(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def test_golden_render_matches_manual_reference(topology, tmp_path):
    bundle = JinjaLabRenderer(IMAGE).render(topology, tmp_path / "lab", "twin-render-unit")
    assert LabBundle.model_validate_json(bundle.model_dump_json()) == bundle
    assert set(snapshot(bundle.root_dir)) == {
        "topology.clab.yml",
        *(
            f"configs/r{i}/{file}"
            for i in range(1, 5)
            for file in ("frr.conf", "daemons", "vtysh.conf")
        ),
    }
    for node, directory in bundle.node_dirs.items():
        for file in ("frr.conf", "daemons", "vtysh.conf"):
            assert (directory / file).read_bytes() == (
                GOLDEN / "configs" / node / file
            ).read_bytes()
    expected = yaml.safe_load((GOLDEN / "topology.clab.yml").read_text(encoding="utf-8"))
    actual = yaml.safe_load(bundle.topology_file.read_text(encoding="utf-8"))
    # Precisely bounded normalization: name, resolved image, and source metadata.
    expected["name"] = bundle.lab_name
    expected["topology"]["defaults"]["image"] = IMAGE
    expected["topology"]["defaults"]["labels"] = {"twinci.source": "rendered"}
    assert actual == expected
    assert all(
        b"\r" not in value and value.endswith(b"\n") for value in snapshot(bundle.root_dir).values()
    )


def test_deterministic_and_does_not_mutate_input(topology, tmp_path):
    topology.nodes.reverse()
    topology.links.reverse()
    topology.bgp_sessions.reverse()
    for node in topology.nodes:
        node.interfaces.reverse()
    before = topology.model_dump_json()
    renderer = JinjaLabRenderer(IMAGE)
    first = renderer.render(topology, tmp_path / "first", "twin-stable")
    second = renderer.render(topology, tmp_path / "second", "twin-stable")
    assert snapshot(first.root_dir) == snapshot(second.root_dir)
    assert topology.model_dump_json() == before


def six_nodes(data):
    for i, peer, local_ip, remote_ip in (
        (5, 2, "10.0.25.1", "10.0.25.0"),
        (6, 5, "10.0.56.1", "10.0.56.0"),
    ):
        new, remote = f"r{i}", f"r{peer}"
        data["nodes"].append(
            dict(
                name=new,
                site="jkt",
                asn=65000 + i,
                loopback=f"10.255.0.{i}/32",
                interfaces=[
                    dict(name="lo", ipv4=f"10.255.0.{i}/32"),
                    dict(name="eth1", ipv4=f"{local_ip}/31"),
                ],
            )
        )
        parent = next(node for node in data["nodes"] if node["name"] == remote)
        interface = "eth3" if peer == 2 else "eth2"
        parent["interfaces"].append(dict(name=interface, ipv4=f"{remote_ip}/31"))
        data["links"].append(
            dict(a=dict(node=remote, interface=interface), b=dict(node=new, interface="eth1"))
        )
        for owner, other, local, target, asn, remote_asn in (
            (new, remote, local_ip, remote_ip, 65000 + i, 65000 + peer),
            (remote, new, remote_ip, local_ip, 65000 + peer, 65000 + i),
        ):
            data["bgp_sessions"].append(
                dict(
                    name=f"{owner}-{other}",
                    node=owner,
                    local_ip=local,
                    remote_ip=target,
                    local_asn=asn,
                    remote_asn=remote_asn,
                    remote_node=other,
                )
            )
    return Topology.model_validate(data)


def test_six_node_topology_and_all_sessions_are_rendered(golden_data, tmp_path):
    candidate = six_nodes(golden_data)
    bundle = JinjaLabRenderer(IMAGE).render(candidate, tmp_path / "six", "twin-six")
    lab = yaml.safe_load(bundle.topology_file.read_text())
    assert set(lab["topology"]["nodes"]) == {f"r{i}" for i in range(1, 7)}
    assert len(lab["topology"]["links"]) == 6
    for node in candidate.nodes:
        text = (bundle.node_dirs[node.name] / "frr.conf").read_text()
        assert f"network {node.loopback}" in text
        for session in candidate.sessions_of(node.name):
            assert f"neighbor {session.remote_ip} remote-as {session.remote_asn}\n" in text
            assert f"neighbor {session.remote_ip} update-source {session.local_ip}\n" in text


def test_candidate_changes_and_faults_are_not_repaired(golden_data, tmp_path):
    golden_data["nodes"][2]["loopback"] = "10.255.3.3/32"
    golden_data["nodes"][2]["interfaces"][2]["ipv4"] = "10.255.3.3/32"
    # Duplicate IP, wrong remote ASN and wrong local session source must survive.
    golden_data["nodes"][3]["loopback"] = "10.255.0.2/32"
    golden_data["nodes"][3]["interfaces"][2]["ipv4"] = "10.255.0.2/32"
    golden_data["bgp_sessions"][0]["remote_asn"] = 65199
    golden_data["bgp_sessions"][0]["local_ip"] = "10.0.99.99"
    for node in golden_data["nodes"]:
        node["default_originate"] = False  # CR16 must reach the validator unchanged.
    bundle = JinjaLabRenderer(IMAGE).render(
        Topology.model_validate(golden_data),
        tmp_path / "faulty",
        "twin-faulty",
    )
    texts = {
        name: (directory / "frr.conf").read_text() for name, directory in bundle.node_dirs.items()
    }
    assert "network 10.255.3.3/32" in texts["r3"]
    assert "network 10.255.0.2/32" in texts["r4"]
    assert "neighbor 10.0.12.1 remote-as 65199" in texts["r1"]
    assert "neighbor 10.0.12.1 update-source 10.0.99.99" in texts["r1"]
    assert all("default-originate" not in text for text in texts.values())


def test_originator_can_move_and_asn_can_change(golden_data, tmp_path):
    golden_data["nodes"][0]["default_originate"] = False
    golden_data["nodes"][2]["default_originate"] = True
    golden_data["nodes"][3]["asn"] = 65104
    for session in golden_data["bgp_sessions"]:
        if session["node"] == "r4":
            session["local_asn"] = 65104
        if session["remote_node"] == "r4":
            session["remote_asn"] = 65104
    bundle = JinjaLabRenderer(IMAGE).render(
        Topology.model_validate(golden_data),
        tmp_path / "changed",
        "twin-changed",
    )
    assert "default-originate" not in (bundle.node_dirs["r1"] / "frr.conf").read_text()
    assert (bundle.node_dirs["r3"] / "frr.conf").read_text().count("default-originate") == 2
    assert "router bgp 65104" in (bundle.node_dirs["r4"] / "frr.conf").read_text()
    assert "neighbor 10.0.14.1 remote-as 65104" in (bundle.node_dirs["r1"] / "frr.conf").read_text()


def test_interface_without_ip_and_topology_without_links(tmp_path, golden_data):
    node = golden_data["nodes"][0]
    node["interfaces"] = [dict(name="lo", ipv4=node["loopback"]), dict(name="eth10")]
    golden_data.update(nodes=[node], links=[], bgp_sessions=[])
    bundle = JinjaLabRenderer(IMAGE).render(
        Topology.model_validate(golden_data),
        tmp_path / "isolated",
        "twin-isolated",
    )
    assert yaml.safe_load(bundle.topology_file.read_text())["topology"]["links"] == []
    assert "interface eth10\n!" in (bundle.node_dirs["r1"] / "frr.conf").read_text()


@pytest.mark.parametrize(
    "name", ["", "eth0", "eth01", "eth-1", "GigabitEthernet0/1", "lo\n", "eth1234567890123"]
)
def test_invalid_interface_names_rejected(name):
    with pytest.raises(RenderError):
        InterfaceNameMapper().validate(name)


def test_identity_interface_mapping_and_loopback_restriction():
    mapper = InterfaceNameMapper()
    mapper.validate("lo")
    assert mapper.to_clab("eth1") == "eth1"
    assert mapper.to_clab("eth10") == "eth10"
    with pytest.raises(RenderError, match="link endpoint"):
        mapper.to_clab("lo")


@pytest.mark.parametrize(
    "image",
    [
        "",
        "quay.io/frrouting/frr",
        "localhost:5000/frr",
        "frr:latest",
        "${FRR_IMAGE}",
        "frr:x\ncommand",
        "frr:foo bar",
        "frr@sha256:abc",
    ],
)
def test_missing_or_unsafe_image_is_rejected(image):
    with pytest.raises(RenderError):
        JinjaLabRenderer(image)


def test_digest_image_is_written_literally(topology, tmp_path):
    image = "quay.io/frrouting/frr@sha256:" + "a" * 64
    bundle = JinjaLabRenderer(image).render(topology, tmp_path / "digest", "twin-digest")
    assert (
        yaml.safe_load(bundle.topology_file.read_text())["topology"]["defaults"]["image"] == image
    )


@pytest.mark.parametrize("exists", ["empty", "nonempty"])
def test_existing_outputs_are_never_overwritten(topology, tmp_path, exists):
    target = tmp_path / "existing"
    target.mkdir()
    if exists == "nonempty":
        (target / "evidence.txt").write_text("preserve me")
    original = snapshot(target)
    with pytest.raises(RenderError):
        JinjaLabRenderer(IMAGE).render(topology, target, "twin-existing")
    assert snapshot(target) == original


@pytest.mark.parametrize("name", ["../outside", "normal", "twin-A", "twin-x\ncommand"])
def test_invalid_lab_name_cannot_create_files(topology, tmp_path, name):
    target = tmp_path / "new"
    with pytest.raises(RenderError):
        JinjaLabRenderer(IMAGE).render(topology, target, name)
    assert not target.exists()


def test_mutated_structurally_invalid_ir_is_rejected(topology, tmp_path):
    topology.nodes[0].name = "../outside"
    target = tmp_path / "invalid"
    with pytest.raises(RenderError):
        JinjaLabRenderer(IMAGE).render(topology, target, "twin-invalid")
    assert not target.exists()


def test_template_error_occurs_before_any_output_is_written(topology, tmp_path):
    renderer = JinjaLabRenderer(IMAGE)
    renderer._env.loader = DictLoader({"topology.clab.yml.j2": "{{ missing_required_variable }}"})
    target = tmp_path / "missing-variable"
    with pytest.raises(RenderError, match="undefined"):
        renderer.render(topology, target, "twin-template")
    assert not target.exists()


def test_io_errors_are_wrapped_and_no_bundle_is_returned(topology, tmp_path, monkeypatch):
    original = Path.open
    target = tmp_path / "broken"

    def denied(path, *args, **kwargs):
        if path.name == "frr.conf" and path.is_relative_to(target):
            raise PermissionError("synthetic write error")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", denied)
    with pytest.raises(RenderError, match="synthetic write error"):
        JinjaLabRenderer(IMAGE).render(topology, target, "twin-broken")
    assert target.exists()  # Partial files remain diagnostic evidence, never an accepted bundle.
