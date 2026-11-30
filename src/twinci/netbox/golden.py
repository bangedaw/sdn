import argparse
import sys
from dataclasses import dataclass
from ipaddress import IPv4Address
from pathlib import Path

import pynetbox
from pydantic import ValidationError
from pynetbox.core.response import Record

from twinci.config import Settings
from twinci.errors import DataContractError, TwinCIError
from twinci.models.ir import Topology
from twinci.netbox.bootstrap import Reference
from twinci.netbox.client import authenticated_username, connect
from twinci.netbox.sync import SyncLog, delete, find_one, upsert


def load_topology(path: Path) -> Topology:
    try:
        return Topology.model_validate_json(path.read_bytes())
    except (OSError, ValidationError) as exc:
        raise DataContractError(f"cannot load golden topology from {path}: {exc}") from exc


def interface_type(name: str) -> str:
    return "virtual" if name == "lo" else "1000base-t"


def asns_of(topo: Topology) -> list[int]:
    found = {node.asn for node in topo.nodes}
    for session in topo.bgp_sessions:
        found.update((session.local_asn, session.remote_asn))
    return sorted(found)


def cable_interface_ids(cable: Record) -> frozenset[int]:
    raw = dict(cable)
    ids = set()
    for side in ("a_terminations", "b_terminations"):
        for termination in raw.get(side) or []:
            if termination.get("object_type") == "dcim.interface":
                ids.add(termination["object_id"])
    return frozenset(ids)


@dataclass
class _Scope:
    devices: dict[str, Record]
    interfaces: dict[tuple[str, str], Record]
    ips: dict[tuple[str, str], Record]


class GoldenSync:
    def __init__(self, api: pynetbox.api, topo: Topology, ref: Reference) -> None:
        self.api = api
        self.topo = topo
        self.ref = ref
        self.log = SyncLog()
        self.sites: dict[str, int] = {}

    def apply(self, *, prune: bool) -> SyncLog:
        self.sites = self._sites()
        sites = self.sites
        asns = self._asns()
        scope = _Scope(devices=self._devices(sites), interfaces={}, ips={})
        if prune:
            self._prune_sessions(scope)
            self._prune_devices(scope)
        self._interfaces(scope)
        extra_ips = self._ips(scope)
        self._cables(scope, prune=prune)
        self._sessions(scope, asns)
        if prune:
            for label, record in extra_ips:
                delete(record, self.log, label)
            self._prune_interfaces(scope)
        return self.log

    def _sites(self) -> dict[str, int]:
        ids = {}
        for slug in sorted({node.site for node in self.topo.nodes}):
            site = upsert(
                self.api.dcim.sites,
                {"slug": slug},
                {"name": slug, "slug": slug, "status": "active"},
                self.log,
                f"site {slug}",
            )
            ids[slug] = site.id
        return ids

    def _asns(self) -> dict[int, int]:
        rir = find_one(self.api.ipam.rirs, {"slug": self.ref.rir})
        if rir is None:
            raise DataContractError(f"RIR {self.ref.rir} missing; run bootstrap first")
        ids = {}
        for asn in asns_of(self.topo):
            record = upsert(
                self.api.ipam.asns,
                {"asn": asn},
                {"asn": asn, "rir": rir.id},
                self.log,
                f"asn {asn}",
            )
            ids[asn] = record.id
        return ids

    def _reference_id(self, endpoint, slug: str) -> int:
        record = find_one(endpoint, {"slug": slug})
        if record is None:
            raise DataContractError(f"{endpoint.name} {slug} missing; run bootstrap first")
        return record.id

    def _devices(self, sites: dict[str, int]) -> dict[str, Record]:
        tag = self._reference_id(self.api.extras.tags, self.ref.tag)
        role = self._reference_id(self.api.dcim.device_roles, self.ref.role)
        platform = self._reference_id(self.api.dcim.platforms, self.ref.platform)
        device_type = self._reference_id(self.api.dcim.device_types, self.ref.device_type)
        devices = {}
        for node in self.topo.nodes:
            devices[node.name] = upsert(
                self.api.dcim.devices,
                {"name": node.name},
                {
                    "name": node.name,
                    "site": sites[node.site],
                    "role": role,
                    "device_type": device_type,
                    "platform": platform,
                    "status": "active",
                    "tags": [tag],
                    "custom_fields": {"twin_default_originate": node.default_originate},
                },
                self.log,
                f"device {node.name}",
            )
        return devices

    def _scope_device_ids(self, scope: _Scope) -> list[int]:
        tagged = {device.id for device in self.api.dcim.devices.filter(tag=self.ref.tag)}
        return sorted(tagged | {device.id for device in scope.devices.values()})

    def _prune_sessions(self, scope: _Scope) -> None:
        wanted = {(s.node, s.name) for s in self.topo.bgp_sessions}
        by_id = {device.id: name for name, device in scope.devices.items()}
        for session in self.api.plugins.bgp.session.filter(device_id=self._scope_device_ids(scope)):
            owner = by_id.get(session.device.id) if session.device else None
            if (owner, session.name) not in wanted:
                delete(session, self.log, f"session {session.name}")

    def _prune_devices(self, scope: _Scope) -> None:
        golden = {device.id for device in scope.devices.values()}
        for device in self.api.dcim.devices.filter(tag=self.ref.tag):
            if device.id in golden:
                continue
            for cable in self.api.dcim.cables.filter(device_id=device.id):
                delete(cable, self.log, f"cable {cable.id}")
            delete(device, self.log, f"device {device.name}")

    def _interfaces(self, scope: _Scope) -> None:
        for node in self.topo.nodes:
            device = scope.devices[node.name]
            for interface in node.interfaces:
                scope.interfaces[(node.name, interface.name)] = upsert(
                    self.api.dcim.interfaces,
                    {"device_id": device.id, "name": interface.name},
                    {
                        "device": device.id,
                        "name": interface.name,
                        "type": interface_type(interface.name),
                        "enabled": True,
                    },
                    self.log,
                    f"interface {node.name}:{interface.name}",
                )

    def _ips(self, scope: _Scope) -> list[tuple[str, Record]]:
        extra = []
        for node in self.topo.nodes:
            for interface in node.interfaces:
                if interface.ipv4 is None:
                    continue
                key = (node.name, interface.name)
                record = scope.interfaces[key]
                existing = sorted(
                    self.api.ipam.ip_addresses.filter(interface_id=record.id), key=lambda r: r.id
                )
                data = {
                    "address": str(interface.ipv4),
                    "status": "active",
                    "assigned_object_type": "dcim.interface",
                    "assigned_object_id": record.id,
                }
                label = f"ip {node.name}:{interface.name}"
                if existing:
                    current = existing[0]
                    changed = current.update(data)
                    self.log.add("updated" if changed else "unchanged", label)
                    extra.extend((f"ip {ip.address} on {key}", ip) for ip in existing[1:])
                else:
                    current = self.api.ipam.ip_addresses.create(data)
                    self.log.add("created", label)
                scope.ips[key] = current
        return extra

    def _cables(self, scope: _Scope, *, prune: bool) -> None:
        wanted = {
            frozenset(
                (scope.interfaces[link.a.key].id, scope.interfaces[link.b.key].id)
            ): f"cable {link.a.node}:{link.a.interface}-{link.b.node}:{link.b.interface}"
            for link in self.topo.links
        }
        golden_ifaces = {record.id for record in scope.interfaces.values()}
        device_ids = [device.id for device in scope.devices.values()]
        present: set[frozenset[int]] = set()
        for cable in self.api.dcim.cables.filter(device_id=device_ids):
            ends = cable_interface_ids(cable)
            if ends in wanted and ends not in present:
                present.add(ends)
                self.log.add("unchanged", wanted[ends])
                continue
            touches_wanted = any(ends & pair for pair in wanted)
            if (prune and bool(ends & golden_ifaces)) or touches_wanted:
                delete(cable, self.log, f"cable {cable.id}")
        for pair, label in wanted.items():
            if pair in present:
                continue
            a, b = sorted(pair)
            self.api.dcim.cables.create(
                {
                    "a_terminations": [{"object_type": "dcim.interface", "object_id": a}],
                    "b_terminations": [{"object_type": "dcim.interface", "object_id": b}],
                    "status": "connected",
                }
            )
            self.log.add("created", label)

    def _ip_id(self, scope: _Scope, node: str | None, address: IPv4Address) -> int:
        for (owner, _), record in scope.ips.items():
            if (node is None or owner == node) and record.address.split("/")[0] == str(address):
                return record.id
        raise DataContractError(f"no IP object for {address} on {node or 'any node'}")

    def _sessions(self, scope: _Scope, asns: dict[int, int]) -> None:
        for session in self.topo.bgp_sessions:
            device = scope.devices[session.node]
            upsert(
                self.api.plugins.bgp.session,
                {"device_id": device.id, "name": session.name},
                {
                    "name": session.name,
                    "device": device.id,
                    "site": self.sites[self.topo.node(session.node).site],
                    "status": "active",
                    "local_address": self._ip_id(scope, session.node, session.local_ip),
                    "remote_address": self._ip_id(scope, session.remote_node, session.remote_ip),
                    "local_as": asns[session.local_asn],
                    "remote_as": asns[session.remote_asn],
                },
                self.log,
                f"session {session.name}",
            )

    def _prune_interfaces(self, scope: _Scope) -> None:
        for name, device in scope.devices.items():
            for interface in self.api.dcim.interfaces.filter(device_id=device.id):
                if (name, interface.name) not in scope.interfaces:
                    delete(interface, self.log, f"interface {name}:{interface.name}")


def cli(*, prune: bool, argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=("Restore" if prune else "Seed") + " the golden topology in NetBox."
    )
    parser.add_argument("--topology", type=Path, default=Path("fixtures/golden_ir.json"))
    parser.add_argument("--env-file", type=Path, default=Path(".env"))
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args(argv)
    action = "reset" if prune else "seed"
    try:
        settings = Settings(_env_file=args.env_file)
        settings.require_netbox()
        api = connect(str(settings.netbox_url), settings.netbox_token.get_secret_value())
        user = authenticated_username(api)
        if user != settings.ci_username:
            raise DataContractError(f"token belongs to {user}, expected {settings.ci_username}")
        sync = GoldenSync(api, load_topology(args.topology), Reference(tag=settings.twin_scope_tag))
        log = sync.apply(prune=prune)
    except (TwinCIError, pynetbox.RequestError) as exc:
        print(f"{action} failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    for change, label in log.entries if args.verbose else log.changed():
        print(f"{change:9} {label}")
    print(f"{action} done as {user}: {log.summary()}")
    return 0
