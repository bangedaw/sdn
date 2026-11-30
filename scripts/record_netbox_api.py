import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

from twinci.config import Settings
from twinci.errors import TwinCIError
from twinci.netbox.client import connect, fetch_all, netbox_status


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Record NetBox API responses for the twin scope.")
    parser.add_argument("--out", type=Path, default=Path("fixtures/netbox_api"))
    parser.add_argument("--env-file", type=Path, default=Path(".env"))
    args = parser.parse_args(argv)
    try:
        settings = Settings(_env_file=args.env_file)
        settings.require_netbox()
        api = connect(str(settings.netbox_url), settings.netbox_token.get_secret_value())
        status = netbox_status(api)
        device_query = {"tag": settings.twin_scope_tag, "status": "active"}
        devices = fetch_all(api, "dcim/devices/", device_query)
        scoped = {"device_id": sorted(device["id"] for device in devices)}
        queries = {
            "devices": ("dcim/devices/", device_query),
            "interfaces": ("dcim/interfaces/", scoped),
            "ip_addresses": ("ipam/ip-addresses/", scoped),
            "cables": ("dcim/cables/", scoped),
            "bgp_sessions": ("plugins/bgp/session/", scoped),
        }
        recorded = {"devices": devices}
        for name, (path, params) in queries.items():
            if name not in recorded:
                recorded[name] = fetch_all(api, path, params)
    except TwinCIError as exc:
        print(f"record failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    args.out.mkdir(parents=True, exist_ok=True)
    for name, results in recorded.items():
        results.sort(key=lambda item: item["id"])
        text = json.dumps(results, indent=2, ensure_ascii=False) + "\n"
        (args.out / f"{name}.json").write_text(text, encoding="utf-8")
    manifest = {
        "recorded_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "netbox_version": status.get("netbox-version"),
        "plugins": status.get("plugins"),
        "scope_tag": settings.twin_scope_tag,
        "queries": {
            name: {"path": f"/api/{path}", "params": params}
            for name, (path, params) in queries.items()
        },
        "counts": {name: len(results) for name, results in recorded.items()},
    }
    (args.out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"recorded {manifest['counts']} into {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
