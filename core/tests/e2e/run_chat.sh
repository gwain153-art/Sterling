#!/usr/bin/env bash
# Browser tests for chatting (stop, add, steps, formatting) with a scripted Claude. Port 8012; the live Sterling is left alone.
#   ./core/tests/e2e/run_chat.sh      LOOK=classic runs them on the old look. (needs the sterling-e2e image: run.sh builds it). IMAGE picks another test image.
set -euo pipefail
cd "$(dirname "$0")/../../.."
shots=${SHOTS:-$PWD/core/tests/e2e/shots}; mkdir -p "$shots"; chmod a+rwX "$shots"
trap 'docker rm -f sterling-e2e-chat >/dev/null 2>&1 || true' EXIT
docker run -d --cpu-shares 2 --name sterling-e2e-chat --network host -v "$PWD:/app:ro" -w /app/core -e DATA_DIR=/tmp/d -e NIGHT_START=03:00 -e NIGHT_END=03:01 -e LOOK="${LOOK:-new}" "${IMAGE:-sterling-test}" \
  uvicorn --app-dir tests/e2e chat_core:get_app --factory --host 127.0.0.1 --port 8012 >/dev/null
for _ in $(seq 1 40); do curl -fs http://127.0.0.1:8012/api/health >/dev/null && break; sleep 0.5; done
docker run --rm --cpu-shares 2 --network host -v "$PWD:/repo:ro" -v "$shots:/shots" -w /repo -e LOOK="${LOOK:-new}" -e BASE=http://127.0.0.1:8012 -e SHOTS=/shots \
  sterling-e2e python -u core/tests/e2e/run_chat.py || { docker logs --tail 30 sterling-e2e-chat; exit 1; }
