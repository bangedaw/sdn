"""Explicit service composition; missing M1-M4 components have no fake defaults."""

from pathlib import Path

from fastapi import FastAPI

from twinci.api.app import create_app
from twinci.baselines.ansible import AnsibleConfigApplier, BaselineTarget
from twinci.baselines.runner import AnsibleBaselineRunner
from twinci.config import Settings
from twinci.errors import ConfigurationError
from twinci.interfaces import MetricsWriter, ProbeFactory, ResourceSampler, Validator
from twinci.lab.containerlab import ContainerlabManager
from twinci.netbox.client import NetBoxClient
from twinci.netbox.fetcher import NetBoxTopologyFetcher
from twinci.netbox.reporter import NetBoxReporter
from twinci.pipeline.orchestrator import PipelineOrchestrator
from twinci.synth.renderer import JinjaLabRenderer


def _configured(settings: Settings) -> Settings:
    snapshot = settings.model_copy(deep=True)
    snapshot.require_netbox()
    snapshot.require_lab()
    return snapshot


def build_pipeline(
    settings: Settings,
    *,
    probe_factory: ProbeFactory,
    validator: Validator,
    sampler: ResourceSampler,
    metrics: MetricsWriter,
) -> PipelineOrchestrator:
    """Wire E3/E4 and P2-P4; constructors perform no API calls or lab operations."""
    if any(value is None for value in (probe_factory, validator, sampler, metrics)):
        raise ConfigurationError("pipeline requires explicit M1-M4 components")
    snapshot = _configured(settings)
    client = NetBoxClient.from_settings(snapshot)
    return PipelineOrchestrator(
        source=NetBoxTopologyFetcher(client, snapshot.twin_scope_tag),
        renderer=JinjaLabRenderer(snapshot.frr_image),
        lab=ContainerlabManager(runs_dir=snapshot.runs_dir),
        probe_factory=probe_factory,
        validator=validator,
        reporter=NetBoxReporter(client, snapshot.twin_scope_tag),
        sampler=sampler,
        metrics=metrics,
        settings=snapshot,
    )


def create_pipeline_app(
    settings: Settings,
    *,
    probe_factory: ProbeFactory,
    validator: Validator,
    sampler: ResourceSampler,
    metrics: MetricsWriter,
) -> FastAPI:
    """Wire the E5 worker to one P4 instance; startup/shutdown belong to lifespan.

    app.state.orchestrator exposes pending_cleanup/cleanup_pending_lab for local
    operator recovery. No new HTTP cleanup endpoint or service is introduced.
    """
    snapshot = settings.model_copy(deep=True)
    snapshot.require_webhook()
    orchestrator = build_pipeline(
        snapshot,
        probe_factory=probe_factory,
        validator=validator,
        sampler=sampler,
        metrics=metrics,
    )
    app = create_app(snapshot, runner=orchestrator.run)
    app.state.orchestrator = orchestrator
    return app


def build_ansible_baseline(
    settings: Settings,
    *,
    target: BaselineTarget,
    playbook: Path,
    sampler: ResourceSampler,
    metrics: MetricsWriter,
) -> AnsibleBaselineRunner:
    """Wire live E3/P2/P5/M4 for an already prepared target, without deploying it.

    Deliberately has no reporter, validator or ingress worker. The experiment
    controller calls run(job) with baseline_ansible metadata, outside pipeline.
    """
    if sampler is None or metrics is None:
        raise ConfigurationError("measured baseline requires explicit M4 sampler and writer")
    snapshot = _configured(settings)
    return AnsibleBaselineRunner(
        source=NetBoxTopologyFetcher(NetBoxClient.from_settings(snapshot), snapshot.twin_scope_tag),
        renderer=JinjaLabRenderer(snapshot.frr_image),
        target=target,
        applier=AnsibleConfigApplier(playbook),
        sampler=sampler,
        metrics=metrics,
        settings=snapshot,
    )
