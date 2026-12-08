"""M1-M3: recorded FRR output for the parsers, a fake probe for checks and convergence."""

import subprocess
from datetime import UTC, datetime
from ipaddress import IPv4Address, IPv4Network
from pathlib import Path

import pytest

from twinci.errors import ProbeError
from twinci.models.lab import LabHandle
from twinci.models.probe import BgpPeerState, PingResult, RouteEntry
from twinci.models.report import ConvergenceResult, Status
from twinci.validation.checks import (
    BgpEstablishedCheck,
    DefaultRouteCheck,
    ExpectedPrefixesCheck,
    ReachabilityCheck,
    default_checks,
)
from twinci.validation.probe import FrrProbe, parse_bgp_summary, parse_ping, parse_routes
from twinci.validation.runner import ValidationRunner

RECORDED = Path(__file__).resolve().parents[2] / "fixtures/frr_outputs"
DEFAULT = IPv4Network("0.0.0.0/0")
CONVERGED = ConvergenceResult(converged=True, timed_out=False, duration_s=1)


def recorded(name):
    return (RECORDED / name).read_text(encoding="utf-8")


class FakeProbe:
    """A healthy twin: everything follows the IR unless a test changes it."""

    def __init__(self, topo):
        self.peers = {
            node.name: [
                BgpPeerState(peer_ip=s.remote_ip, remote_asn=s.remote_asn, state="Established")
                for s in topo.sessions_of(node.name)
            ]
            for node in topo.nodes
        }
        self.tables = {
            node.name: [
                RouteEntry(prefix=other.loopback.network, protocol="bgp", selected=True)
                for other in topo.nodes
                if other is not node
            ]
            + [RouteEntry(prefix=DEFAULT, protocol="bgp", selected=True)]
            for node in topo.nodes
        }
        self.lost = set()
        self.pings = []

    def bgp_peers(self, node):
        return self.peers[node]

    def routes(self, node):
        return self.tables[node]

    def ping(self, node, dst, src=None, count=3):
        self.pings.append((node, dst, src, count))
        received = count - 1 if (node, str(dst)) in self.lost else count
        return PingResult(src_node=node, dst=dst, sent=count, received=received)

    def drop(self, node, prefix, protocol="bgp"):
        self.tables[node] = [
            r
            for r in self.tables[node]
            if not (r.prefix == IPv4Network(prefix) and r.protocol == protocol)
        ]


@pytest.fixture
def probe(topology):
    return FakeProbe(topology)


def failures(results):
    return [(r.node, r.target) for r in results if r.status == Status.FAIL]


# M1: parsers against real FRR 10.7.1 output


def test_golden_summary_matches_the_ir(topology):
    for node in topology.nodes:
        peers = parse_bgp_summary(recorded(f"golden/{node.name}_bgp_summary.json"))
        expected = {(s.remote_ip, s.remote_asn) for s in topology.sessions_of(node.name)}
        assert {(p.peer_ip, p.remote_asn) for p in peers} == expected
        assert {p.state for p in peers} == {"Established"}
        assert all(p.prefixes_received > 0 for p in peers)


def test_wrong_asn_summary_is_not_established():
    peers = {p.peer_ip: p for p in parse_bgp_summary(recorded("wrong_asn/r1_bgp_summary.json"))}
    broken = peers[IPv4Address("10.0.12.1")]
    assert broken.remote_asn == 65099 and broken.state != "Established"
    assert peers[IPv4Address("10.0.14.1")].state == "Established"


def test_golden_routes_select_the_bgp_default():
    routes = parse_routes(recorded("golden/r2_ip_route.json"))
    defaults = {(r.protocol, r.selected) for r in routes if r.prefix == DEFAULT}
    assert defaults == {("bgp", True)}
    loopbacks = {
        str(r.prefix) for r in routes if r.protocol == "bgp" and r.selected and r.prefix != DEFAULT
    }
    assert loopbacks == {"10.255.0.1/32", "10.255.0.3/32", "10.255.0.4/32"}


def test_recorded_golden_output_passes_every_routing_check(topology, expectations):
    class Recorded(FakeProbe):
        def bgp_peers(self, node):
            return parse_bgp_summary(recorded(f"golden/{node}_bgp_summary.json"))

        def routes(self, node):
            return parse_routes(recorded(f"golden/{node}_ip_route.json"))

    report = ValidationRunner().validate(topology, Recorded(topology), CONVERGED, expectations)
    assert report.verdict == Status.PASS


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (recorded("golden/r2_ping_10.255.0.4.txt"), (3, 3)),
        (recorded("golden/r2_ping_10.9.9.9.txt"), (3, 0)),
        ("3 packets transmitted, 2 received, 33% packet loss, time 2003ms", (3, 2)),
        ("ping: bad address", None),
    ],
)
def test_parse_ping(text, expected):
    assert parse_ping(text) == expected


@pytest.mark.parametrize("text", ["", "% Command incomplete", "[]", '{"ipv4Unicast": 5}'])
def test_bad_summary_is_probe_error(text):
    with pytest.raises(ProbeError):
        parse_bgp_summary(text)


@pytest.mark.parametrize(
    "text", ["", "[]", '{"10.0.0.0/8": [{}]}', '{"x": [{"protocol": "bgp"}]}', '{"0.0.0.0/0": 1}']
)
def test_bad_routes_is_probe_error(text):
    with pytest.raises(ProbeError):
        parse_routes(text)


def test_router_without_neighbors_has_no_peers():
    assert parse_bgp_summary("{}") == []


# M1: probe process handling


def frr(stdout="", stderr="", returncode=0, error=None):
    calls = []

    def run(argv, **kwargs):
        calls.append((argv, kwargs))
        if error is not None:
            raise error
        return subprocess.CompletedProcess(argv, returncode, stdout, stderr)

    handle = LabHandle(
        lab_name="twin-unit",
        topology_file=Path("topology.clab.yml"),
        containers={"r1": "name-from-inspect"},
        deployed_at=datetime(2026, 12, 1, tzinfo=UTC),
    )
    return FrrProbe(handle, runner=run), calls


def test_probe_uses_inspected_container_and_bounded_call():
    probe, calls = frr("{}")
    probe.bgp_peers("r1")
    argv, kwargs = calls[0]
    assert argv == ["docker", "exec", "name-from-inspect", "vtysh", "-c", "show bgp summary json"]
    assert kwargs["timeout"] > 0 and not kwargs.get("shell")


def test_ping_uses_loopback_source():
    probe, calls = frr("3 packets transmitted, 3 packets received, 0% packet loss")
    result = probe.ping("r1", IPv4Address("10.255.0.2"), IPv4Address("10.255.0.1"))
    assert result.loss_pct == 0
    assert calls[0][0][3:] == "ping -c 3 -W 2 -I 10.255.0.1 10.255.0.2".split()


@pytest.mark.parametrize(
    "output",
    [
        {"stdout": "3 packets transmitted, 0 packets received, 100% packet loss"},
        {"stderr": "ping: sendto: Network unreachable"},
    ],
)
def test_lost_ping_is_a_result_not_an_error(output):
    probe, _ = frr(returncode=1, **output)
    assert probe.ping("r1", IPv4Address("10.255.0.2")).loss_pct == 100


@pytest.mark.parametrize(
    "output",
    [
        {"stderr": "No such container", "returncode": 1},
        {"error": subprocess.TimeoutExpired("docker", 1)},
        {"error": FileNotFoundError("docker")},
    ],
)
def test_broken_probe_is_probe_error(output):
    probe, _ = frr(**output)
    with pytest.raises(ProbeError):
        probe.routes("r1")
    with pytest.raises(ProbeError):
        probe.ping("r1", IPv4Address("10.255.0.2"))


def test_unknown_node_is_probe_error():
    probe, calls = frr()
    with pytest.raises(ProbeError, match="r9"):
        probe.routes("r9")
    assert not calls


# M2: checks


def test_healthy_twin_passes_all_checks(topology, probe, expectations):
    report = ValidationRunner().validate(topology, probe, CONVERGED, expectations)
    assert report.verdict == Status.PASS
    assert {c.check_id for c in report.checks} == {
        "bgp_established",
        "expected_prefixes",
        "default_route",
        "reachability",
    }


@pytest.mark.parametrize("fault", ["missing", "idle", "other_asn"])
def test_bgp_established_fails(topology, probe, expectations, fault):
    peer = probe.peers["r1"][0]
    if fault == "missing":
        probe.peers["r1"].remove(peer)
    elif fault == "idle":
        peer.state = "Idle"
    else:
        peer.remote_asn = 65099
    results = BgpEstablishedCheck().run(topology, probe, expectations)
    assert len(results) == 8
    assert failures(results) == [("r1", f"r1-r2 ({peer.peer_ip})")]


def test_expected_prefixes_fails_without_route(topology, probe, expectations):
    probe.drop("r3", "10.255.0.1/32")
    results = ExpectedPrefixesCheck().run(topology, probe, expectations)
    assert len(results) == 12
    assert failures(results) == [("r3", "10.255.0.1/32 (r1)")]


def test_duplicate_loopback_is_detected(topology, probe, expectations):
    # CR18: on r2 the prefix of r4 is its own connected address.
    r4 = topology.node("r4")
    r4.loopback = topology.node("r2").loopback
    probe.drop("r2", "10.255.0.4/32")
    probe.tables["r2"].append(
        RouteEntry(prefix=r4.loopback.network, protocol="connected", selected=True)
    )
    results = ExpectedPrefixesCheck().run(topology, probe, expectations)
    assert ("r2", "10.255.0.2/32 (r4)") in failures(results)


def test_default_route_selected_by_bgp_passes(topology, probe, expectations):
    probe.tables["r2"] = [RouteEntry(prefix=DEFAULT, protocol="bgp", selected=True)]
    assert failures(DefaultRouteCheck().run(topology, probe, expectations)) == []


def test_management_default_alone_fails(topology, probe, expectations):
    probe.drop("r3", "0.0.0.0/0")
    probe.tables["r3"].append(RouteEntry(prefix=DEFAULT, protocol="kernel", selected=True))
    results = DefaultRouteCheck().run(topology, probe, expectations)
    assert failures(results) == [("r3", "0.0.0.0/0")]


@pytest.mark.parametrize("winner", ["kernel", "static"])
def test_bgp_default_behind_another_protocol_fails(topology, probe, expectations, winner):
    probe.drop("r3", "0.0.0.0/0")
    probe.tables["r3"] += [
        RouteEntry(prefix=DEFAULT, protocol=winner, selected=True),
        RouteEntry(prefix=DEFAULT, protocol="bgp", selected=False),
    ]
    results = DefaultRouteCheck().run(topology, probe, expectations)
    assert failures(results) == [("r3", "0.0.0.0/0")]


def test_no_originator_still_checks_every_node(topology, probe, expectations):
    topology.node("r1").default_originate = False
    for node in topology.nodes:
        probe.drop(node.name, "0.0.0.0/0")
    results = DefaultRouteCheck().run(topology, probe, expectations)
    assert {node for node, _ in failures(results)} == {"*", "r1", "r2", "r3", "r4"}


def test_default_route_not_required_is_an_explicit_pass(topology, probe, expectations):
    expectations.require_default_route = False
    (result,) = DefaultRouteCheck().run(topology, probe, expectations)
    assert result.status == Status.PASS and result.detail == "not required by profile"


def test_reachability_pings_only_between_sites(topology, probe, expectations):
    results = ReachabilityCheck(ping_count=2).run(topology, probe, expectations)
    assert len(results) == 10  # 12 ordered pairs minus r1/r4, both in bdg.
    assert failures(results) == []
    assert ("r1", IPv4Address("10.255.0.2"), IPv4Address("10.255.0.1"), 2) in probe.pings
    assert not any(n == "r1" and str(dst) == "10.255.0.4" for n, dst, _, _ in probe.pings)


def test_any_packet_loss_fails(topology, probe, expectations):
    probe.lost.add(("r2", "10.255.0.3"))
    results = ReachabilityCheck().run(topology, probe, expectations)
    assert failures(results) == [("r2", "10.255.0.3 (r3)")]


def test_one_failed_check_makes_the_verdict_fail(topology, probe, expectations):
    probe.lost.add(("r2", "10.255.0.3"))
    timeout = ConvergenceResult(converged=False, timed_out=True, duration_s=90)
    report = ValidationRunner().validate(topology, probe, timeout, expectations)
    assert report.verdict == Status.FAIL and report.convergence == timeout


def test_probe_error_is_error_with_partial_checks(topology, probe, expectations):
    def broken(node):
        raise ProbeError("synthetic")

    probe.routes = broken
    report = ValidationRunner().validate(topology, probe, CONVERGED, expectations)
    assert report.verdict == Status.ERROR and "expected_prefixes" in report.error_detail
    assert {c.check_id for c in report.checks} == {"bgp_established"}


def test_default_checks_pass_ping_count():
    assert default_checks(7)[-1].ping_count == 7


# M3: convergence


class Clock:
    def __init__(self):
        self.now = 100.0
        self.ticks = []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds
        for tick in self.ticks:
            tick(self.now - 100)


def waiter(clock, **kwargs):
    return ValidationRunner(clock=clock, sleep=clock.sleep, **kwargs)


def test_converges_when_the_last_session_comes_up(topology, probe):
    clock = Clock()
    late = probe.peers["r4"][0]
    late.state = "Active"

    def tick(elapsed):
        if elapsed >= 5:
            late.state = "Established"

    clock.ticks.append(tick)
    result = waiter(clock).wait_converged(topology, probe, 90)
    assert result.converged and not result.timed_out and result.duration_s == 5


def test_waits_until_routes_stop_changing(topology, probe):
    clock = Clock()

    def tick(elapsed):
        if elapsed == 3:
            probe.drop("r1", "10.255.0.3/32")

    clock.ticks.append(tick)
    result = waiter(clock, settle_s=5).wait_converged(topology, probe, 90)
    assert result.converged and result.duration_s == 3


def test_session_that_never_comes_up_times_out(topology, probe):
    clock = Clock()
    probe.peers["r1"][0].state = "Idle"
    result = waiter(clock).wait_converged(topology, probe, 30)
    assert result.timed_out and not result.converged and result.duration_s == 30


def test_starting_daemons_are_not_an_error(topology, probe):
    clock = Clock()
    healthy = probe.bgp_peers

    def peers(node):
        if clock.now < 104:
            raise ProbeError("vtysh not ready")
        return healthy(node)

    probe.bgp_peers = peers
    result = waiter(clock).wait_converged(topology, probe, 30)
    assert result.converged and result.duration_s == 4


def test_lasting_probe_failure_times_out_without_raising(topology, probe):
    def broken(node):
        raise ProbeError("synthetic")

    probe.bgp_peers = broken
    assert waiter(Clock()).wait_converged(topology, probe, 3).timed_out
