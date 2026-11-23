#!/usr/bin/env bash
# Unattended reproduction: two worktrees of polarsource/polar at BASE and HEAD, the project's own
# dependencies, step 0 (build, project tests, a real request), then the stage 5 probe under the
# AppMap Python agent on both sides, and the call table per recording.
#   ./reproduce.sh            record with the agent
#   AGENT=0 ./reproduce.sh    the same probe with no agent, the control
set -euo pipefail
cd "$(dirname "$0")"
CASE="$PWD"
bin/preflight.sh

UPSTREAM="https://github.com/polarsource/polar"
BASE="6252799c6d801bdd33e660f8b65ed47cb8b45b95"
HEAD="75e7d3979e85014cbdcd5666c6bdb65d0148bf04"
PG_PORT="${PG_PORT:-5433}"
DATE="$(date +%F)"
export POLAR_ENV=testing POLAR_POSTGRES_PORT="$PG_PORT" POLAR_EMAIL_RENDERER_BINARY_PATH=/tmp/email-renderer

if [ ! -d repo/.git ]; then
  git clone --filter=blob:none "$UPSTREAM" repo
fi
for side in base head; do
  sha="$BASE"; [ "$side" = head ] && sha="$HEAD"
  [ -d "wt-$side" ] || git -C repo worktree add -q "../wt-$side" "$sha"
done

# The project's real dependencies: PostgreSQL, Redis and MinIO, as in server/docker-compose.yml.
docker ps --format '{{.Names}}' | grep -q '^polar-pg$' || docker run -d --name polar-pg -p "$PG_PORT:5432" \
  -e POSTGRES_USER=polar -e POSTGRES_PASSWORD=polar -e POSTGRES_DB=polar_test postgres:16-alpine \
  -c max_locks_per_transaction=256 >/dev/null
docker ps --format '{{.Names}}' | grep -q '^polar-redis$' || docker run -d --name polar-redis -p 6379:6379 redis:7-alpine >/dev/null
docker ps --format '{{.Names}}' | grep -q '^polar-minio$' || docker run -d --name polar-minio -p 9000:9000 \
  -e MINIO_ROOT_USER=polar -e MINIO_ROOT_PASSWORD=polarpolar minio/minio server /data >/dev/null
until docker exec polar-pg pg_isready -U polar >/dev/null 2>&1; do sleep 1; done
printf '#!/bin/sh\ncat\n' > /tmp/email-renderer && chmod +x /tmp/email-renderer

for side in base head; do
  W="$CASE/wt-$side/server"
  cd "$W"
  # Step 0, before any AppMap: install, the project's own Discord and benefit tests, one request.
  uv sync -q
  (cd .minio 2>/dev/null && bash local.sh >/dev/null 2>&1 && bash configure.sh >/dev/null 2>&1) || true
  uv run python -m pytest tests/benefit/test_endpoints.py tests/benefit/test_service.py -q -p no:cacheprovider \
    -p no:warnings -k "discord" 2>&1 | tail -1 | tee "$CASE/files/evidence/step0-tests-$side-$DATE.txt"
  # One real request: the API as POLAR_ENV=development (the testing env leaves the auth and
  # transaction middlewares to the test fixtures) against a migrated database on the same server.
  docker exec polar-pg psql -U polar -d polar_test -tc "select 1 from pg_database where datname='polar'" | grep -q 1 \
    || docker exec polar-pg psql -U polar -d polar_test -c "create database polar" >/dev/null
  POLAR_ENV=development POLAR_POSTGRES_DATABASE=polar uv run alembic upgrade head 2>&1 | tail -1
  POLAR_ENV=development POLAR_POSTGRES_DATABASE=polar uv run uvicorn polar.app:app --port 8011 > "/tmp/polar-api-$side.log" 2>&1 &
  API_PID=$!
  for _ in $(seq 1 90); do curl -s -m 2 -o /dev/null http://127.0.0.1:8011/healthz && break; sleep 1; done
  { echo "GET /healthz"; curl -s -m 5 -i http://127.0.0.1:8011/healthz | head -1
    echo "GET /v1/integrations/discord/bot/authorize (anonymous)"
    curl -s -m 5 -i "http://127.0.0.1:8011/v1/integrations/discord/bot/authorize?return_to=/x&organization_id=00000000-0000-0000-0000-000000000000" | sed -n '1p;/^{/p'
  } | tee "$CASE/files/evidence/step0-request-$side-$DATE.txt"
  kill "$API_PID"

  # AppMap on top: recorder config, the bootstrap that the Python agent needs on this project,
  # the conftest hook that loads it, and the probe.
  cp "$CASE/files/appmap.yml" "$CASE/files/appmap_bootstrap.py" "$CASE/files/appmap_shorten.py" .
  git apply --3way "$CASE/files/conftest-appmap.patch" 2>/dev/null || true
  mkdir -p tests/integrations/discord
  cp "$CASE/files/test_bot_connection_probe.py" tests/integrations/discord/
  rm -rf tmp/appmap

  if [ "${AGENT:-1}" = "0" ]; then
    uv run python -m pytest tests/integrations/discord -v -p no:cacheprovider -p no:warnings -p no:randomly \
      > "$CASE/files/evidence/no-agent-control-$side-$DATE.log" 2>&1 || true
    tail -1 "$CASE/files/evidence/no-agent-control-$side-$DATE.log"
  else
    APPMAP=true uv run appmap-python pytest tests/integrations/discord -v -p no:cacheprovider -p no:warnings \
      -p no:randomly > "$CASE/files/evidence/probe-$side-$DATE.log" 2>&1 || true
    tail -1 "$CASE/files/evidence/probe-$side-$DATE.log"
    uv run python appmap_shorten.py tmp/appmap
    mkdir -p "$CASE/files/traces/$side"
    cp tmp/appmap/pytest/*.appmap.json "$CASE/files/traces/$side/"
    python3 "$CASE/files/tree.py" "$CASE/files/traces/$side" | tee "$CASE/files/evidence/$side-trees-$DATE.txt"
  fi
done

echo
echo "Expected: BASE 5 failed, 1 passed (the pre-change state completes). HEAD 2 failed, 4 passed:"
echo "the pre-change state raises KeyError in the callback, and the callback after the member left"
echo "the organization still inserts the guild connection. The review written from this is REVIEW.md."
