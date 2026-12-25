#!/usr/bin/env bash
# Installs Sterling's upgrade runner as a systemd --user service. Run as yourself (not sudo):
#   ./deploy/upgrader-setup.sh
# Safe to run again.
set -euo pipefail
cd "$(dirname "$0")/.."
repo=$(pwd)
say() { printf '\n\033[1m%s\033[0m\n' "$*"; }
relog=0

say "1/5  Claude Code"
claude=$(command -v claude || echo "$HOME/.local/bin/claude")
if [ ! -x "$claude" ]; then
  echo "Claude Code isn't installed. Install it, run 'claude' once and log in with your Claude account, then run this again."
  exit 1
fi
auth=$(env -u ANTHROPIC_API_KEY -u ANTHROPIC_AUTH_TOKEN "$claude" auth status 2>/dev/null || true)
if ! grep -q '"authMethod": "claude.ai"' <<<"$auth"; then
  echo "Claude Code isn't logged in to your Claude subscription. Run 'claude', type /login, then run this again."
  exit 1
fi
echo "Logged in: $(grep -o '"subscriptionType": "[a-z]*"' <<<"$auth" || echo subscription)"

say "2/5  Docker without sudo"
if id -nG "$USER" | tr ' ' '\n' | grep -qx docker; then
  echo "$USER is already in the docker group."
else
  sudo usermod -aG docker "$USER"
  relog=1
  echo "Added $USER to the docker group."
fi

say "3/5  Job folder"
mkdir -p data/upgrades
# Sterling (root, in Docker) made it if an upgrade was approved before this was run: then it's already open to this runner.
if [ -O data/upgrades ]; then chmod 755 data/upgrades; fi
echo "$repo/data/upgrades"

say "4/5  Service"
mkdir -p ~/.config/systemd/user
sed "s|@REPO@|$repo|g" deploy/sterling-upgrader.service > ~/.config/systemd/user/sterling-upgrader.service
systemctl --user daemon-reload
systemctl --user enable sterling-upgrader.service >/dev/null
if [ "$relog" = 1 ]; then
  echo "Not starting it yet: log out and back in (or reboot) first so the docker group applies, then:"
  echo "  systemctl --user start sterling-upgrader"
else
  systemctl --user restart sterling-upgrader.service
  sleep 2
  systemctl --user --no-pager --lines=5 status sterling-upgrader.service || true
fi

say "5/5  Start at boot, even before you log in"
if loginctl show-user "$USER" -p Linger 2>/dev/null | grep -q 'Linger=yes'; then
  echo "Already on."
elif loginctl enable-linger "$USER" 2>/dev/null; then
  echo "On."
else
  echo "Run this once:  sudo loginctl enable-linger $USER"
fi

say "Done."
cat <<MSG
  Status:  systemctl --user status sterling-upgrader
  Logs:    journalctl --user -u sterling-upgrader -f
  Jobs:    python3 $repo/deploy/upgrader.py status      (each job's full log: data/upgrades/<id>.log)
MSG
[ "$relog" = 1 ] && echo "  You need to log out and back in once for the docker group to apply."
exit 0
