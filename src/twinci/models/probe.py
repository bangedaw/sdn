from ipaddress import IPv4Address, IPv4Network
from typing import Self

from pydantic import Field, model_validator

from twinci.models.base import ASN, Model


class BgpPeerState(Model):
    peer_ip: IPv4Address
    remote_asn: ASN | None = None
    state: str
    prefixes_received: int | None = Field(default=None, ge=0)


class RouteEntry(Model):
    prefix: IPv4Network
    protocol: str
    selected: bool


class PingResult(Model):
    src_node: str
    dst: IPv4Address
    sent: int = Field(ge=0)
    received: int = Field(ge=0)

    @model_validator(mode="after")
    def packet_counts(self) -> Self:
        if self.received > self.sent:
            raise ValueError("received cannot exceed sent")
        return self

    @property
    def loss_pct(self) -> float:
        return 100.0 * (self.sent - self.received) / self.sent if self.sent else 100.0
