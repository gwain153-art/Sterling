#!/usr/bin/env bash
# Pull the latest Sterling and restart it. Your .env, chat log and Home Assistant setup are kept.
set -euo pipefail
cd "$(dirname "$0")/.."
git pull --ff-only
sudo docker compose up -d --build
echo "Updated. Reload the wall with: pkill -f 'localhost:8000/wall'; ./deploy/wall.sh &"
