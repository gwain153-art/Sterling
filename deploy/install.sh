#!/usr/bin/env bash
# One-time setup for Sterling on the Q558 (Ubuntu 24.04 Desktop).
# Run from the sterling folder:  ./deploy/install.sh
set -euo pipefail
cd "$(dirname "$0")/.."

say() { printf '\n\033[1m%s\033[0m\n' "$*"; }

say "1/4  Docker"
if ! command -v docker >/dev/null 2>&1; then
  curl -fsSL https://get.docker.com | sudo sh
fi
sudo usermod -aG docker "$USER" || true

say "2/4  Settings"
if [ ! -f .env ]; then
  cp .env.example .env
  pin=$(shuf -i 100000-999999 -n 1)
  sed -i "s/^STERLING_PIN=.*/STERLING_PIN=$pin/" .env
  echo "Created .env with a new phone PIN."
else
  echo ".env already exists, keeping it."
fi
mkdir -p data homeassistant

say "3/4  Starting Home Assistant and Sterling (first time takes a few minutes)"
sudo docker compose up -d --build

printf 'Waiting for Sterling'
for _ in $(seq 1 60); do
  if curl -fs http://localhost:8000/api/health >/dev/null; then echo " ready."; break; fi
  printf '.'; sleep 2
done

say "4/4  Wall screen"
./deploy/kiosk-setup.sh

ip=$(hostname -I | awk '{print $1}')
pin=$(grep '^STERLING_PIN=' .env | cut -d= -f2)
say "Done."
cat <<MSG
  Wall screen:     starts full screen when you next log in (or run ./deploy/wall.sh now)
  Phone app:       http://$ip:8000/phone   (same Wi-Fi)  PIN: $pin
                   In Safari: Share > Add to Home Screen
  Home Assistant:  http://$ip:8123   (set it up, then follow README step 6)
MSG
