import argparse
import subprocess
from pathlib import Path

COMMANDS = {
    "bgp_summary.json": ["vtysh", "-c", "show bgp summary json"],
    "ip_route.json": ["vtysh", "-c", "show ip route json"],
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Record raw FRR output from a running lab.")
    parser.add_argument("case", help="subdirectory name, for example golden or wrong_asn")
    parser.add_argument("nodes", nargs="+", metavar="NODE=CONTAINER")
    parser.add_argument("--out", type=Path, default=Path("fixtures/frr_outputs"))
    parser.add_argument(
        "--ping", nargs=3, action="append", default=[], metavar=("NODE", "SRC", "DST")
    )
    args = parser.parse_args(argv)
    containers = dict(item.split("=", 1) for item in args.nodes)
    jobs = [
        (node, f"{node}_{suffix}", command)
        for node in containers
        for suffix, command in COMMANDS.items()
    ]
    for node, src, dst in args.ping:
        command = ["ping", "-c", "3", "-W", "2", "-I", src, dst]
        jobs.append((node, f"{node}_ping_{dst}.txt", command))
    directory = args.out / args.case
    directory.mkdir(parents=True, exist_ok=True)
    for node, name, command in jobs:
        done = subprocess.run(
            ["docker", "exec", containers[node], *command], capture_output=True, check=False
        )
        # ping exits 1 on packet loss, and that output is wanted too.
        if done.returncode != 0 and command[0] != "ping":
            raise SystemExit(f"{node}: {command} failed: {done.stderr.decode(errors='replace')}")
        (directory / name).write_bytes(done.stdout)
        print(directory / name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
