#!/usr/bin/env bash
# Installs Sterling's host helper (restarts, settings, the browser window) as a systemd --user service.
# Run as yourself, not sudo. Safe to run again.
set -euo pipefail
cd "$(dirname "$0")/.."
repo=$(pwd)
mkdir -p data/host ~/.config/systemd/user
chmod 700 data/host
sed "s|@REPO@|$repo|g" deploy/sterling-host.service > ~/.config/systemd/user/sterling-host.service
systemctl --user daemon-reload
systemctl --user enable sterling-host.service
systemctl --user restart sterling-host.service
sleep 1
systemctl --user --no-pager --lines=3 status sterling-host.service
