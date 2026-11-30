"""C7/C9: immutable-at-handoff job metadata shared by queue and orchestrator."""

from typing import Literal, Self

from pydantic import AwareDatetime, Field, model_validator

from twinci.models.base import SCHEMA_VERSION, Model, SchemaVersion
from twinci.models.events import NetBoxEvent
from twinci.models.expectations import ValidationExpectations


class RunContext(Model):
    correlation_id: str = Field(min_length=1)
    scenario_id: str | None = None
    repetition: int | None = Field(default=None, ge=1)
    mode: Literal["pipeline", "baseline_ansible", "baseline_manual"] = "pipeline"
    expected_verdict: Literal["PASS", "FAIL"] | None = None

    @model_validator(mode="after")
    def experiment_metadata(self) -> Self:
        if self.scenario_id is not None and (
            self.repetition is None or self.expected_verdict is None
        ):
            raise ValueError("scenario requires repetition and expected_verdict")
        return self


class PipelineJob(Model):
    schema_version: SchemaVersion = SCHEMA_VERSION
    run_id: str = Field(min_length=1)
    created_at: AwareDatetime  # First ingress receipt; not remote NetBox event time.
    trigger: list[NetBoxEvent] = Field(default_factory=list)
    trigger_reason: str | None = None
    context: RunContext
    expectations: ValidationExpectations

    @property
    def validation_started_from(self) -> AwareDatetime:
        return min((event.timestamp for event in self.trigger), default=self.created_at)
