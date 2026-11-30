import hashlib
import hmac
from typing import Any

from pydantic import AwareDatetime, BaseModel, ConfigDict, field_validator

from twinci.models.events import NetBoxEvent

SIGNATURE_HEADER = "X-Hook-Signature"

WEBHOOK_OBJECT_TYPES = frozenset(
    {
        "dcim.device",
        "dcim.interface",
        "dcim.cable",
        "ipam.ipaddress",
        "netbox_bgp.bgpsession",
    }
)


def sign(body: bytes, secret: str) -> str:
    return hmac.new(secret.encode("utf-8"), body, hashlib.sha512).hexdigest()


def verify_signature(body: bytes, header: str | None, secret: str) -> bool:
    if not header or not secret:
        return False
    return hmac.compare_digest(sign(body, secret), header.strip().lower())


class _Loose(BaseModel):
    model_config = ConfigDict(extra="ignore")


class WebhookRequestInfo(_Loose):
    id: str | None = None
    user: str | None = None

    @field_validator("id", mode="before")
    @classmethod
    def stringify(cls, value: Any) -> Any:
        return None if value is None else str(value)


class WebhookPayload(_Loose):
    event: str
    timestamp: AwareDatetime
    object_type: str
    username: str | None = None
    request_id: str | None = None
    data: dict[str, Any] | None = None
    request: WebhookRequestInfo | None = None

    @field_validator("request_id", mode="before")
    @classmethod
    def stringify(cls, value: Any) -> Any:
        return None if value is None else str(value)

    def to_event(self) -> NetBoxEvent:
        request = self.request or WebhookRequestInfo()
        object_id = (self.data or {}).get("id")
        if not isinstance(object_id, int) or isinstance(object_id, bool) or object_id < 1:
            object_id = None
        return NetBoxEvent(
            event=self.event,
            timestamp=self.timestamp,
            object_type=self.object_type,
            object_id=object_id,
            user=request.user or self.username,
            request_id=request.id or self.request_id,
        )
