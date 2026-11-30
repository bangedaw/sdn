"""C3: synchronous component boundaries; no implementations or service startup."""

from collections.abc import Sequence
from ipaddress import IPv4Address
from pathlib import Path
from typing import Protocol

from twinci.models.expectations import ValidationExpectations
from twinci.models.ir import Topology
from twinci.models.lab import LabBundle, LabHandle
from twinci.models.metrics import ResourceSample, Stage
from twinci.models.probe import BgpPeerState, PingResult, RouteEntry
from twinci.models.report import (
    CheckResult,
    ConvergenceResult,
    PipelineRun,
    ReportingOutcome,
    ValidationReport,
)


class TopologySource(Protocol):
    def fetch(self) -> Topology: ...


class LabRenderer(Protocol):
    def render(self, topo: Topology, out_dir: Path, lab_name: str) -> LabBundle: ...


class LabManager(Protocol):
    def deploy(self, bundle: LabBundle) -> LabHandle: ...
    def destroy(self, target: LabHandle | LabBundle) -> None: ...
    def cleanup_stale(self, prefix: str = "twin-") -> list[str]: ...


class RouterProbe(Protocol):
    def bgp_peers(self, node: str) -> list[BgpPeerState]: ...
    def routes(self, node: str) -> list[RouteEntry]: ...
    def ping(
        self,
        node: str,
        dst: IPv4Address,
        src: IPv4Address | None = None,
        count: int = 3,
    ) -> PingResult: ...


class ProbeFactory(Protocol):
    def __call__(self, handle: LabHandle) -> RouterProbe: ...


class Validator(Protocol):
    def wait_converged(
        self,
        topo: Topology,
        probe: RouterProbe,
        timeout_s: float,
    ) -> ConvergenceResult: ...
    def validate(
        self,
        topo: Topology,
        probe: RouterProbe,
        convergence: ConvergenceResult,
        expectations: ValidationExpectations,
    ) -> ValidationReport: ...


class Check(Protocol):
    @property
    def check_id(self) -> str: ...
    def run(
        self,
        topo: Topology,
        probe: RouterProbe,
        expectations: ValidationExpectations,
    ) -> list[CheckResult]: ...


class ResultReporter(Protocol):
    def report(self, run: PipelineRun) -> ReportingOutcome: ...


class ActiveStageSource(Protocol):
    @property
    def current_stage(self) -> Stage | None: ...


class ResourceSampler(Protocol):
    def start(self, run_id: str, timer: ActiveStageSource) -> None: ...
    def stop(self) -> list[ResourceSample]: ...


class MetricsWriter(Protocol):
    def write_timings(self, run: PipelineRun) -> None: ...
    def write_samples(self, samples: Sequence[ResourceSample]) -> None: ...
    def write_result(self, run: PipelineRun, samples: Sequence[ResourceSample]) -> None: ...
