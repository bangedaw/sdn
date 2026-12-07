"""I1 entrypoint: the composed pipeline with the real M1-M4 components.

uvicorn twinci.runtime:create_runtime_app --factory --host 0.0.0.0 --port 8001
"""

from fastapi import FastAPI

from twinci.config import Settings
from twinci.metrics.sampler import PsutilSampler
from twinci.metrics.writer import CsvMetricsWriter
from twinci.pipeline.composition import create_pipeline_app
from twinci.validation.checks import default_checks
from twinci.validation.probe import FrrProbe
from twinci.validation.runner import ValidationRunner


def create_runtime_app(settings: Settings | None = None) -> FastAPI:
    settings = settings if settings is not None else Settings()
    return create_pipeline_app(
        settings,
        probe_factory=FrrProbe,
        validator=ValidationRunner(default_checks(settings.ping_count)),
        sampler=PsutilSampler(settings.sampler_interval_s),
        metrics=CsvMetricsWriter(settings.runs_dir / "metrics"),
    )
