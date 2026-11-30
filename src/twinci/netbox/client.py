from typing import Any

import pynetbox
import requests

from twinci.config import Settings
from twinci.errors import ConfigurationError, NetBoxUnavailableError


def connect(url: str, token: str) -> pynetbox.api:
    if not token:
        raise ConfigurationError("a NetBox API token is required")
    return pynetbox.api(str(url).rstrip("/"), token=token)


def _get(api: pynetbox.api, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    url = path if path.startswith("http") else f"{api.base_url}/{path.lstrip('/')}"
    headers = {"Accept": "application/json", "Authorization": f"Bearer {api.token}"}
    try:
        response = api.http_session.get(url, params=params, headers=headers, timeout=30)
    except requests.RequestException as exc:
        raise NetBoxUnavailableError(f"cannot reach NetBox at {api.base_url}: {exc}") from exc
    if response.status_code in (401, 403):
        raise ConfigurationError(f"NetBox rejected the token ({response.status_code}) for {url}")
    if response.status_code >= 500:
        raise NetBoxUnavailableError(f"NetBox returned {response.status_code} for {url}")
    response.raise_for_status()
    return response.json()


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

    def _scoped(self, path: str, device_ids: list[int]) -> list[dict]:
        if not device_ids:
            return []
        return fetch_all(self.api, path, {"device_id": sorted(device_ids)})
