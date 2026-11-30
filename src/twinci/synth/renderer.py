"""P2: deterministic IR-to-files rendering; no NetBox, Docker or process execution."""

import json
import re
from pathlib import Path

from jinja2 import Environment, PackageLoader, StrictUndefined, TemplateError
from pydantic import ValidationError

from twinci.errors import RenderError
from twinci.models.ir import Topology
from twinci.models.lab import LabBundle
from twinci.synth.naming import InterfaceNameMapper


class JinjaLabRenderer:
    """Render into a new per-run directory. Existing output is never overwritten.

    All templates are rendered in memory before file creation. An I/O failure
    leaves partial output for diagnosis, raises RenderError, and returns no
    LabBundle. Retry with a new directory; never deploy the partial directory.
    """

    def __init__(self, frr_image: str, *, naming: InterfaceNameMapper | None = None) -> None:
        # Deliberately reject shell/environment expansion in the generated YAML.
        # OCI registry availability/architecture is verified separately in P1.
        if (
            not isinstance(frr_image, str)
            or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/@-]*", frr_image) is None
        ):
            raise RenderError("FRR image must be an explicit image reference without interpolation")
        if "@" in frr_image:
            if re.fullmatch(r".+@sha256:[a-fA-F0-9]{64}", frr_image) is None:
                raise RenderError("FRR image digest must be sha256 with 64 hexadecimal characters")
        else:
            leaf = frr_image.rsplit("/", 1)[-1]
            if ":" not in leaf or not leaf.rsplit(":", 1)[-1] or leaf.endswith(":latest"):
                raise RenderError("FRR image requires an explicit non-latest tag or digest")
        self.frr_image = frr_image
        self.naming = naming if naming is not None else InterfaceNameMapper()
        self._env = Environment(
            loader=PackageLoader("twinci.synth", "templates"),
            undefined=StrictUndefined,
            autoescape=False,  # Router config/YAML, not HTML.
            trim_blocks=True,
            lstrip_blocks=True,
            keep_trailing_newline=True,
            newline_sequence="\n",
        )
        self._env.filters["yaml_scalar"] = json.dumps

    def render(self, topo: Topology, out_dir: Path, lab_name: str) -> LabBundle:
        try:
            # Models are mutable. Revalidate/sort a snapshot without editing the
            # caller's topology; logical routing faults intentionally survive.
            candidate = Topology.model_validate(topo.model_dump())
            if out_dir.is_symlink():
                raise RenderError("output directory must not be a symlink")
            root = out_dir.resolve()
            bundle = LabBundle(
                lab_name=lab_name,
                root_dir=root,
                topology_file=root / "topology.clab.yml",
                node_dirs={node.name: root / "configs" / node.name for node in candidate.nodes},
            )
            for node in candidate.nodes:
                for interface in node.interfaces:
                    self.naming.validate(interface.name)
            links = [
                [f"{end.node}:{self.naming.to_clab(end.interface)}" for end in (link.a, link.b)]
                for link in candidate.links
            ]
            files = {
                Path("topology.clab.yml"): self._env.get_template("topology.clab.yml.j2").render(
                    topo=candidate,
                    links=links,
                    lab_name=lab_name,
                    frr_image=self.frr_image,
                ),
            }
            for node in candidate.nodes:
                context = dict(node=node, sessions=candidate.sessions_of(node.name))
                for name in ("frr.conf", "daemons", "vtysh.conf"):
                    files[Path("configs") / node.name / name] = self._env.get_template(
                        f"{name}.j2"
                    ).render(**context)
            # Exclusive creation protects previous runs, manual reference files,
            # and output directories that are already deployed/retained.
            root.mkdir(parents=True, exist_ok=False)
            for relative, content in files.items():
                target = root / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                with target.open("x", encoding="utf-8", newline="\n") as stream:
                    stream.write(content)
            return bundle
        except RenderError:
            raise
        except (ValidationError, TemplateError, OSError, UnicodeError, ValueError) as exc:
            raise RenderError(f"cannot render lab {lab_name!r}: {exc}") from exc
