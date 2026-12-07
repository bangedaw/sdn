"""M2/M3: convergence wait and verdict. Implements the C3 Validator."""

import math
import time
from collections.abc import Callable, Sequence

from twinci.errors import ProbeError
from twinci.interfaces import Check, RouterProbe
from twinci.models.expectations import ValidationExpectations
from twinci.models.ir import Topology
from twinci.models.report import CheckResult, ConvergenceResult, Status, ValidationReport
from twinci.validation.checks import default_checks, session_problem


class ValidationRunner:
    """Converged = every IR session Established and routing tables quiet for settle_s.

    Established alone is too early: updates still travel around the ring, and
    checking then reports false failures. duration_s excludes the quiet period.
    """

    def __init__(
        self,
        checks: Sequence[Check] | None = None,
        *,
        poll_interval_s: float = 0.5,
        settle_s: float = 2.0,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if not math.isfinite(poll_interval_s) or poll_interval_s <= 0:
            raise ValueError("poll_interval_s must be positive and finite")
        if not math.isfinite(settle_s) or settle_s < 0:
            raise ValueError("settle_s must be non-negative and finite")
        self.checks = list(checks) if checks is not None else default_checks()
        if not self.checks:
            raise ValueError("at least one check is required")
        self._poll_interval_s = poll_interval_s
        self._settle_s = settle_s
        self._clock = clock
        self._sleep = sleep

    def wait_converged(
        self, topo: Topology, probe: RouterProbe, timeout_s: float
    ) -> ConvergenceResult:
        started = self._clock()
        previous: list | None = None
        stable_since: float | None = None
        while True:
            current = self._routing_tables(topo, probe)
            now = self._clock()
            if current is None:
                stable_since = None
            elif stable_since is None or current != previous:
                stable_since = now
            previous = current
            if stable_since is not None and now - stable_since >= self._settle_s:
                return ConvergenceResult(
                    converged=True, timed_out=False, duration_s=stable_since - started
                )
            remaining = timeout_s - (now - started)
            if remaining <= 0:
                return ConvergenceResult(converged=False, timed_out=True, duration_s=now - started)
            self._sleep(min(self._poll_interval_s, remaining))

    @staticmethod
    def _routing_tables(topo: Topology, probe: RouterProbe) -> list | None:
        """Routing tables of all nodes, or None while any session is not up yet."""
        try:
            for node in topo.nodes:
                sessions = topo.sessions_of(node.name)
                if sessions:
                    peers = probe.bgp_peers(node.name)
                    if any(session_problem(session, peers) for session in sessions):
                        return None
            return [
                [(route.prefix, route.protocol, route.selected) for route in probe.routes(n.name)]
                for n in topo.nodes
            ]
        except ProbeError:
            # FRR daemons may still be starting. A lasting failure surfaces in validate().
            return None

    def validate(
        self,
        topo: Topology,
        probe: RouterProbe,
        convergence: ConvergenceResult,
        expectations: ValidationExpectations,
    ) -> ValidationReport:
        results: list[CheckResult] = []
        for check in self.checks:
            try:
                results.extend(check.run(topo, probe, expectations))
            except ProbeError as exc:
                return ValidationReport.error(
                    f"{check.check_id}: {type(exc).__name__}: {exc}",
                    convergence=convergence,
                    checks=results,
                )
        failed = any(result.status == Status.FAIL for result in results)
        return ValidationReport(
            verdict=Status.FAIL if failed else Status.PASS,
            checks=results,
            convergence=convergence,
        )
