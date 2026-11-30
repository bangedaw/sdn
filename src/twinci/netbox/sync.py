from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from pynetbox.core.endpoint import Endpoint
from pynetbox.core.response import Record

from twinci.errors import DataContractError


@dataclass
class SyncLog:
    entries: list[tuple[str, str]] = field(default_factory=list)

    def add(self, action: str, label: str) -> None:
        self.entries.append((action, label))

    def changed(self) -> list[tuple[str, str]]:
        return [entry for entry in self.entries if entry[0] != "unchanged"]

    def summary(self) -> str:
        counts = Counter(action for action, _ in self.entries)
        order = ("created", "updated", "deleted", "unchanged")
        return ", ".join(f"{name}={counts.get(name, 0)}" for name in order)


def find_one(endpoint: Endpoint, filters: dict[str, Any]) -> Record | None:
    found = list(endpoint.filter(**filters))
    if len(found) > 1:
        raise DataContractError(f"{endpoint.name} lookup {filters} matched {len(found)} objects")
    return found[0] if found else None


def upsert(
    endpoint: Endpoint,
    filters: dict[str, Any],
    data: dict[str, Any],
    log: SyncLog,
    label: str,
) -> Record:
    record = find_one(endpoint, filters)
    if record is None:
        record = endpoint.create(data)
        log.add("created", label)
        return record
    desired = dict(data)
    if "custom_fields" in desired:
        desired["custom_fields"] = {**(record.custom_fields or {}), **desired["custom_fields"]}
    current = record.serialize()
    for key, value in desired.items():
        if same_members(value, current.get(key)):
            desired[key] = current[key]
    log.add("updated" if record.update(desired) else "unchanged", label)
    return record


def same_members(desired: Any, current: Any) -> bool:
    if not isinstance(desired, list) or not isinstance(current, list):
        return False
    return sorted(map(str, desired)) == sorted(map(str, current))


def delete(record: Record, log: SyncLog, label: str) -> None:
    record.delete()
    log.add("deleted", label)
