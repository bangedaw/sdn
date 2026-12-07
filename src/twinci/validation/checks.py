"""M2: the four C6 checks. ProbeError is left to the runner, never turned into FAIL."""

from concurrent.futures import ThreadPoolExecutor
from ipaddress import IPv4Network

from twinci.interfaces import Check, RouterProbe
from twinci.models.expectations import ValidationExpectations
from twinci.models.ir import BgpSession, Node, Topology
from twinci.models.probe import BgpPeerState, RouteEntry
from twinci.models.report import CheckResult, Status

DEFAULT_ROUTE = IPv4Network("0.0.0.0/0")
ESTABLISHED = "Established"
ALL_NODES = "*"


def session_problem(session: BgpSession, peers: list[BgpPeerState]) -> str | None:
    """Why this IR session is not up as designed, or None. Shared with M3."""
    peer = next((p for p in peers if p.peer_ip == session.remote_ip), None)
    if peer is None:
        return f"no neighbor {session.remote_ip}"
    if peer.state != ESTABLISHED:
        return f"state {peer.state}"
    if peer.remote_asn != session.remote_asn:
        return f"remote AS {peer.remote_asn}, expected {session.remote_asn}"
    return None


def _result(check: str, node: str, target: str, problem: str | None, ok: str = "") -> CheckResult:
    return CheckResult(
        check_id=check,
        node=node,
        target=target,
        status=Status.PASS if problem is None else Status.FAIL,
        detail=ok if problem is None else problem,
    )


def _nothing_to_check(check: str) -> list[CheckResult]:
    return [_result(check, ALL_NODES, "-", None, "no targets in this topology")]


class BgpEstablishedCheck:
    check_id = "bgp_established"

    def run(
        self, topo: Topology, probe: RouterProbe, expectations: ValidationExpectations
    ) -> list[CheckResult]:
        results = []
        for node in topo.nodes:
            sessions = topo.sessions_of(node.name)
            if not sessions:
                continue
            peers = probe.bgp_peers(node.name)
            for session in sessions:
                target = f"{session.name} ({session.remote_ip})"
                problem = session_problem(session, peers)
                results.append(_result(self.check_id, node.name, target, problem, ESTABLISHED))
        return results or _nothing_to_check(self.check_id)


class ExpectedPrefixesCheck:
    check_id = "expected_prefixes"

    def run(
        self, topo: Topology, probe: RouterProbe, expectations: ValidationExpectations
    ) -> list[CheckResult]:
        results = []
        for node in topo.nodes:
            others = [other for other in topo.nodes if other.name != node.name]
            if not others:
                continue
            routes = probe.routes(node.name)
            for other in others:
                prefix = other.loopback.network
                target = f"{prefix} ({other.name})"
                problem = self._problem(prefix, routes)
                results.append(
                    _result(self.check_id, node.name, target, problem, "selected BGP route")
                )
        return results or _nothing_to_check(self.check_id)

    @staticmethod
    def _problem(prefix: IPv4Network, routes: list[RouteEntry]) -> str | None:
        matches = [route for route in routes if route.prefix == prefix]
        if any(route.protocol == "bgp" and route.selected for route in matches):
            return None
        if not matches:
            return "no route"
        selected = sorted({route.protocol for route in matches if route.selected})
        return f"no selected BGP route; selected: {', '.join(selected) or 'none'}"


class DefaultRouteCheck:
    """The need comes from expectations, never from the candidate (CR16 must FAIL).

    Containers also own a kernel default through the management eth0. It has
    distance 0, so zebra never selects the BGP default next to it, even on a
    healthy twin. A BGP default hidden only by that kernel route therefore
    passes; a kernel default alone does not.
    """

    check_id = "default_route"

    def run(
        self, topo: Topology, probe: RouterProbe, expectations: ValidationExpectations
    ) -> list[CheckResult]:
        target = str(DEFAULT_ROUTE)
        if not expectations.require_default_route:
            return [_result(self.check_id, ALL_NODES, target, None, "not required by profile")]
        originators = [node.name for node in topo.nodes if node.default_originate]
        missing = None if originators else "no node originates a default route"
        results = [_result(self.check_id, ALL_NODES, "originator", missing, ", ".join(originators))]
        for name in expectations.default_route_targets(topo):
            problem, ok = self._inspect(probe.routes(name))
            results.append(_result(self.check_id, name, target, problem, ok))
        return results

    @staticmethod
    def _inspect(routes: list[RouteEntry]) -> tuple[str | None, str]:
        defaults = [route for route in routes if route.prefix == DEFAULT_ROUTE]
        bgp = [route for route in defaults if route.protocol == "bgp"]
        if not bgp:
            return "no BGP default route", ""
        if any(route.selected for route in bgp):
            return None, "selected BGP route"
        selected = sorted({route.protocol for route in defaults if route.selected})
        if selected == ["kernel"]:
            return None, "BGP route present behind the management kernel default"
        return f"BGP default not selected; selected: {', '.join(selected) or 'none'}", ""


class ReachabilityCheck:
    check_id = "reachability"

    def __init__(self, ping_count: int = 3, max_workers: int = 8) -> None:
        if ping_count < 1 or max_workers < 1:
            raise ValueError("ping_count and max_workers must be positive")
        self.ping_count = ping_count
        self.max_workers = max_workers

    def run(
        self, topo: Topology, probe: RouterProbe, expectations: ValidationExpectations
    ) -> list[CheckResult]:
        pairs = [(a, b) for a in topo.nodes for b in topo.nodes if a.site != b.site]
        if not pairs:
            return _nothing_to_check(self.check_id)

        def ping(pair: tuple[Node, Node]) -> CheckResult:
            a, b = pair
            result = probe.ping(a.name, b.loopback.ip, a.loopback.ip, self.ping_count)
            summary = f"{result.received}/{result.sent} replies, {result.loss_pct:.0f}% loss"
            target = f"{b.loopback.ip} ({b.name})"
            problem = summary if result.loss_pct > 0 else None
            return _result(self.check_id, a.name, target, problem, summary)

        with ThreadPoolExecutor(max_workers=min(self.max_workers, len(pairs))) as pool:
            return list(pool.map(ping, pairs))


def default_checks(ping_count: int = 3) -> list[Check]:
    return [
        BgpEstablishedCheck(),
        ExpectedPrefixesCheck(),
        DefaultRouteCheck(),
        ReachabilityCheck(ping_count),
    ]
