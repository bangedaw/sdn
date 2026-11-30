import logging
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException, Request, status
from fastapi.responses import JSONResponse
from pydantic import AwareDatetime, Field, ValidationError

from twinci.api.queue import JobQueue, JobRunner
from twinci.api.webhook import WEBHOOK_OBJECT_TYPES, WebhookPayload, verify_signature
from twinci.config import Settings
from twinci.errors import ConfigurationError
from twinci.models.base import Model
from twinci.models.expectations import ValidationExpectations
from twinci.models.jobs import RunContext
from twinci.models.report import PipelineRun

logger = logging.getLogger(__name__)

ExpectationsLoader = Callable[[], ValidationExpectations]


class ManualRunRequest(Model):
    reason: str = Field(min_length=1)
    context: RunContext | None = None
    expectations: ValidationExpectations | None = None


def file_expectations_loader(path: Path) -> ExpectationsLoader:
    def load() -> ValidationExpectations:
        try:
            return ValidationExpectations.model_validate_json(path.read_bytes())
        except (OSError, ValidationError) as exc:
            raise ConfigurationError(f"cannot load validation expectations from {path}") from exc

    return load


def create_app(
    settings: Settings,
    queue: JobQueue | None = None,
    *,
    runner: JobRunner | None = None,
    expectations_loader: ExpectationsLoader | None = None,
    object_types: frozenset[str] = WEBHOOK_OBJECT_TYPES,
) -> FastAPI:
    settings.require_webhook()
    secret = settings.webhook_secret.get_secret_value()
    queue = queue or JobQueue(settings.debounce_s)
    load_expectations = expectations_loader or file_expectations_loader(
        settings.validation_expectations_file
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        if runner is not None:
            queue.start_worker(runner)
        try:
            yield
        finally:
            if runner is not None:
                queue.stop_worker()

    app = FastAPI(title="twinci ingress", lifespan=lifespan)
    app.state.queue = queue

    def expectations() -> ValidationExpectations:
        try:
            return load_expectations()
        except ConfigurationError as exc:
            logger.error("%s", exc)
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc

    @app.post("/webhook/netbox")
    async def post_webhook(
        request: Request,
        x_hook_signature: str | None = Header(default=None),
    ) -> JSONResponse:
        body = await request.body()
        if not verify_signature(body, x_hook_signature, secret):
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid webhook signature")
        try:
            event = WebhookPayload.model_validate_json(body).to_event()
        except ValidationError as exc:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                exc.errors(include_url=False, include_context=False),
            ) from exc
        if event.user == settings.ci_username:
            return JSONResponse({"accepted": False, "reason": "ignored_user"})
        if event.object_type not in object_types:
            return JSONResponse({"accepted": False, "reason": "out_of_scope"})
        result = queue.submit(event, expectations())
        logger.info(
            "accepted %s %s#%s by %s into %s (coalesced=%s)",
            event.event,
            event.object_type,
            event.object_id,
            event.user,
            result.run_id,
            result.coalesced,
        )
        return JSONResponse(
            {"accepted": True, "run_id": result.run_id, "coalesced": result.coalesced},
            status_code=status.HTTP_202_ACCEPTED,
        )

    @app.post("/runs", status_code=status.HTTP_202_ACCEPTED)
    def post_run(body: ManualRunRequest) -> dict[str, str]:
        run_id = queue.submit_manual(
            body.reason,
            body.expectations or expectations(),
            body.context,
        )
        return {"run_id": run_id}

    @app.get("/runs")
    def get_runs(triggered_after: AwareDatetime | None = None) -> list[PipelineRun]:
        return queue.runs(triggered_after)

    @app.get("/runs/{run_id}")
    def get_run(run_id: str) -> PipelineRun:
        run = queue.get(run_id)
        if run is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "run not found")
        return run

    @app.get("/health")
    def health() -> dict[str, object]:
        return {"status": "ok", "queue_depth": queue.depth}

    return app


def create_default_app() -> FastAPI:
    return create_app(Settings())
