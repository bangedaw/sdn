"""M6 stopwatch: follow manual_runbook.md and press Enter when a step is finished.

Nothing is written unless the attempt is completed, so Ctrl+C discards it.
"""

import argparse
import uuid
from datetime import UTC, datetime
from pathlib import Path

from twinci.api.app import file_expectations_loader
from twinci.config import Settings
from twinci.experiments.scenarios import load_scenarios
from twinci.metrics.writer import CsvMetricsWriter
from twinci.models.jobs import RunContext
from twinci.models.metrics import Stage
from twinci.models.report import (
    CheckResult,
    CleanupStatus,
    ConvergenceResult,
    PipelineRun,
    ReportingOutcome,
    ReportingStatus,
    RunStatus,
    Status,
    ValidationReport,
)
from twinci.pipeline.timing import StageTimer
from twinci.validation.checks import default_checks

SCENARIOS = Path(__file__).resolve().parents[1] / "scenarios"
STEPS = {
    Stage.API_FETCH: "read the changed data in the NetBox UI and write it down",
    Stage.RENDER: "edit topology.clab.yml and the frr.conf files by hand",
    Stage.LAB_DEPLOY: "containerlab deploy, until every container is running",
    Stage.BGP_CONVERGENCE: "wait until the BGP sessions are up, or 90 seconds have passed",
    Stage.TEST_EXEC: "perform the four checks by hand",
    Stage.REPORT: "write the result into a NetBox journal entry",
    Stage.TEARDOWN: "containerlab destroy --cleanup",
}


def yes(question: str) -> bool:
    while True:
        answer = input(f"{question} [y/n] ").strip().lower()
        if answer in ("y", "n"):
            return answer == "y"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scenario", metavar="CRnn")
    parser.add_argument("repetition", type=int)
    parser.add_argument("--env-file", type=Path, default=Path(".env"))
    args = parser.parse_args(argv)
    (scenario,) = load_scenarios(SCENARIOS, [args.scenario])
    settings = Settings(_env_file=args.env_file)
    expectations = file_expectations_loader(settings.validation_expectations_file)()

    print(f"{scenario.id}: {scenario.title}")
    input("The change is in NetBox and the runbook is open. Enter starts the clock... ")
    started = datetime.now(UTC)
    timer = StageTimer()
    checks: list[CheckResult] = []
    converged = False
    reported_at = started
    for stage, instruction in STEPS.items():
        print(f"\n[{stage.value}] {instruction}")
        with timer.stage(stage):
            input("  Enter when done... ")
        if stage == Stage.BGP_CONVERGENCE:
            converged = yes("  All sessions Established?")
        elif stage == Stage.TEST_EXEC:
            for check in default_checks():
                status = Status.PASS if yes(f"  {check.check_id} passed?") else Status.FAIL
                checks.append(
                    CheckResult(
                        check_id=check.check_id,
                        node="*",
                        target="manual",
                        status=status,
                        detail="observed by hand",
                    )
                )
        elif stage == Stage.REPORT:
            reported_at = datetime.now(UTC)

    durations = {timing.stage: timing.duration_s for timing in timer.timings()}
    failed = any(check.status == Status.FAIL for check in checks)
    run = PipelineRun(
        run_id=f"manual-{started:%Y%m%dt%H%M%Sz}-{uuid.uuid4().hex[:8]}",
        created_at=started,
        started_at=started,
        finished_at=datetime.now(UTC),
        trigger_reason=f"{scenario.id} manual repetition {args.repetition}",
        context=RunContext(
            correlation_id=uuid.uuid4().hex,
            scenario_id=scenario.id,
            repetition=args.repetition,
            mode="baseline_manual",
            expected_verdict=scenario.expected_verdict,
        ),
        expectations=expectations,
        status=RunStatus.DONE,
        report=ValidationReport(
            verdict=Status.FAIL if failed else Status.PASS,
            checks=checks,
            convergence=ConvergenceResult(
                converged=converged,
                timed_out=not converged,
                duration_s=durations[Stage.BGP_CONVERGENCE],
            ),
        ),
        timings=timer.timings(),
        time_to_validation_s=(reported_at - started).total_seconds(),
        reporting=ReportingOutcome(status=ReportingStatus.SUCCEEDED),
        cleanup_status=CleanupStatus.SUCCEEDED,
    )
    writer = CsvMetricsWriter(settings.runs_dir / "metrics")
    writer.write_timings(run)
    writer.write_result(run, [])
    print(f"\nrecorded {run.run_id}: {run.report.verdict.value}, {run.time_to_validation_s:.0f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
