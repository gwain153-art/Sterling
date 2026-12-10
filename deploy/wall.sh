#!/usr/bin/env bash
# Opens the wall dashboard full screen once Sterling is up.
for _ in $(seq 1 90); do
  curl -fs http://localhost:8000/api/health >/dev/null && break
  sleep 2
done
browser=$(command -v chromium || command -v chromium-browser)
exec "$browser" --kiosk --noerrdialogs --disable-infobars --no-first-run \
  --disable-session-crashed-bubble --check-for-update-interval=31536000 \
  --autoplay-policy=no-user-gesture-required http://localhost:8000/wall
