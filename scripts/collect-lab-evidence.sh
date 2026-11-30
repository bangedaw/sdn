#!/usr/bin/env bash
# Fixed T0.4/P1 manual evidence collector, not the M1 probe or M2 validator.
# Does not deploy/destroy containers or declare a validation verdict.
set -euo pipefail

die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }
[[ $# == 1 ]] || die 'Usage: bash scripts/collect-lab-evidence.sh smoke|golden'
case $1 in
    smoke) nodes=(r1 r2) ;;
    golden) nodes=(r1 r2 r3 r4) ;;
    *) die 'Expected smoke or golden.' ;;
esac
fixture=$1
repo=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
mkdir -p "$repo/runs"
out=$(mktemp -d "$repo/runs/${fixture}-evidence-XXXXXXXX")
printf 'Evidence directory: %s\n' "$out"
date -u +%Y-%m-%dT%H:%M:%SZ > "$out/started-at.txt"
git -C "$repo" rev-parse HEAD > "$out/source-commit.txt"
git -C "$repo" status --short > "$out/source-status.txt"
containerlab version > "$out/containerlab-version.txt"
docker version > "$out/docker-version.txt"
docker ps --all --filter "label=twinci.fixture=$fixture" > "$out/containers.txt"
declare -A containers
failed=0
for node in "${nodes[@]}"; do
    mapfile -t ids < <(docker ps --all --filter "label=twinci.fixture=$fixture" \
        --filter "label=twinci.node=$node" --format '{{.ID}}')
    [[ ${#ids[@]} == 1 && -n ${ids[0]} ]] || die "Expected exactly one container for $node."
    containers[$node]=${ids[0]}
done
for node in "${nodes[@]}"; do
    id=${containers[$node]}
    mkdir "$out/$node"
    # Only image/runtime identity is recorded, not potentially sensitive env vars.
    docker inspect "$id" --format '{{.Name}} {{.Image}} {{.State.Status}} {{.RestartCount}}' \
        > "$out/$node/container.txt"
    for command in 'show version' 'show running-config' 'show bgp summary json' 'show ip route json'; do
        file=${command// /-}
        if ! docker exec "$id" vtysh -c "$command" > "$out/$node/$file.txt" 2>&1; then
            failed=1
        fi
    done
    docker exec "$id" ip -4 address show > "$out/$node/addresses.txt" 2>&1 || failed=1
    docker logs "$id" > "$out/$node/container.log" 2>&1 || failed=1
    for remote in "${nodes[@]}"; do
        [[ $node != "$remote" ]] || continue
        if ! docker exec "$id" ping -c 3 -W 2 -I "10.255.0.${node#r}" \
            "10.255.0.${remote#r}" > "$out/$node/ping-$remote.txt" 2>&1; then
            failed=1
        fi
    done
done
printf 'collection_exit_code=%s\n' "$failed" > "$out/collection-status.txt"
printf 'Review peer states, BGP routes and ping loss manually; command success is not a PASS verdict.\n'
exit "$failed"
