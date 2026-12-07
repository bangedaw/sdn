"""M5: run scenarios one at a time, through the live pipeline or the Ansible baseline."""

import csv
import json
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import requests

from twinci.errors import BaselineError, NetBoxUnavailableError, TwinCIError
from twinci.experiments.scenarios import ChangeApplier, Scenario
from twinci.metrics.writer import append_rows
from twinci.models.base import Model
from twinci.models.expectations import ValidationExpectations
from twinci.models.jobs import PipelineJob, RunContext
from twinci.models.report import PipelineRun, RunStatus

EXPERIMENT_COLUMNS = (
    "scenario_id",
    "repetition",
    "mode",
    "fault_class",
    "expected_verdict",
    "actual_verdict",
    "request_ids",
    "run_id",
    "correlation_id",
    "started_at",
    "outcome",
    "error",
)


class CorrelationError(TwinCIError):
    """The run caused by this scenario cannot be identified without guessing."""


class ExperimentRecord(Model):
    """One attempt, joined with results.csv through run_id (contract 12.2)."""

    scenario_id: str
    repetition: int
    mode: Literal["pipeline", "baseline_ansible"]
    fault_class: str
    expected_verdict: str
    actual_verdict: str | None = None
    request_ids: list[str] = []
    run_id: str | None = None
    correlation_id: str | None = None
    started_at: datetime
    outcome: Literal["done", "skipped", "error"] = "error"
    error: str | None = None

    def row(self) -> dict[str, Any]:
        return {
            **self.model_dump(mode="json"),
            "request_ids": json.dumps(self.request_ids),
        }


def write_record(path: Path, record: ExperimentRecord) -> None:
    append_rows(path, EXPERIMENT_COLUMNS, [record.row()])


def _new_record(scenario: Scenario, repetition: int, mode: str) -> ExperimentRecord:
    return ExperimentRecord(
        scenario_id=scenario.id,
        repetition=repetition,
        mode=mode,
        fault_class=scenario.fault_class,
        expected_verdict=scenario.expected_verdict,
        started_at=datetime.now(UTC),
    )


class PipelineApi:
    """Read-only client for the C7 service."""

    def __init__(self, url: str, timeout_s: float = 10) -> None:
        self.url = url.rstrip("/")
        self.timeout_s = timeout_s

    def is_up(self) -> bool:
        try:
            return requests.get(f"{self.url}/health", timeout=self.timeout_s).ok
        except requests.RequestException:
            return False

    def runs_after(self, after: datetime) -> list[PipelineRun]:
        try:
            response = requests.get(
                f"{self.url}/runs",
                params={"triggered_after": after.isoformat()},
                timeout=self.timeout_s,
            )
            response.raise_for_status()
        except requests.RequestException as exc:
            raise CorrelationError(f"cannot read runs from {self.url}: {exc}") from exc
        return [PipelineRun.model_validate(run) for run in response.json()]


class ScenarioRunner:
    """Reset, change as operator, then wait for the one run holding exactly our request IDs."""

    def __init__(
        self,
        *,
        reset: Callable[[], None],
        applier: ChangeApplier,
        api: PipelineApi,
        run_timeout_s: float = 600,
        poll_interval_s: float = 1,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._reset = reset
        self._applier = applier
        self._api = api
        self._run_timeout_s = run_timeout_s
        self._poll_interval_s = poll_interval_s
        self._clock = clock
        self._sleep = sleep

    def run(self, scenario: Scenario, repetition: int) -> ExperimentRecord:
        record = _new_record(scenario, repetition, "pipeline")
        try:
            self._reset()
            record.started_at = datetime.now(UTC)
            record.request_ids = self._applier.apply(scenario.changes, uuid.uuid4().hex[:8])
            run = self._wait(record.started_at, set(record.request_ids))
        except TwinCIError as exc:
            record.error = f"{type(exc).__name__}: {exc}"
            return record
        record.run_id = run.run_id
        record.correlation_id = run.context.correlation_id
        record.actual_verdict = None if run.report is None else run.report.verdict.value
        record.outcome = "done"
        return record

    def _wait(self, after: datetime, expected: set[str]) -> PipelineRun:
        deadline = self._clock() + self._run_timeout_s
        while True:
            runs = self._api.runs_after(after)
            for run in runs:
                foreign = {event.request_id for event in run.trigger} - expected
                if foreign or not run.trigger:
                    raise CorrelationError(f"run {run.run_id} contains changes from elsewhere")
            if len(runs) > 1:
                ids = ", ".join(run.run_id for run in runs)
                raise CorrelationError(f"scenario was split over several runs: {ids}")
            if runs and runs[0].status == RunStatus.DONE:
                missing = expected - {event.request_id for event in runs[0].trigger}
                if missing:
                    raise CorrelationError(
                        f"run {runs[0].run_id} lacks {len(missing)} of {len(expected)} changes"
                    )
                return runs[0]
            if self._clock() >= deadline:
                state = runs[0].status.value if runs else "no run"
                raise CorrelationError(f"gave up after {self._run_timeout_s}s: {state}")
            self._sleep(self._poll_interval_s)

    def wait_idle(self, after: datetime) -> None:
        """Let late runs of a failed attempt finish, so they cannot taint the next one."""
        deadline = self._clock() + self._run_timeout_s
        while any(run.status != RunStatus.DONE for run in self._api.runs_after(after)):
            if self._clock() >= deadline:
                raise CorrelationError("pipeline is still busy with an earlier attempt")
            self._sleep(self._poll_interval_s)


class BaselineScenarioRunner:
    """Same changes against P5. Physical changes are skipped, never redeployed silently."""

    def __init__(
        self,
        *,
        reset_netbox: Callable[[], None],
        reset_lab: Callable[[], None],
        check_supported: Callable[[], None],
        applier: ChangeApplier,
        baseline: Callable[[PipelineJob], PipelineRun],
        expectations: ValidationExpectations,
    ) -> None:
        self._reset_netbox = reset_netbox
        self._reset_lab = reset_lab
        self._check_supported = check_supported
        self._applier = applier
        self._baseline = baseline
        self._expectations = expectations

    def run(self, scenario: Scenario, repetition: int) -> ExperimentRecord:
        record = _new_record(scenario, repetition, "baseline_ansible")
        try:
            self._reset_netbox()
            self._reset_lab()
            record.started_at = datetime.now(UTC)
            record.request_ids = self._applier.apply(scenario.changes, uuid.uuid4().hex[:8])
            try:
                self._check_supported()
            except BaselineError as exc:
                record.outcome, record.error = "skipped", str(exc)
                return record
            except TwinCIError:
                pass  # Invalid data (CR13): let the measured run record that failure itself.
        except TwinCIError as exc:
            record.error = f"{type(exc).__name__}: {exc}"
            return record
        now = datetime.now(UTC)
        job = PipelineJob(
            run_id=f"baseline-{now:%Y%m%dt%H%M%Sz}-{uuid.uuid4().hex[:8]}",
            created_at=now,
            trigger_reason=f"{scenario.id} repetition {repetition}",
            context=RunContext(
                correlation_id=uuid.uuid4().hex,
                scenario_id=scenario.id,
                repetition=repetition,
                mode="baseline_ansible",
                expected_verdict=scenario.expected_verdict,
            ),
            expectations=self._expectations,
        )
        run = self._baseline(job)
        record.run_id, record.correlation_id = run.run_id, run.context.correlation_id
        record.error = run.error
        record.outcome = "done" if run.error is None else "error"
        return record


def completed(path: Path, mode: str) -> set[tuple[str, int]]:
    """Attempts that need no repeat when an interrupted batch is resumed."""
    if not path.exists():
        return set()
    with path.open(encoding="utf-8", newline="") as stream:
        return {
            (row["scenario_id"], int(row["repetition"]))
            for row in csv.DictReader(stream)
            if row["mode"] == mode and row["outcome"] in ("done", "skipped")
        }


def checked(command: Callable[[], int]) -> Callable[[], None]:
    """Adapt the golden reset CLI, which reports failure through its exit code."""

    def call() -> None:
        if command() != 0:
            raise NetBoxUnavailableError("golden reset failed; see the message above")

    return call
