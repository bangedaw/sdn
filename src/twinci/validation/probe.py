"""M1: FRR state through `docker exec`; nothing runs until a method is called."""

import json
import math
import re
import subprocess
from collections.abc import Callable
from ipaddress import IPv4Address
from typing import Any

from pydantic import ValidationError

from twinci.errors import ProbeError
from twinci.models.lab import LabHandle
from twinci.models.probe import BgpPeerState, PingResult, RouteEntry

_PING_STATS = re.compile(r"(\d+) packets transmitted, (\d+)(?: packets)? received")


def _load(text: str, what: str) -> dict[str, Any]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ProbeError(f"{what}: FRR did not return JSON: {text.strip()[:200]!r}") from exc
    if not isinstance(data, dict):
        raise ProbeError(f"{what}: expected a JSON object, got {type(data).__name__}")
    return data


def parse_bgp_summary(text: str) -> list[BgpPeerState]:
    """Parse `show bgp summary json`. A router without IPv4 neighbors has no peers."""
    data = _load(text, "show bgp summary")
    try:
        peers = data.get("ipv4Unicast", {}).get("peers", {})
        found = [
            BgpPeerState(
                peer_ip=address,
                remote_asn=peer.get("remoteAs"),
                state=peer["state"],
                prefixes_received=peer.get("pfxRcd"),
            )
            for address, peer in peers.items()
        ]
    except (AttributeError, KeyError, TypeError, ValidationError) as exc:
        raise ProbeError(f"show bgp summary: unexpected structure: {exc!r}") from exc
    return sorted(found, key=lambda peer: peer.peer_ip)


def parse_routes(text: str) -> list[RouteEntry]:
    """Parse `show ip route json`. FRR omits `selected` instead of writing false."""
    data = _load(text, "show ip route")
    try:
        found = [
            RouteEntry(
                prefix=prefix,
                protocol=entry["protocol"],
                selected=entry.get("selected", False),
            )
            for prefix, entries in data.items()
            for entry in entries
        ]
    except (AttributeError, KeyError, TypeError, ValidationError) as exc:
        raise ProbeError(f"show ip route: unexpected structure: {exc!r}") from exc
    return sorted(found, key=lambda route: (route.prefix, route.protocol))


def parse_ping(text: str) -> tuple[int, int] | None:
    """Return (sent, received) from BusyBox or iputils output, None without statistics."""
    match = _PING_STATS.search(text)
    if match is None:
        return None
    sent, received = int(match[1]), int(match[2])
    return sent, min(received, sent)


class FrrProbe:
    """Implements RouterProbe, and as a class also ProbeFactory.

    Network faults (lost or unreachable ping) are results. Only a probe that
    cannot run or be understood raises ProbeError, which makes the run ERROR.
    """

    def __init__(
        self,
        handle: LabHandle,
        *,
        docker_binary: str = "docker",
        timeout_s: float = 30,
        ping_wait_s: int = 2,
        runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
    ) -> None:
        if not math.isfinite(timeout_s) or timeout_s <= 0:
            raise ValueError("timeout_s must be positive and finite")
        self._containers = dict(handle.containers)
        self._docker = docker_binary
        self._timeout_s = timeout_s
        self._ping_wait_s = ping_wait_s
        self._runner = runner if runner is not None else subprocess.run

    def bgp_peers(self, node: str) -> list[BgpPeerState]:
        return parse_bgp_summary(self._vtysh(node, "show bgp summary json"))

    def routes(self, node: str) -> list[RouteEntry]:
        return parse_routes(self._vtysh(node, "show ip route json"))

    def ping(
        self,
        node: str,
        dst: IPv4Address,
        src: IPv4Address | None = None,
        count: int = 3,
    ) -> PingResult:
        if count < 1:
            raise ValueError("count must be positive")
        source = [] if src is None else ["-I", str(src)]
        # -W bounds the wait for the last reply; BusyBox would otherwise wait 10 s.
        argv = ["ping", "-c", str(count), "-W", str(self._ping_wait_s), *source, str(dst)]
        done = self._exec(node, argv, self._timeout_s + count + self._ping_wait_s)
        counts = parse_ping(done.stdout)
        if counts is None and "unreachable" in done.stderr.lower():
            # No route: ping stops before printing statistics. That is a routing fault.
            counts = count, 0
        if counts is None:
            raise ProbeError(self._failure(node, argv, done))
        return PingResult(src_node=node, dst=dst, sent=counts[0], received=counts[1])

    def _vtysh(self, node: str, command: str) -> str:
        argv = ["vtysh", "-c", command]
        done = self._exec(node, argv, self._timeout_s)
        if done.returncode != 0:
            raise ProbeError(self._failure(node, argv, done))
        return done.stdout

    def _exec(
        self, node: str, argv: list[str], timeout_s: float
    ) -> subprocess.CompletedProcess[str]:
        container = self._containers.get(node)
        if container is None:
            raise ProbeError(f"node {node} is not part of the deployed lab")
        try:
            return self._runner(
                [self._docker, "exec", container, *argv],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_s,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise ProbeError(f"{node}: {' '.join(argv)} timed out after {timeout_s}s") from exc
        except OSError as exc:
            raise ProbeError(f"{node}: cannot run {self._docker}: {exc}") from exc

    @staticmethod
    def _failure(node: str, argv: list[str], done: subprocess.CompletedProcess[str]) -> str:
        output = (done.stderr.strip() or done.stdout.strip())[:300]
        return f"{node}: {' '.join(argv)} exited {done.returncode}: {output}"
