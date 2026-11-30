#!/usr/bin/env bash
set -euo pipefail

NETBOX_DOCKER_REF="${NETBOX_DOCKER_REF:-5.0.2}"
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
target="${here}/netbox-docker"

if [[ ! -d "${target}/.git" ]]; then
  git -c advice.detachedHead=false clone --quiet --depth 1 --branch "${NETBOX_DOCKER_REF}" \
    https://github.com/netbox-community/netbox-docker.git "${target}"
fi

actual="$(git -C "${target}" describe --tags --exact-match 2>/dev/null || true)"
if [[ "${actual}" != "${NETBOX_DOCKER_REF}" ]]; then
  echo "netbox-docker checkout is at '${actual:-unknown}', expected ${NETBOX_DOCKER_REF}" >&2
  exit 1
fi

install -m 0644 "${here}/docker-compose.override.yml" "${target}/docker-compose.override.yml"
install -m 0644 "${here}/Dockerfile-Plugins" "${target}/Dockerfile-Plugins"
install -m 0644 "${here}/plugin_requirements.txt" "${target}/plugin_requirements.txt"
install -m 0644 "${here}/configuration/plugins.py" "${target}/configuration/plugins.py"

echo "netbox-docker ${NETBOX_DOCKER_REF} ready in ${target}"
