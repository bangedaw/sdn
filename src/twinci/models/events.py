from typing import Literal

from pydantic import AwareDatetime, Field

from twinci.models.base import Model


class NetBoxEvent(Model):
    event: Literal["created", "updated", "deleted"]
    timestamp: AwareDatetime
    object_type: str
    object_id: int | None = Field(default=None, gt=0)
    user: str | None = None
    request_id: str | None = None
