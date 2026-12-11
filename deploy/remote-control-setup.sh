#!/usr/bin/env bash
# Start Claude Code Remote Control on boot, inside tmux session "claude". No sudo needed if linger is on.
set -euo pipefail
REPO="$(cd "$(dirname "$0")/.." && pwd)"
command -v tmux >/dev/null || { echo "tmux is missing. Run: sudo apt install -y tmux"; exit 1; }
command -v claude >/dev/null || [ -x "$HOME/.local/bin/claude" ] || { echo "Claude Code is missing. Run: curl -fsSL https://claude.ai/install.sh | bash"; exit 1; }
mkdir -p "$HOME/.config/systemd/user"
sed "s#@REPO@#$REPO#g" "$REPO/deploy/remote-control.service" > "$HOME/.config/systemd/user/sterling-remote-control.service"
systemctl --user daemon-reload
systemctl --user enable --now sterling-remote-control.service
if [ "$(loginctl show-user "$USER" -p Linger --value 2>/dev/null)" != "yes" ]; then
  loginctl enable-linger "$USER" 2>/dev/null || echo "To start it at boot without logging in, run: sudo loginctl enable-linger $USER"
fi
echo "Remote Control runs in tmux session 'claude' (attach with: tmux attach -t claude)."
