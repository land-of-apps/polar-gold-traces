#!/usr/bin/env bash
# Dependency check run first by reproduce.sh. Exit 1 with the missing tool named.
set -u
missing=0
for tool in git docker uv python3 node; do
  if ! command -v "$tool" >/dev/null 2>&1; then
    echo "missing: $tool" >&2
    missing=1
  fi
done
docker info >/dev/null 2>&1 || { echo "docker daemon not reachable" >&2; missing=1; }
exit $missing
