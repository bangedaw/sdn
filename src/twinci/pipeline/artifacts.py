"""Shared local artifact handling for P4 and P5; no metrics implementation."""

import logging
import os
import re
import tempfile
from pathlib import Path

from pydantic import BaseModel

from twinci.models.report import PipelineRun

logger = logging.getLogger(__name__)


def exception_detail(exc: BaseException) -> str:
    return f"{type(exc).__name__}: {exc}"


def record_metrics_error(run: PipelineRun, label: str, exc: BaseException) -> None:
    detail = f"{label}: {exception_detail(exc)}"
    run.metrics_error = f"{run.metrics_error}\n{detail}" if run.metrics_error else detail
    logger.warning("run %s %s", run.run_id, detail)


def storage_key(run_id: str) -> str:
    """Injective portable name, preserving canonical queue IDs without truncation."""
    if re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", run_id) is None or run_id.startswith("encoded-"):
        return "encoded-" + run_id.encode("utf-8").hex()
    return run_id


def save_snapshot(run: PipelineRun, path: Path, model: BaseModel | None) -> None:
    """Atomically replace only our run's JSON file; no recursive deletion."""
    temporary: Path | None = None
    try:
        if model is None:
            raise ValueError("cannot persist a missing report")
        payload = model.model_dump_json(indent=2) + "\n"
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            dir=path.parent,
            prefix=f".{path.stem}-",
            suffix=".tmp",
            delete=False,
        ) as stream:
            temporary = Path(stream.name)
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except Exception as exc:
        record_metrics_error(run, f"persistence.{path.name}", exc)
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                logger.warning("cannot remove temporary artifact %s", temporary, exc_info=True)
