#!/usr/bin/env bash
# Lets Sterling hand big jobs to Claude Code: installs the job runner as a systemd --user service. Run as yourself (not sudo),
# after deploy/upgrader-setup.sh, which sets up Claude Code and Docker:
#   ./deploy/jobs-setup.sh          Safe to run again.
#   ./deploy/jobs-setup.sh off      Stops it. Sterling then says it isn't set up. Jobs and files are kept.
set -euo pipefail
cd "$(dirname "$0")/.."
repo=$(pwd)
if [ "${1:-}" = off ]; then
  systemctl --user disable --now sterling-jobs.service
  [ -d data/jobs ] && mv data/jobs "data/jobs-off-$(date +%Y%m%d-%H%M%S)"
  echo "Off."
  exit 0
fi
echo "Building the sealed container its code runs in"
docker build -q -t sterling-jobs deploy/jobs-image
mkdir -p ~/.config/systemd/user
sed "s|@REPO@|$repo|g" deploy/sterling-jobs.service > ~/.config/systemd/user/sterling-jobs.service
mkdir -p data/jobs      # this is what tells Sterling it's there
systemctl --user daemon-reload
systemctl --user enable sterling-jobs.service >/dev/null
systemctl --user restart sterling-jobs.service
sleep 2
systemctl --user --no-pager --lines=5 status sterling-jobs.service || true
