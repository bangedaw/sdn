"""C1 names map directly to Linux data-plane interfaces; eth0 is reserved."""

import re

from twinci.errors import RenderError


class InterfaceNameMapper:
    def validate(self, name: str) -> None:
        if not isinstance(name, str) or re.fullmatch(r"lo|eth[1-9][0-9]*", name) is None:
            raise RenderError(f"unsupported C1 interface name: {name!r}")
        if len(name) > 15:
            raise RenderError(f"interface name exceeds Linux's 15-character limit: {name!r}")

    def to_clab(self, netbox_name: str) -> str:
        self.validate(netbox_name)
        if netbox_name == "lo":
            raise RenderError("lo cannot be a Containerlab link endpoint")
        return netbox_name
