"""Explicit P5 target maintenance/unmeasured application; not experiment timing."""

import argparse
import json
import sys
from pathlib import Path
from uuid import uuid4

from twinci.baselines.ansible import AnsibleConfigApplier, BaselineTarget, prepare_target
from twinci.config import Settings
from twinci.errors import TwinCIError
from twinci.lab.containerlab import ContainerlabManager
from twinci.models.ir import Topology
from twinci.netbox.client import NetBoxClient
from twinci.netbox.fetcher import NetBoxTopologyFetcher
from twinci.synth.renderer import JinjaLabRenderer


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    prepare = sub.add_parser("prepare", help="deploy and bootstrap a private persistent target")
    prepare.add_argument("--ir", type=Path, default=Path("fixtures/golden_ir.json"))
    prepare.add_argument("--out", type=Path, required=True)
    prepare.add_argument("--lab-name", default=f"twin-baseline-{uuid4().hex}")
    apply = sub.add_parser(
        "apply-unmeasured", help="apply config without producing experiment metrics"
    )
    apply.add_argument("--ir", type=Path, help="explicit offline IR; otherwise fetch live NetBox")
    apply.add_argument("--out", type=Path, required=True)
    reset = sub.add_parser("reset")
    reset.add_argument("--out", type=Path, required=True)
    destroy = sub.add_parser("destroy")
    for command in (apply, reset, destroy):
        command.add_argument("--target", type=Path, required=True)
    args = parser.parse_args()
    settings = Settings()
    applier = AnsibleConfigApplier(Path(__file__).with_name("apply.yml"))
    manager = ContainerlabManager(timeout_s=180)
    try:
        if args.command == "prepare":
            settings.require_lab()
            topo = Topology.model_validate_json(args.ir.read_text(encoding="utf-8"))
            target = prepare_target(
                topo,
                JinjaLabRenderer(settings.frr_image),
                manager,
                applier,
                args.out.resolve(),
                args.lab_name,
            )
            print(
                json.dumps(
                    {
                        "state": "prepared_without_routing_validation",
                        "target": str(args.out.resolve() / "target.json"),
                        "lab_name": target.handle.lab_name,
                    }
                )
            )
        else:
            target = BaselineTarget.model_validate_json(args.target.read_text(encoding="utf-8"))
            if args.command == "destroy":
                manager.destroy(target.handle)
                print(json.dumps({"state": "destroyed", "lab_name": target.handle.lab_name}))
            elif args.command == "reset":
                applier.apply(target.initial_bundle, target, args.out.resolve())
                print(json.dumps({"state": "reset_unmeasured", "lab_name": target.handle.lab_name}))
            else:
                settings.require_lab()
                topo = (
                    Topology.model_validate_json(args.ir.read_text(encoding="utf-8"))
                    if args.ir
                    else NetBoxTopologyFetcher(
                        NetBoxClient.from_settings(settings),
                        scope_tag=settings.twin_scope_tag,
                    ).fetch()
                )
                target.check_candidate(topo)
                args.out.mkdir(parents=True, exist_ok=False)
                bundle = JinjaLabRenderer(settings.frr_image).render(
                    topo,
                    args.out.resolve() / "lab",
                    target.handle.lab_name,
                )
                applier.apply(bundle, target, args.out.resolve() / "ansible")
                print(
                    json.dumps(
                        {
                            "state": "applied_unmeasured_without_routing_validation",
                            "artifacts": str(args.out.resolve()),
                            "lab_name": target.handle.lab_name,
                        }
                    )
                )
        return 0
    except (TwinCIError, OSError, ValueError) as exc:
        print(f"{type(exc).__name__}: {exc}", file=sys.stderr)
        for note in getattr(exc, "__notes__", []):
            print(note, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
