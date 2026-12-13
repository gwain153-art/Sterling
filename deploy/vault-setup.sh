#!/usr/bin/env bash
# Gives Sterling George's brain vault to search: clones the private repo to ~/brain (using the GitHub login
# on this box, from `gh auth login`) and pulls it every 15 minutes. Run as yourself, not sudo. Safe to rerun.
set -euo pipefail
cd "$(dirname "$0")/.."
repo=${VAULT_REPO:-https://github.com/gwain153-art/brain}
if [ ! -d ~/brain/.git ]; then
  git clone --quiet "$repo" ~/brain
fi
git -C ~/brain pull --ff-only --quiet
mkdir -p ~/.config/systemd/user
cp deploy/vault-sync.service deploy/vault-sync.timer ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now vault-sync.timer
echo "Vault at ~/brain, pulled every 15 minutes. Restart Sterling to mount it: docker compose up -d sterling"
