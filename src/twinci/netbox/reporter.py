from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

import requests

from twinci.config import Settings
from twinci.errors import TwinCIError
from twinci.models.events import NetBoxEvent
from twinci.models.report import PipelineRun, ReportingOutcome, ReportingStatus, Status
from twinci.netbox.client import OBJECT_PATHS, NetBoxClient, ObjectNotFound

VALIDATION_FIELD = "twin_validation"
LAST_RUN_FIELD = "twin_last_run"
DEVICE_TYPE = "dcim.device"

FIELD_VALUES = {Status.PASS: "verified", Status.FAIL: "failed", Status.ERROR: "error"}
JOURNAL_KINDS = {Status.PASS: "success", Status.FAIL: "danger", Status.ERROR: "warning"}

WRITE_ERRORS = (TwinCIError, requests.RequestException)


class NetBoxWriter(Protocol):
    def devices(self, tag: str) -> list[dict]: ...
    def get_object(self, object_type: str, object_id: int) -> dict: ...
    def set_custom_fields(self, device_id: int, fields: dict[str, Any]) -> dict: ...
    def add_journal(self, object_type: str, object_id: int, kind: str, comments: str) -> dict: ...


@dataclass(frozen=True)
class Target:
    object_type: str
    object_id: int

    @property
    def label(self) -> str:
        return f"{self.object_type}:{self.object_id}"


@dataclass
class Tally:
    written: int = 0
    skipped: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def attempt(self, label: str, write: Callable[[], Any]) -> bool:
        try:
            write()
        except ObjectNotFound:
            self.skipped.append(f"{label} not found")
            return False
        except WRITE_ERRORS as exc:
            self.errors.append(f"{label}: {_describe(exc)}")
            return False
        self.written += 1
        return True

    def outcome(self) -> ReportingOutcome:
        if self.written == 0 and self.errors:
            status = ReportingStatus.FAILED
        elif self.written > 0 and not self.skipped and not self.errors:
            status = ReportingStatus.SUCCEEDED
        else:
            status = ReportingStatus.PARTIAL
        return ReportingOutcome(status=status, skipped_targets=self.skipped, errors=self.errors)


def _describe(exc: Exception) -> str:
    response = getattr(exc, "response", None)
    if isinstance(exc, requests.HTTPError) and response is not None:
        return f"NetBox returned {response.status_code}: {response.text[:300]}"
    return str(exc) or type(exc).__name__


def verdict_of(run: PipelineRun) -> Status:
    return run.report.verdict if run.report is not None else Status.ERROR


def unique_events(events: list[NetBoxEvent]) -> list[NetBoxEvent]:
    seen: set[tuple[str, int | None]] = set()
    unique = []
    for event in events:
        key = (event.object_type, event.object_id)
        if event.object_id is None or key not in seen:
            seen.add(key)
            unique.append(event)
    return unique


def journal_text(run: PipelineRun, missing: list[str]) -> str:
    verdict = verdict_of(run)
    lines = [f"**twin-ci run `{run.run_id}`: {verdict.value}**", ""]
    report = run.report
    if verdict == Status.ERROR:
        detail = (report.error_detail if report else None) or run.error or "unknown error"
        lines.append(f"Pipeline error: {detail}")
    else:
        failed = [c for c in report.checks if c.status == Status.FAIL]
        lines.append(f"{len(report.checks) - len(failed)}/{len(report.checks)} checks passed.")
        lines.extend(f"- {c.check_id} {c.node} -> {c.target}: {c.detail}" for c in failed)
    if report is not None and report.convergence is not None:
        convergence = report.convergence
        state = "converged" if convergence.converged else "did not converge"
        lines.append(f"BGP {state} after {convergence.duration_s:.1f}s.")
    if run.trigger:
        lines.append("")
        lines.append("Trigger:")
        lines.extend(
            f"- {e.event} {e.object_type}:{e.object_id or '?'} by {e.user or 'unknown'}"
            for e in run.trigger
        )
    elif run.trigger_reason:
        lines.append("")
        lines.append(f"Manual run: {run.trigger_reason}")
    if missing:
        lines.append("")
        lines.append("Trigger objects no longer available: " + ", ".join(missing))
    return "\n".join(lines)


class NetBoxReporter:
    def __init__(self, client: NetBoxWriter, scope_tag: str = "twin") -> None:
        self.client = client
        self.scope_tag = scope_tag

    @classmethod
    def from_settings(cls, settings: Settings) -> "NetBoxReporter":
        return cls(NetBoxClient.from_settings(settings), settings.twin_scope_tag)

    def report(self, run: PipelineRun) -> ReportingOutcome:
        tally = Tally()
        verdict = verdict_of(run)
        devices = self._scope_devices(tally)
        targets, missing = self._resolve(run.trigger, tally)
        if not targets:
            targets = [Target(DEVICE_TYPE, device["id"]) for device in devices]
            if not targets and not tally.errors:
                tally.skipped.append(f"no active device tagged {self.scope_tag!r}")

        fields = {VALIDATION_FIELD: FIELD_VALUES[verdict], LAST_RUN_FIELD: run.run_id}
        for device in devices:
            tally.attempt(
                f"{DEVICE_TYPE}:{device['id']}",
                lambda device_id=device["id"]: self.client.set_custom_fields(device_id, fields),
            )

        text = journal_text(run, missing)
        for target in targets:
            tally.attempt(
                target.label,
                lambda t=target: self.client.add_journal(
                    t.object_type, t.object_id, JOURNAL_KINDS[verdict], text
                ),
            )
        return tally.outcome()

    def _scope_devices(self, tally: Tally) -> list[dict]:
        try:
            return self.client.devices(self.scope_tag)
        except WRITE_ERRORS as exc:
            tally.errors.append(f"scope devices: {_describe(exc)}")
            return []

    def _resolve(self, events: list[NetBoxEvent], tally: Tally) -> tuple[list[Target], list[str]]:
        targets: list[Target] = []
        missing: list[str] = []
        for event in unique_events(events):
            if event.object_id is None:
                label = f"{event.object_type}:?"
                tally.skipped.append(f"{label} has no object id")
                missing.append(label)
                continue
            target = Target(event.object_type, event.object_id)
            if event.object_type not in OBJECT_PATHS:
                tally.skipped.append(f"{target.label} unsupported object type")
                continue
            try:
                self.client.get_object(target.object_type, target.object_id)
            except ObjectNotFound:
                tally.skipped.append(f"{target.label} not found")
                missing.append(f"{target.label} ({event.event})")
                continue
            except WRITE_ERRORS as exc:
                tally.errors.append(f"{target.label}: {_describe(exc)}")
                continue
            targets.append(target)
        return targets, missing
