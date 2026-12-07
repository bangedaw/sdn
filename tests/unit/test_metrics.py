import csv
import json
import time
from datetime import UTC, datetime

import psutil
import pytest

from twinci.metrics.sampler import PsutilSampler
from twinci.metrics.writer import RESULT_COLUMNS, SAMPLE_COLUMNS, TIMING_COLUMNS, CsvMetricsWriter
from twinci.models.jobs import RunContext
from twinci.models.metrics import ResourceSample, Stage, StageTiming
from twinci.models.report import PipelineRun, ReportingOutcome, ValidationReport
from twinci.pipeline.timing import StageTimer

NOW = datetime(2026, 12, 1, tzinfo=UTC)


@pytest.fixture
def run(expectations):
    return PipelineRun(
        run_id="20261201t000000z-unit",
        created_at=NOW,
        context=RunContext(
            correlation_id="corr", scenario_id="CR07", repetition=3, expected_verdict="FAIL"
        ),
        expectations=expectations,
        status="done",
    )


def sample(cpu, memory, stage=Stage.RENDER):
    return ResourceSample(
        run_id="20261201t000000z-unit",
        ts=NOW,
        stage=stage,
        cpu_percent=cpu,
        mem_used_mb=memory,
        mem_percent=50,
    )


def read(path):
    with path.open(encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        return tuple(reader.fieldnames), list(reader)


def wait_for(condition):
    deadline = time.monotonic() + 5
    while not condition():
        assert time.monotonic() < deadline, "sampler produced nothing"
        time.sleep(0.005)


# Sampler


def test_sampler_tags_the_active_stage():
    sampler, timer = PsutilSampler(0.01), StageTimer()
    sampler.start("run-1", timer)
    with timer.stage(Stage.RENDER):
        wait_for(lambda: any(s.stage == Stage.RENDER for s in sampler._samples))
    samples = sampler.stop()
    assert {s.run_id for s in samples} == {"run-1"}
    assert all(s.mem_used_mb > 0 and s.ts.tzinfo is not None for s in samples)


def test_sampler_can_be_reused_without_mixing_runs():
    sampler = PsutilSampler(0.01)
    for run_id in ("run-1", "run-2"):
        sampler.start(run_id, StageTimer())
        wait_for(lambda: sampler._samples)
        assert {s.run_id for s in sampler.stop()} == {run_id}


def test_stop_without_start_is_safe():
    assert PsutilSampler().stop() == []


def test_second_start_is_rejected():
    sampler = PsutilSampler(0.01)
    sampler.start("run-1", StageTimer())
    with pytest.raises(RuntimeError):
        sampler.start("run-2", StageTimer())
    sampler.stop()


def test_sampling_failure_is_reported_by_stop(monkeypatch):
    def broken():
        raise OSError("synthetic")

    monkeypatch.setattr(psutil, "virtual_memory", broken)
    sampler = PsutilSampler(0.01)
    sampler.start("run-1", StageTimer())
    wait_for(lambda: sampler._error is not None)
    with pytest.raises(RuntimeError, match="synthetic"):
        sampler.stop()
    assert sampler.stop() == []


@pytest.mark.parametrize("interval", [0, -1, float("nan"), float("inf")])
def test_invalid_interval(interval):
    with pytest.raises(ValueError):
        PsutilSampler(interval)


# Writer


def test_timings_are_appended_under_one_header(tmp_path, run):
    run.timings = [StageTiming(stage=Stage.RENDER, started_at=NOW, duration_s=1.5)]
    writer = CsvMetricsWriter(tmp_path / "metrics")
    writer.write_timings(run)
    writer.write_timings(run)
    header, rows = read(tmp_path / "metrics/stage_timings.csv")
    assert header == TIMING_COLUMNS and len(rows) == 2
    assert rows[0] == {
        "run_id": run.run_id,
        "scenario_id": "CR07",
        "repetition": "3",
        "mode": "pipeline",
        "stage": "render",
        "started_at": NOW.isoformat(),
        "duration_s": "1.5",
    }


def test_sample_between_stages_has_an_empty_cell(tmp_path):
    CsvMetricsWriter(tmp_path).write_samples([sample(10, 100), sample(20, 200, None)])
    header, rows = read(tmp_path / "resource_samples.csv")
    assert header == SAMPLE_COLUMNS
    assert [row["stage"] for row in rows] == ["render", ""]


def test_result_row(tmp_path, run):
    run.report = ValidationReport.error("boom, with comma\nand newline")
    run.error = run.report.error_detail
    run.time_to_validation_s = 42.5
    run.timings = [StageTiming(stage=Stage.TEARDOWN, started_at=NOW, duration_s=4)]
    run.reporting = ReportingOutcome(status="partial", skipped_targets=["a", "b"])
    CsvMetricsWriter(tmp_path).write_result(run, [sample(10, 100), sample(30, 300)])
    header, (row,) = read(tmp_path / "results.csv")
    assert header == RESULT_COLUMNS
    assert row["expected_verdict"] == "FAIL" and row["actual_verdict"] == "ERROR"
    assert float(row["time_to_validation_s"]) == 42.5 and float(row["teardown_s"]) == 4
    assert (float(row["cpu_peak"]), float(row["cpu_mean"])) == (30, 20)
    assert (float(row["mem_peak_mb"]), float(row["mem_mean_mb"])) == (300, 200)
    assert row["execution_error"] == "boom, with comma\nand newline"
    assert json.loads(row["skipped_targets"]) == ["a", "b"]
    assert row["reporting_status"] == "partial" and row["cleanup_status"] == "not_needed"


def test_baseline_without_report_leaves_unknown_values_empty(tmp_path, run):
    run.context.mode = "baseline_ansible"
    CsvMetricsWriter(tmp_path).write_result(run, [])
    _, (row,) = read(tmp_path / "results.csv")
    for column in ("actual_verdict", "time_to_validation_s", "teardown_s", "cpu_peak", "cpu_mean"):
        assert row[column] == ""


def test_run_without_scenario_context_has_empty_columns(tmp_path, run):
    run.context = RunContext(correlation_id="corr")
    CsvMetricsWriter(tmp_path).write_result(run, [])
    _, (row,) = read(tmp_path / "results.csv")
    assert row["scenario_id"] == row["repetition"] == row["expected_verdict"] == ""


def test_old_file_with_other_columns_is_not_corrupted(tmp_path, run):
    path = tmp_path / "results.csv"
    path.write_text("run_id,other\n", encoding="utf-8")
    with pytest.raises(ValueError, match="other columns"):
        CsvMetricsWriter(tmp_path).write_result(run, [])
    assert path.read_text(encoding="utf-8") == "run_id,other\n"


def test_empty_batches_create_no_file(tmp_path, run):
    writer = CsvMetricsWriter(tmp_path)
    writer.write_samples([])
    writer.write_timings(run)
    assert list(tmp_path.iterdir()) == []
