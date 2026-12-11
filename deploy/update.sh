#!/usr/bin/env bash
# Pull the latest Sterling and restart it. Your .env, chat log and Home Assistant setup are kept.
set -euo pipefail
cd "$(dirname "$0")/.."
git pull --ff-only
export STERLING_VERSION=$(git rev-parse --short=7 HEAD)   # shown by /api/health and on the wall
# No sudo needed once you're in the docker group (deploy/upgrader-setup.sh does that).
if docker info >/dev/null 2>&1; then dc="docker compose"; else dc="sudo --preserve-env=STERLING_VERSION docker compose"; fi
$dc up -d --build
printf 'Waiting for Sterling'
for _ in $(seq 1 60); do
  v=$(curl -fs http://localhost:8000/api/health 2>/dev/null | python3 -c 'import json,sys; print(json.load(sys.stdin)["version"])' 2>/dev/null || true)
  if [ "${v%%-*}" = "$STERLING_VERSION" ]; then echo " running $v."; break; fi
  printf '.'; sleep 2
done
echo "The wall and phones reload themselves when they see the new version."
