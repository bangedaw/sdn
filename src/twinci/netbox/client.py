from typing import Any

import pynetbox
import requests

from twinci.config import Settings
from twinci.errors import ConfigurationError, NetBoxUnavailableError


def connect(url: str, token: str) -> pynetbox.api:
    if not token:
        raise ConfigurationError("a NetBox API token is required")
    return pynetbox.api(str(url).rstrip("/"), token=token)


OBJECT_PATHS = {
    "dcim.device": "dcim/devices/",
    "dcim.interface": "dcim/interfaces/",
    "dcim.cable": "dcim/cables/",
    "ipam.ipaddress": "ipam/ip-addresses/",
    "netbox_bgp.bgpsession": "plugins/bgp/session/",
}


class ObjectNotFound(LookupError):
    pass


def _request(
    api: pynetbox.api,
    method: str,
    path: str,
    *,
    params: dict[str, Any] | None = None,
    body: dict[str, Any] | None = None,
) -> dict[str, Any]:
    url = path if path.startswith("http") else f"{api.base_url}/{path.lstrip('/')}"
    headers = {"Accept": "application/json", "Authorization": f"Bearer {api.token}"}
    try:
        response = api.http_session.request(
            method, url, params=params, json=body, headers=headers, timeout=30
        )
    except requests.RequestException as exc:
        raise NetBoxUnavailableError(f"cannot reach NetBox at {api.base_url}: {exc}") from exc
    if response.status_code in (401, 403):
        raise ConfigurationError(f"NetBox rejected the token ({response.status_code}) for {url}")
    if response.status_code == 404:
        raise ObjectNotFound(f"NetBox returned 404 for {method} {url}")
    if response.status_code >= 500:
        raise NetBoxUnavailableError(f"NetBox returned {response.status_code} for {url}")
    response.raise_for_status()
    return response.json()


def _get(api: pynetbox.api, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    return _request(api, "GET", path, params=params)


def authenticated_username(api: pynetbox.api) -> str:
    return _get(api, "authentication-check/")["username"]


def netbox_status(api: pynetbox.api) -> dict[str, Any]:
    return _get(api, "status/")


def fetch_all(api: pynetbox.api, path: str, params: dict[str, Any] | None = None) -> list[dict]:
    query = {"limit": 1000, **(params or {})}
    page = _get(api, path, query)
    results = list(page["results"])
    while page.get("next"):
        page = _get(api, page["next"])
        results.extend(page["results"])
    return results


class NetBoxClient:
    def __init__(self, api: pynetbox.api) -> None:
        self.api = api

    @classmethod
    def from_settings(cls, settings: Settings) -> "NetBoxClient":
        settings.require_netbox()
        return cls(connect(str(settings.netbox_url), settings.netbox_token.get_secret_value()))

    def devices(self, tag: str) -> list[dict]:
        return fetch_all(self.api, "dcim/devices/", {"tag": tag, "status": "active"})

    def interfaces(self, device_ids: list[int]) -> list[dict]:
        return self._scoped("dcim/interfaces/", device_ids)

    def ip_addresses(self, device_ids: list[int]) -> list[dict]:
        return self._scoped("ipam/ip-addresses/", device_ids)

    def cables(self, device_ids: list[int]) -> list[dict]:
        return self._scoped("dcim/cables/", device_ids)

    def bgp_sessions(self, device_ids: list[int]) -> list[dict]:
        return self._scoped("plugins/bgp/session/", device_ids)

    def get_object(self, object_type: str, object_id: int) -> dict:
        return _get(self.api, f"{OBJECT_PATHS[object_type]}{object_id}/")

    def set_custom_fields(self, device_id: int, fields: dict[str, Any]) -> dict:
        return _request(
            self.api, "PATCH", f"dcim/devices/{device_id}/", body={"custom_fields": fields}
        )

    def add_journal(self, object_type: str, object_id: int, kind: str, comments: str) -> dict:
        body = {
            "assigned_object_type": object_type,
            "assigned_object_id": object_id,
            "kind": kind,
            "comments": comments,
        }
        return _request(self.api, "POST", "extras/journal-entries/", body=body)

    def _scoped(self, path: str, device_ids: list[int]) -> list[dict]:
        if not device_ids:
            return []
        return fetch_all(self.api, path, {"device_id": sorted(device_ids)})
