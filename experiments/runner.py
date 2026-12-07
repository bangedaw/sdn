"""Run the M5 scenarios. Nothing else may change NetBox while this is running."""

import argparse
import sys
import uuid
from datetime import UTC, datetime
from pathlib import Path

from twinci.api.app import file_expectations_loader
from twinci.baselines.ansible import AnsibleConfigApplier, BaselineTarget
from twinci.config import Settings
from twinci.errors import ConfigurationError, DataContractError, TwinCIError
from twinci.experiments.runner import (
    BaselineScenarioRunner,
    PipelineApi,
    ScenarioRunner,
    checked,
    completed,
    write_record,
)
from twinci.experiments.scenarios import (
    ChangeApplier,
    Scenario,
    load_scenarios,
    referenced_asns,
)
from twinci.metrics.sampler import PsutilSampler
from twinci.metrics.writer import CsvMetricsWriter
from twinci.netbox.bootstrap import OPERATOR_USERNAME, Reference
from twinci.netbox.client import authenticated_username, connect
from twinci.netbox.golden import cli as golden_cli
from twinci.netbox.sync import SyncLog, find_one, upsert
from twinci.pipeline.composition import build_ansible_baseline

HERE = Path(__file__).resolve().parent
PLAYBOOK = HERE / "baselines/ansible/apply.yml"


def operator_applier(settings: Settings) -> ChangeApplier:
    settings.require_netbox(operator=True)
    api = connect(str(settings.netbox_url), settings.netbox_operator_token.get_secret_value())
    user = authenticated_username(api)
    if user != OPERATOR_USERNAME:
        raise ConfigurationError(f"NETBOX_OPERATOR_TOKEN belongs to {user}")
    return ChangeApplier(api)


def ensure_asns(settings: Settings, scenarios: list[Scenario]) -> None:
    api = connect(str(settings.netbox_url), settings.netbox_token.get_secret_value())
    rir = find_one(api.ipam.rirs, {"slug": Reference(tag=settings.twin_scope_tag).rir})
    if rir is None:
        raise DataContractError("RIR missing; run twinci.netbox.bootstrap first")
    for asn in referenced_asns(scenarios):
        upsert(api.ipam.asns, {"asn": asn}, {"asn": asn, "rir": rir.id}, SyncLog(), f"asn {asn}")


def build_baseline(
    settings: Settings, target_file: Path, reset_netbox, applier: ChangeApplier
) -> BaselineScenarioRunner:
    try:
        target = BaselineTarget.model_validate_json(target_file.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ConfigurationError(f"cannot load baseline target {target_file}: {exc}") from exc
    baseline = build_ansible_baseline(
        settings,
        target=target,
        playbook=PLAYBOOK,
        sampler=PsutilSampler(settings.sampler_interval_s),
        metrics=CsvMetricsWriter(settings.runs_dir / "metrics"),
    )
    resets = settings.runs_dir.resolve() / "baseline-resets"
    ansible = AnsibleConfigApplier(PLAYBOOK)
    return BaselineScenarioRunner(
        reset_netbox=reset_netbox,
        reset_lab=lambda: ansible.apply(target.initial_bundle, target, resets / uuid.uuid4().hex),
        check_supported=lambda: target.check_candidate(baseline.source.fetch()),
        applier=applier,
        baseline=baseline.run,
        expectations=file_expectations_loader(settings.validation_expectations_file)(),
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scenarios", nargs="*", metavar="CRnn", help="default: all")
    parser.add_argument("--mode", choices=("pipeline", "baseline_ansible"), default="pipeline")
    parser.add_argument("--repetitions", type=int, default=5)
    parser.add_argument("--resume", action="store_true", help="skip attempts already recorded")
    parser.add_argument("--api-url", help="default: http://localhost:API_PORT")
    parser.add_argument("--target", type=Path, help="target.json, for baseline_ansible")
    parser.add_argument("--run-timeout", type=float, default=600)
    parser.add_argument("--scenario-dir", type=Path, default=HERE / "scenarios")
    parser.add_argument("--env-file", type=Path, default=Path(".env"))
    args = parser.parse_args(argv)
    if args.repetitions < 1:
        parser.error("--repetitions must be positive")
    if (args.mode == "baseline_ansible") != (args.target is not None):
        parser.error("--target is required by, and only valid for, baseline_ansible")

    reset = checked(lambda: golden_cli(prune=True, argv=["--env-file", str(args.env_file)]))
    failures = 0
    try:
        scenarios = load_scenarios(args.scenario_dir, args.scenarios)
        settings = Settings(_env_file=args.env_file)
        settings.require_netbox()
        api = PipelineApi(args.api_url or f"http://localhost:{settings.api_port}")
        applier = operator_applier(settings)
        if args.mode == "pipeline":
            if not api.is_up():
                raise ConfigurationError(f"pipeline service is not running at {api.url}")
            runner = ScenarioRunner(
                reset=reset, applier=applier, api=api, run_timeout_s=args.run_timeout
            )
        else:
            if api.is_up():
                raise ConfigurationError(f"stop the pipeline at {api.url} during the baseline")
            runner = build_baseline(settings, args.target, reset, applier)
        ensure_asns(settings, scenarios)
        out = settings.runs_dir / "metrics" / "experiment_runs.csv"
        done = completed(out, args.mode) if args.resume else set()
        for repetition in range(1, args.repetitions + 1):
            for scenario in scenarios:
                if (scenario.id, repetition) in done:
                    continue
                record = runner.run(scenario, repetition)
                write_record(out, record)
                print(
                    f"{datetime.now(UTC):%H:%M:%S} {scenario.id} #{repetition} {record.outcome} "
                    f"expected={record.expected_verdict} actual={record.actual_verdict or '-'} "
                    f"run={record.run_id or '-'} {record.error or ''}",
                    flush=True,
                )
                if record.outcome == "error":
                    failures += 1
                    if isinstance(runner, ScenarioRunner):
                        runner.wait_idle(record.started_at)
        reset()
    except TwinCIError as exc:
        print(f"experiment stopped: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    print(f"experiment done, {failures} attempt(s) without a usable result; see {out}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
