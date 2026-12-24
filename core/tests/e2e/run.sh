#!/usr/bin/env bash
# Browser tests: a fake Home Assistant + a real Sterling (from this checkout) + Playwright, all in Docker.
# Leaves the live Sterling alone (uses ports 8011 and 8199). Screenshots go to $SHOTS (default core/tests/e2e/shots).
#   ./core/tests/e2e/run.sh          LOOK=classic runs the same checks on the old look
set -euo pipefail
cd "$(dirname "$0")/../../.."
repo=$(pwd)
work=$(mktemp -d)
shots=${SHOTS:-$repo/core/tests/e2e/shots}
mkdir -p "$shots" "$work/data"
echo '{"areas": {}, "states": {}}' > "$work/scenario.json"
chmod -R a+rwX "$work"

docker build -q --target test -t sterling-test . >/dev/null
docker image inspect sterling-e2e >/dev/null 2>&1 || docker build -q -t sterling-e2e core/tests/e2e >/dev/null

cleanup() { docker rm -f sterling-e2e-ha sterling-e2e-core >/dev/null 2>&1 || true; rm -rf "$work"; }
trap cleanup EXIT
cleanup_quiet() { docker rm -f sterling-e2e-ha sterling-e2e-core >/dev/null 2>&1 || true; }
cleanup_quiet

docker run -d --cpu-shares 2 --name sterling-e2e-ha --network host -v "$repo:/repo:ro" -v "$work:/work" sterling-test \
  python /repo/core/tests/e2e/fake_ha.py 8199 /work/scenario.json >/dev/null
docker run -d --cpu-shares 2 --name sterling-e2e-core --network host -v "$repo:/app:ro" -v "$work/data:/data" -w /app/core \
  -e HA_URL=http://127.0.0.1:8199 -e HA_TOKEN=test -e STERLING_AREA=bedroom -e STERLING_PIN=1234 \
  -e ANTHROPIC_API_KEY=test-not-used -e DATA_DIR=/data -e STERLING_TICK=1 -e NIGHT_START=03:00 -e NIGHT_END=03:01 \
  -e LOOK="${LOOK:-new}" -e TZ=Europe/London sterling-test uvicorn sterling.main:get_app --factory --host 127.0.0.1 --port 8011 >/dev/null

for _ in $(seq 1 40); do curl -fs http://127.0.0.1:8011/api/health >/dev/null && break; sleep 0.5; done

docker run --rm --cpu-shares 2 --network host -v "$repo:/repo:ro" -v "$work:/work" -v "$shots:/shots" -w /repo \
  -e LOOK="${LOOK:-new}" -e BASE=http://127.0.0.1:8011 -e SCENARIO=/work/scenario.json -e SHOTS=/shots sterling-e2e \
  python -u core/tests/e2e/run_ui.py "$@"
