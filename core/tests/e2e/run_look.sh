#!/usr/bin/env bash
# Browser tests for the look: the accent, the four views, no room, private mode. An invented room and a scripted Claude.
# Port 8014; the live Sterling is left alone, and gets the processor first (--cpu-shares). Names of parts run only those; with another PORT, two can run side by side.
#   ./core/tests/e2e/run_look.sh [accent wall_views talking coming_and_going private odds phone]
set -euo pipefail
port=${PORT:-8014} name=sterling-e2e-look-${PORT:-8014}
cd "$(dirname "$0")/../../.."
shots=${SHOTS:-$PWD/core/tests/e2e/shots}; mkdir -p "$shots"; chmod a+rwX "$shots"
docker image inspect sterling-e2e >/dev/null 2>&1 || docker build -q -t sterling-e2e core/tests/e2e >/dev/null
docker rm -f "$name" >/dev/null 2>&1 || true
trap 'docker rm -f "$name" >/dev/null 2>&1 || true' EXIT
docker run -d --cpu-shares 2 --name "$name" --network host -v "$PWD:/app:ro" -w /app/core -e DATA_DIR=/tmp/d -e NIGHT_START=03:00 -e NIGHT_END=03:01 \
  -e TZ=Europe/London "${IMAGE:-sterling-test}" uvicorn --app-dir tests/e2e look_core:get_app --factory --host 127.0.0.1 --port "$port" >/dev/null
for _ in $(seq 1 40); do curl -fs http://127.0.0.1:$port/api/health >/dev/null && break; sleep 0.5; done
docker run --rm --cpu-shares 2 --network host -v "$PWD:/repo:ro" -v "$shots:/shots" -w /repo -e BASE=http://127.0.0.1:$port -e SHOTS=/shots \
  sterling-e2e python -u core/tests/e2e/run_look.py "$@" || { docker logs --tail 30 "$name"; exit 1; }
