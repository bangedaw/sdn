"""M5: C9 scenario files and how their changes are applied to NetBox."""

from collections.abc import Iterator
from pathlib import Path
from typing import Any, Literal, Self

import pynetbox
import yaml
from pydantic import Field, ValidationError, model_validator
from pynetbox.core.endpoint import Endpoint
from pynetbox.core.response import Record

from twinci.errors import DataContractError
from twinci.models.base import Model
from twinci.netbox.sync import find_one

REF = "$ref"
NONCE = "{nonce}"
# NetBox endpoints whose changes reach the pipeline through the C7 Event Rule.
WEBHOOK_ENDPOINTS = frozenset(
    {
        "dcim.devices",
        "dcim.interfaces",
        "dcim.cables",
        "ipam.ip_addresses",
        "plugins.bgp.session",
    }
)
EndpointPath = Literal[
    "dcim.cables",
    "dcim.device_roles",
    "dcim.device_types",
    "dcim.devices",
    "dcim.interfaces",
    "dcim.platforms",
    "dcim.sites",
    "extras.tags",
    "ipam.asns",
    "ipam.ip_addresses",
    "plugins.bgp.session",
]


class Reference(Model):
    """`$ref`: find exactly one object and use one of its fields (default: id)."""

    endpoint: EndpointPath
    lookup: dict[str, Any] = Field(min_length=1)
    field: str = "id"


class Change(Model):
    op: Literal["create", "update", "delete"]
    endpoint: EndpointPath
    lookup: dict[str, Any] | None = None
    data: dict[str, Any] | None = None

    @model_validator(mode="after")
    def arguments(self) -> Self:
        if (self.lookup is not None) != (self.op != "create"):
            raise ValueError("update and delete require lookup; create forbids it")
        if (self.data is not None) != (self.op != "delete"):
            raise ValueError("create and update require data; delete forbids it")
        if self.endpoint not in WEBHOOK_ENDPOINTS:
            raise ValueError(f"changes to {self.endpoint} never trigger the pipeline")
        for _ in references([self.lookup, self.data]):
            pass  # Parsing every $ref rejects malformed ones when the file is loaded.
        return self


class Scenario(Model):
    id: str = Field(pattern=r"^CR\d{2}$")
    title: str = Field(min_length=1)
    faulty: bool
    fault_class: Literal["duplicate_ip", "wrong_asn", "no_default_route", "none"]
    expected_verdict: Literal["PASS", "FAIL"]
    changes: list[Change] = Field(min_length=1)

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if self.faulty != (self.expected_verdict == "FAIL"):
            raise ValueError("expected_verdict must be FAIL exactly for faulty scenarios")
        if self.faulty != (self.fault_class != "none"):
            raise ValueError("fault_class must be none exactly for valid scenarios")
        return self


def references(value: Any) -> Iterator[Reference]:
    """Every `$ref` inside a lookup or data value, including nested ones."""
    if isinstance(value, dict):
        if REF in value:
            if len(value) != 1:
                raise ValueError("$ref cannot be combined with other keys")
            reference = Reference.model_validate(value[REF])
            yield reference
            yield from references(reference.lookup)
        else:
            for item in value.values():
                yield from references(item)
    elif isinstance(value, list):
        for item in value:
            yield from references(item)


def load_scenario(path: Path) -> Scenario:
    try:
        scenario = Scenario.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    except (OSError, yaml.YAMLError, ValidationError) as exc:
        raise DataContractError(f"invalid scenario {path}: {exc}") from exc
    if scenario.id != path.stem:
        raise DataContractError(f"{path} contains scenario {scenario.id}")
    return scenario


def load_scenarios(directory: Path, ids: list[str] | None = None) -> list[Scenario]:
    paths = sorted(directory.glob("CR*.yaml"))
    if ids:
        missing = sorted(set(ids) - {path.stem for path in paths})
        if missing:
            raise DataContractError(f"unknown scenario {', '.join(missing)} in {directory}")
        paths = [path for path in paths if path.stem in ids]
    if not paths:
        raise DataContractError(f"no scenario found in {directory}")
    return [load_scenario(path) for path in paths]


def referenced_asns(scenarios: list[Scenario]) -> list[int]:
    """ASNs used by scenarios. They are outside the webhook scope and survive resets."""
    found = set()
    for scenario in scenarios:
        for change in scenario.changes:
            for reference in references([change.lookup, change.data]):
                if reference.endpoint == "ipam.asns":
                    found.add(reference.lookup["asn"])
    return sorted(found)


class ChangeApplier:
    """Apply changes as the operator and collect the NetBox request IDs they cause."""

    def __init__(self, api: pynetbox.api) -> None:
        self.api = api
        self._request_ids: list[str] = []
        api.http_session.hooks["response"].append(self._capture)

    def apply(self, changes: list[Change], nonce: str) -> list[str]:
        self._request_ids = []
        for number, change in enumerate(changes, 1):
            before = len(self._request_ids)
            try:
                self._apply(change, nonce)
            except (DataContractError, pynetbox.RequestError) as exc:
                raise DataContractError(
                    f"change {number} ({change.op} {change.endpoint}) failed: {exc}"
                ) from exc
            if len(self._request_ids) == before:
                # No effect means no event, so the run would never be correlated.
                raise DataContractError(
                    f"change {number} ({change.op} {change.endpoint}) changed nothing "
                    "or NetBox sent no X-Request-ID"
                )
        return list(self._request_ids)

    def _capture(self, response: Any, *args: Any, **kwargs: Any) -> None:
        request_id = response.headers.get("X-Request-ID")
        if response.request.method != "GET" and response.ok and request_id:
            self._request_ids.append(request_id)

    def _apply(self, change: Change, nonce: str) -> None:
        endpoint = self._endpoint(change.endpoint)
        data = self._resolve(change.data, nonce)
        if change.op == "create":
            endpoint.create(data)
            return
        record = self._find(change.endpoint, self._resolve(change.lookup, nonce))
        if change.op == "delete":
            record.delete()
            return
        if "custom_fields" in data:
            data["custom_fields"] = {**(record.custom_fields or {}), **data["custom_fields"]}
        record.update(data)

    def _endpoint(self, path: str) -> Endpoint:
        target: Any = self.api
        for part in path.split("."):
            target = getattr(target, part)
        return target

    def _find(self, path: str, lookup: dict[str, Any]) -> Record:
        record = find_one(self._endpoint(path), lookup)
        if record is None:
            raise DataContractError(f"{path} {lookup} not found")
        return record

    def _resolve(self, value: Any, nonce: str) -> Any:
        if isinstance(value, str):
            return value.replace(NONCE, nonce)
        if isinstance(value, list):
            return [self._resolve(item, nonce) for item in value]
        if not isinstance(value, dict):
            return value
        if REF not in value:
            return {key: self._resolve(item, nonce) for key, item in value.items()}
        reference = Reference.model_validate(value[REF])
        found: Any = self._find(reference.endpoint, self._resolve(reference.lookup, nonce))
        for part in reference.field.split("."):
            found = getattr(found, part, None)
        if found is None:
            raise DataContractError(
                f"{reference.endpoint} {reference.lookup}: no {reference.field}"
            )
        return found
