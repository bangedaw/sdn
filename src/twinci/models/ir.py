"""C2: structural validation without hiding routing faults under test."""

from ipaddress import IPv4Address, IPv4Interface
from typing import Self

from pydantic import AwareDatetime, Field, model_validator

from twinci.models.base import ASN, SCHEMA_VERSION, InterfaceName, Model, NodeName, SchemaVersion


class Interface(Model):
    name: InterfaceName
    ipv4: IPv4Interface | None = None


class Node(Model):
    name: NodeName
    site: str = Field(min_length=1)
    asn: ASN
    loopback: IPv4Interface
    default_originate: bool = False
    interfaces: list[Interface] = Field(default_factory=list)

    @property
    def router_id(self) -> IPv4Address:
        return self.loopback.ip

    def interface(self, name: str) -> Interface:
        for interface in self.interfaces:
            if interface.name == name:
                return interface
        raise KeyError(f"{self.name}:{name}")

    @model_validator(mode="after")
    def structure(self) -> Self:
        names = [i.name for i in self.interfaces]
        if len(names) != len(set(names)):
            raise ValueError("duplicate interface name")
        if self.loopback.network.prefixlen != 32:
            raise ValueError("loopback must be /32")
        if "lo" not in names or self.interface("lo").ipv4 != self.loopback:
            raise ValueError("lo must match node.loopback")
        self.interfaces.sort(key=lambda i: i.name)
        return self


class Endpoint(Model):
    node: NodeName
    interface: InterfaceName

    @property
    def key(self) -> tuple[str, str]:
        return self.node, self.interface


class Link(Model):
    a: Endpoint
    b: Endpoint

    @model_validator(mode="after")
    def canonical_endpoints(self) -> Self:
        if self.b.key < self.a.key:
            self.a, self.b = self.b, self.a
        return self


class BgpSession(Model):
    name: str = Field(min_length=1)
    node: NodeName
    local_ip: IPv4Address
    local_asn: ASN
    remote_ip: IPv4Address
    remote_asn: ASN
    remote_node: NodeName | None = None


class Topology(Model):
    schema_version: SchemaVersion = SCHEMA_VERSION
    scope_tag: str = "twin"
    fetched_at: AwareDatetime
    nodes: list[Node] = Field(min_length=1)
    links: list[Link] = Field(default_factory=list)
    bgp_sessions: list[BgpSession] = Field(default_factory=list)

    def node(self, name: str) -> Node:
        for node in self.nodes:
            if node.name == name:
                return node
        raise KeyError(name)

    def sessions_of(self, node: str) -> list[BgpSession]:
        return [session for session in self.bgp_sessions if session.node == node]

    @model_validator(mode="after")
    def structure_and_order(self) -> Self:
        nodes = {n.name: n for n in self.nodes}
        if len(nodes) != len(self.nodes):
            raise ValueError("duplicate node name")
        used: set[tuple[str, str]] = set()
        for link in self.links:
            if link.a.node == link.b.node:
                raise ValueError("cable must connect different nodes")
            for endpoint in (link.a, link.b):
                if endpoint.node not in nodes:
                    raise ValueError("link references missing node")
                if endpoint.interface == "lo" or endpoint.interface not in {
                    i.name for i in nodes[endpoint.node].interfaces
                }:
                    raise ValueError("link references missing or loopback interface")
                if endpoint.key in used:
                    raise ValueError("interface belongs to more than one cable")
                used.add(endpoint.key)
        names = [s.name for s in self.bgp_sessions]
        if len(names) != len(set(names)):
            raise ValueError("duplicate session name")
        for session in self.bgp_sessions:
            if session.node not in nodes or (
                session.remote_node is not None and session.remote_node not in nodes
            ):
                raise ValueError("session references missing node")
            if session.local_asn != nodes[session.node].asn:
                raise ValueError("local_asn must match owner ASN")
        # Do not reject duplicate addresses, wrong remote ASN or missing peers:
        # these are routing faults that the twin must be able to observe.
        self.nodes.sort(key=lambda n: n.name)
        self.links.sort(key=lambda link: (link.a.key, link.b.key))
        self.bgp_sessions.sort(key=lambda s: (s.node, s.name))
        return self
