from pathlib import Path

from pydantic import AwareDatetime, Field

from twinci.models.base import Model


class LabBundle(Model):
    lab_name: str = Field(pattern=r"^twin-[a-z0-9-]+$")
    root_dir: Path
    topology_file: Path
    node_dirs: dict[str, Path] = Field(default_factory=dict)


class LabHandle(Model):
    lab_name: str = Field(pattern=r"^twin-[a-z0-9-]+$")
    topology_file: Path
    containers: dict[str, str] = Field(default_factory=dict)
    deployed_at: AwareDatetime
