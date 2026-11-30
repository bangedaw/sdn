#!/usr/bin/env bash
# Read-only preflight. Does not install software, pull images, or deploy a lab.
set -euo pipefail

die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }
[[ $(uname -s) == Linux ]] || die 'Run inside Linux/WSL2, not PowerShell or Git Bash.'
for tool in docker containerlab python3 uv; do
    command -v "$tool" >/dev/null || die "Missing $tool; follow fixtures/golden_lab/README.md."
done
python3 -c 'import sys; assert sys.version_info[:2] == (3, 12), "Python 3.12 required"'
python3 --version
uv --version
uname -srmo
containerlab version
docker version --format 'Docker client={{.Client.Version}} server={{.Server.Version}}'
server=$(docker info --format '{{.OSType}} {{.OperatingSystem}}')
[[ $server == linux\ * ]] || die 'Docker must run Linux containers.'
[[ $server != *'Docker Desktop'* ]] || die 'Use Docker Engine native to this WSL distro.'
printf 'Docker OS: %s\n' "$server"

image=${FRR_IMAGE:-}
[[ -n $image ]] || die 'Export FRR_IMAGE with a verified explicit tag or digest.'
[[ $image != *[[:space:]]* ]] || die 'FRR_IMAGE cannot contain whitespace.'
[[ $image != *:latest ]] || die 'FRR_IMAGE cannot use latest.'
[[ ${image##*/} == *:* || $image == *@sha256:* ]] || die 'FRR_IMAGE needs a tag or digest.'
docker image inspect "$image" --format 'Image={{.Id}} OS={{.Os}} Arch={{.Architecture}} RepoDigests={{json .RepoDigests}}'
printf 'Preflight complete; this does not prove FRR convergence or configuration validity.\n'
