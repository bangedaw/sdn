from collections import defaultdict
from collections.abc import Callable
from datetime import UTC, datetime
from ipaddress import IPv4Interface
from typing import Any, Protocol

from pydantic import ValidationError

from twinci.errors import DataContractError
from twinci.models.ir import BgpSession, Endpoint, Interface, Link, Node, Topology


class NetBoxReader(Protocol):
    def devices(self, tag: str) -> list[dict]: ...
    def interfaces(self, device_ids: list[int]) -> list[dict]: ...
    def ip_addresses(self, device_ids: list[int]) -> list[dict]: ...
    def cables(self, device_ids: list[int]) -> list[dict]: ...
    def bgp_sessions(self, device_ids: list[int]) -> list[dict]: ...


def _value(field: Any) -> Any:
    return field.get("value") if isinstance(field, dict) else field


def _brief(exc: ValidationError) -> str:
    return "; ".join(
        f"{'.'.join(str(part) for part in error['loc']) or 'value'}: {error['msg']}"
        for error in exc.errors(include_url=False)
    )


class NetBoxTopologyFetcher:
    def __init__(
        self,
        client: NetBoxReader,
        scope_tag: str = "twin",
        *,
        role: str = "router",
        platform: str = "frr",
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.client = client
        self.scope_tag = scope_tag
        self.role = role
        self.platform = platform
        self.now = now

    def fetch(self) -> Topology:
        try:
            return self._fetch()
        except ValidationError as exc:
            raise DataContractError(f"topology violates C2: {_brief(exc)}") from exc
        except (KeyError, TypeError, ValueError) as exc:
            raise DataContractError(f"unexpected NetBox payload: {exc!r}") from exc

    def _fetch(self) -> Topology:
        devices = {d["id"]: d for d in self.client.devices(self.scope_tag)}
        if not devices:
            raise DataContractError(f"no active device tagged {self.scope_tag!r}")
        for device in devices.values():
            self._check_device(device)
        ids = sorted(devices)
        names = {device_id: devices[device_id]["name"] for device_id in ids}

        interfaces = {
            i["id"]: i for i in self.client.interfaces(ids) if i["device"]["id"] in devices
        }
        ips = self._ips(interfaces, names)
        sessions = [
            s
            for s in self.client.bgp_sessions(ids)
            if s.get("device") and s["device"]["id"] in devices and _value(s["status"]) == "active"
        ]
        nodes = [self._node(devices[device_id], interfaces, ips, sessions) for device_id in ids]
        links = [self._link(cable, interfaces, names) for cable in self.client.cables(ids)]
        owners = {
            ip["id"]: names[interfaces[ip["assigned_object_id"]]["device"]["id"]]
            for ip in ips.values()
        }
        bgp = [self._session(s, names, owners) for s in sessions]
        return Topology(
            scope_tag=self.scope_tag,
            fetched_at=self.now(),
            nodes=nodes,
            links=links,
            bgp_sessions=bgp,
        )

    def _check_device(self, device: dict) -> None:
        role = (device.get("role") or {}).get("slug")
        platform = (device.get("platform") or {}).get("slug")
        if role != self.role or platform != self.platform:
            raise DataContractError(
                f"device {device['name']} must have role {self.role} and platform "
                f"{self.platform}, got role {role} and platform {platform}"
            )
        if not (device.get("site") or {}).get("slug"):
            raise DataContractError(f"device {device['name']} has no site")

    def _ips(self, interfaces: dict[int, dict], names: dict[int, str]) -> dict[int, dict]:
        selected: dict[int, dict] = {}
        per_interface: dict[int, list[str]] = defaultdict(list)
        for ip in self.client.ip_addresses(sorted(names)):
            if ip.get("assigned_object_type") != "dcim.interface":
                continue
            if ip.get("assigned_object_id") not in interfaces or _value(ip["family"]) != 4:
                continue
            selected[ip["id"]] = ip
            per_interface[ip["assigned_object_id"]].append(ip["address"])
        for interface_id, addresses in per_interface.items():
            if len(addresses) > 1:
                interface = interfaces[interface_id]
                owner = names[interface["device"]["id"]]
                raise DataContractError(
                    f"{owner}:{interface['name']} has {len(addresses)} IPv4 addresses "
                    f"{sorted(addresses)}; C1 allows one"
                )
        return selected

    def _node(
        self,
        device: dict,
        interfaces: dict[int, dict],
        ips: dict[int, dict],
        sessions: list[dict],
    ) -> Node:
        name = device["name"]
        address = {ip["assigned_object_id"]: ip["address"] for ip in ips.values()}
        own = [i for i in interfaces.values() if i["device"]["id"] == device["id"]]
        local_asns = {s["local_as"]["asn"] for s in sessions if s["device"]["id"] == device["id"]}
        if len(local_asns) != 1:
            detail = "no active BGP session" if not local_asns else f"local_as {sorted(local_asns)}"
            raise DataContractError(f"device {name} needs exactly one local ASN, found {detail}")
        loopback = next((address.get(i["id"]) for i in own if i["name"] == "lo"), None)
        if loopback is None:
            raise DataContractError(f"device {name} needs interface lo with one /32 address")
        try:
            return Node(
                name=name,
                site=device["site"]["slug"],
                asn=local_asns.pop(),
                loopback=loopback,
                default_originate=bool(
                    (device.get("custom_fields") or {}).get("twin_default_originate")
                ),
                interfaces=[Interface(name=i["name"], ipv4=address.get(i["id"])) for i in own],
            )
        except ValidationError as exc:
            raise DataContractError(f"device {name} violates C1: {_brief(exc)}") from exc

    def _link(self, cable: dict, interfaces: dict[int, dict], names: dict[int, str]) -> Link:
        ends = []
        for side in ("a_terminations", "b_terminations"):
            terminations = cable.get(side) or []
            if len(terminations) != 1:
                raise DataContractError(
                    f"cable #{cable['id']} needs one termination per side, got {len(terminations)}"
                )
            termination = terminations[0]
            interface = interfaces.get(termination["object_id"])
            if termination["object_type"] != "dcim.interface" or interface is None:
                raise DataContractError(
                    f"cable #{cable['id']} connects outside the twin scope "
                    f"({termination['object_type']} #{termination['object_id']})"
                )
            ends.append(
                Endpoint(node=names[interface["device"]["id"]], interface=interface["name"])
            )
        return Link(a=ends[0], b=ends[1])

    def _session(self, session: dict, names: dict[int, str], owners: dict[int, str]) -> BgpSession:
        node = names[session["device"]["id"]]
        local_ip = IPv4Interface(session["local_address"]["address"]).ip
        remote_ip = IPv4Interface(session["remote_address"]["address"]).ip
        return BgpSession(
            name=session.get("name") or f"{node}-{remote_ip}",
            node=node,
            local_ip=local_ip,
            local_asn=session["local_as"]["asn"],
            remote_ip=remote_ip,
            remote_asn=session["remote_as"]["asn"],
            remote_node=owners.get(session["remote_address"]["id"]),
        )
