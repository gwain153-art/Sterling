#!/usr/bin/env bash
# Makes the wall screen start by itself: full-screen Chromium, no screen blanking, auto login.
set -euo pipefail
cd "$(dirname "$0")/.."
here=$(pwd)

if ! command -v chromium >/dev/null 2>&1 && ! command -v chromium-browser >/dev/null 2>&1; then
  sudo snap install chromium
fi

# Never blank or lock the screen (GNOME).
if command -v gsettings >/dev/null 2>&1; then
  gsettings set org.gnome.desktop.session idle-delay 0 || true
  gsettings set org.gnome.desktop.screensaver lock-enabled false || true
  gsettings set org.gnome.settings-daemon.plugins.power sleep-inactive-ac-type 'nothing' || true
  gsettings set org.gnome.desktop.notifications show-banners false || true
fi

# Log straight in after a power cut.
if [ -f /etc/gdm3/custom.conf ]; then
  sudo sed -i "s/^#\?\s*AutomaticLoginEnable.*/AutomaticLoginEnable=True/; s/^#\?\s*AutomaticLogin\s*=.*/AutomaticLogin=$USER/" /etc/gdm3/custom.conf
  grep -q '^AutomaticLogin=' /etc/gdm3/custom.conf || sudo sed -i "/^\[daemon\]/a AutomaticLoginEnable=True\nAutomaticLogin=$USER" /etc/gdm3/custom.conf
fi

mkdir -p ~/.config/autostart
cat > ~/.config/autostart/sterling-wall.desktop <<DESK
[Desktop Entry]
Type=Application
Name=Sterling wall
Exec=$here/deploy/wall.sh
X-GNOME-Autostart-enabled=true
DESK
echo "Wall screen will start on login."
