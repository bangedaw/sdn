"""C8: the single definition of StageTiming; no imports from report/jobs."""

from enum import StrEnum

from pydantic import AwareDatetime

from twinci.models.base import Model, NonNegative, Percentage


class Stage(StrEnum):
    QUEUE_WAIT = "queue_wait"
    API_FETCH = "api_fetch"
    RENDER = "render"
    LAB_DEPLOY = "lab_deploy"
    BGP_CONVERGENCE = "bgp_convergence"
    TEST_EXEC = "test_exec"
    REPORT = "report"
    TEARDOWN = "teardown"
    CONFIG_APPLY = "config_apply"  # P5 only; never a routing-validation stage.


class StageTiming(Model):
    stage: Stage
    started_at: AwareDatetime
    duration_s: NonNegative


class ResourceSample(Model):
    run_id: str
    ts: AwareDatetime
    stage: Stage | None  # None means between stages, serialized as an empty CSV cell.
    cpu_percent: Percentage
    mem_used_mb: NonNegative
    mem_percent: Percentage
