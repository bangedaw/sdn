from enum import StrEnum
from typing import Self

from pydantic import AwareDatetime, Field, model_validator

from twinci.models.base import Model, NonNegative
from twinci.models.jobs import PipelineJob
from twinci.models.metrics import StageTiming


class Status(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"
    ERROR = "ERROR"


class RunStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"


class ReportingStatus(StrEnum):
    NOT_ATTEMPTED = "not_attempted"
    SUCCEEDED = "succeeded"
    PARTIAL = "partial"
    FAILED = "failed"


class CleanupStatus(StrEnum):
    NOT_NEEDED = "not_needed"
    PENDING = "pending"
    SUCCEEDED = "succeeded"
    RETAINED = "retained"
    FAILED = "failed"


class CheckResult(Model):
    check_id: str
    node: str
    target: str
    status: Status
    detail: str = ""


class ConvergenceResult(Model):
    converged: bool
    duration_s: NonNegative
    timed_out: bool

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if self.converged and self.timed_out:
            raise ValueError("converged and timed_out cannot both be true")
        return self


class ValidationReport(Model):
    verdict: Status
    checks: list[CheckResult] = Field(default_factory=list)
    convergence: ConvergenceResult | None  # Required, null if not reached.
    error_detail: str | None = None

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if self.verdict == Status.ERROR:
            if not self.error_detail:
                raise ValueError("ERROR requires error_detail")
        else:
            if not self.checks or self.convergence is None or self.error_detail is not None:
                raise ValueError("PASS/FAIL requires checks, convergence and no pipeline error")
            expected = (
                Status.FAIL if any(c.status == Status.FAIL for c in self.checks) else Status.PASS
            )
            if any(c.status == Status.ERROR for c in self.checks) or expected != self.verdict:
                raise ValueError("verdict inconsistent with checks")
        return self

    @classmethod
    def error(
        cls,
        detail: str,
        *,
        convergence: ConvergenceResult | None = None,
        checks: list[CheckResult] | None = None,
    ) -> Self:
        return cls(
            verdict=Status.ERROR,
            checks=checks if checks is not None else [],
            convergence=convergence,
            error_detail=detail,
        )


class ReportingOutcome(Model):
    status: ReportingStatus = ReportingStatus.NOT_ATTEMPTED
    skipped_targets: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)


class PipelineRun(PipelineJob):
    status: RunStatus = RunStatus.QUEUED
    started_at: AwareDatetime | None = None
    finished_at: AwareDatetime | None = None
    report: ValidationReport | None = None
    timings: list[StageTiming] = Field(default_factory=list)
    time_to_validation_s: NonNegative | None = None
    error: str | None = None
    reporting: ReportingOutcome = Field(default_factory=ReportingOutcome)
    cleanup_status: CleanupStatus = CleanupStatus.NOT_NEEDED
    cleanup_error: str | None = None
    metrics_error: str | None = None

    def should_retain_lab(self, keep_lab_on_fail: bool) -> bool:
        """Reporting and cleanup failures do not alter the validation verdict."""
        if not keep_lab_on_fail:
            return False
        if self.report is not None:
            return self.report.verdict in (Status.FAIL, Status.ERROR)
        return self.error is not None
