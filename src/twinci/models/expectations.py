"""C6: operator intent, independent of the candidate routing configuration."""

from pydantic import Field

from twinci.models.base import SCHEMA_VERSION, Model, SchemaVersion
from twinci.models.ir import Topology


class ValidationExpectations(Model):
    schema_version: SchemaVersion = SCHEMA_VERSION
    profile_id: str = Field(min_length=1)
    require_default_route: bool  # Required explicitly; never inferred from candidate IR.

    def default_route_targets(self, topo: Topology) -> list[str]:
        """All current non-originators; CR16 with no originator still has targets."""
        if not self.require_default_route:
            return []
        return [node.name for node in topo.nodes if not node.default_originate]
