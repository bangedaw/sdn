"""M4: append-only CSV files defined by C8. Unknown values are empty cells, never zero."""

import csv
import io
import json
import threading
from collections.abc import Iterable, Sequence
from pathlib import Path
from statistics import fmean
from typing import Any

from twinci.models.metrics import ResourceSample, Stage
from twinci.models.report import PipelineRun

TIMING_COLUMNS = (
    "run_id",
    "scenario_id",
    "repetition",
    "mode",
    "stage",
    "started_at",
    "duration_s",
)
SAMPLE_COLUMNS = ("run_id", "ts", "stage", "cpu_percent", "mem_used_mb", "mem_percent")
RESULT_COLUMNS = (
    "run_id",
    "scenario_id",
    "repetition",
    "mode",
    "expected_verdict",
    "actual_verdict",
    "time_to_validation_s",
    "teardown_s",
    "cpu_peak",
    "cpu_mean",
    "mem_peak_mb",
    "mem_mean_mb",
    "correlation_id",
    "run_status",
    "reporting_status",
    "cleanup_status",
    "execution_error",
    "reporting_errors",
    "skipped_targets",
    "cleanup_error",
    "metrics_error",
)


def append_rows(path: Path, columns: Sequence[str], rows: Iterable[dict[str, Any]]) -> None:
    """Append in one write, adding the header to a new file."""
    rows = list(rows)
    if not rows:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, columns, lineterminator="\n")
    if path.exists() and path.stat().st_size > 0:
        with path.open(encoding="utf-8", newline="") as stream:
            header = next(csv.reader(stream))
        if header != list(columns):
            raise ValueError(f"{path} has other columns; move the old file away first")
    else:
        writer.writeheader()
    writer.writerows(rows)
    with path.open("a", encoding="utf-8", newline="") as stream:
        stream.write(buffer.getvalue())


def _run_key(run: PipelineRun) -> dict[str, Any]:
    return {
        "run_id": run.run_id,
        "scenario_id": run.context.scenario_id,
        "repetition": run.context.repetition,
        "mode": run.context.mode,
    }


class CsvMetricsWriter:
    """Implements MetricsWriter: stage_timings.csv, resource_samples.csv, results.csv."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self._lock = threading.Lock()

    def write_timings(self, run: PipelineRun) -> None:
        rows = [
            {
                **_run_key(run),
                "stage": timing.stage.value,
                "started_at": timing.started_at.isoformat(),
                "duration_s": timing.duration_s,
            }
            for timing in run.timings
        ]
        self._append("stage_timings.csv", TIMING_COLUMNS, rows)

    def write_samples(self, samples: Sequence[ResourceSample]) -> None:
        rows = [
            {
                "run_id": sample.run_id,
                "ts": sample.ts.isoformat(),
                "stage": None if sample.stage is None else sample.stage.value,
                "cpu_percent": sample.cpu_percent,
                "mem_used_mb": sample.mem_used_mb,
                "mem_percent": sample.mem_percent,
            }
            for sample in samples
        ]
        self._append("resource_samples.csv", SAMPLE_COLUMNS, rows)

    def write_result(self, run: PipelineRun, samples: Sequence[ResourceSample]) -> None:
        teardown = [t.duration_s for t in run.timings if t.stage == Stage.TEARDOWN]
        cpu = [sample.cpu_percent for sample in samples]
        memory = [sample.mem_used_mb for sample in samples]
        row = {
            **_run_key(run),
            "expected_verdict": run.context.expected_verdict,
            # The Ansible baseline never validates, so it has no report and no verdict.
            "actual_verdict": None if run.report is None else run.report.verdict.value,
            "time_to_validation_s": run.time_to_validation_s,
            "teardown_s": sum(teardown) if teardown else None,
            "cpu_peak": max(cpu, default=None),
            "cpu_mean": fmean(cpu) if cpu else None,
            "mem_peak_mb": max(memory, default=None),
            "mem_mean_mb": fmean(memory) if memory else None,
            "correlation_id": run.context.correlation_id,
            "run_status": run.status.value,
            "reporting_status": run.reporting.status.value,
            "cleanup_status": run.cleanup_status.value,
            "execution_error": run.error,
            "reporting_errors": json.dumps(run.reporting.errors, ensure_ascii=False),
            "skipped_targets": json.dumps(run.reporting.skipped_targets, ensure_ascii=False),
            "cleanup_error": run.cleanup_error,
            "metrics_error": run.metrics_error,
        }
        self._append("results.csv", RESULT_COLUMNS, [row])

    def _append(self, name: str, columns: Sequence[str], rows: Iterable[dict[str, Any]]) -> None:
        with self._lock:
            append_rows(self.directory / name, columns, rows)
