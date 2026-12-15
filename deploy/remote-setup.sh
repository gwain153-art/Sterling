#!/usr/bin/env bash
# Sterling on your phone when you're out, over Tailscale: a private network between your own devices.
# Nothing is opened to the internet. Run as yourself (no sudo). Safe to run again: it shows where things stand.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p tailscale
docker compose up -d --no-deps tailscale
ts() { docker exec sterling-tailscale tailscale "$@"; }
for _ in $(seq 1 30); do
  state=$(ts status --json 2>/dev/null | python3 -c 'import json,sys; d=json.load(sys.stdin); print(d["BackendState"], d.get("AuthURL") or "-")' || true)
  case "$state" in
    "Running "*)
      ip=$(ts ip -4)
      echo "Connected. With the Tailscale app on, open this on your phone and add it to the home screen:"
      echo "  http://$ip:8000/phone"
      echo "It asks for the PIN once (STERLING_PIN in .env). At home, sterling.local works as before."
      exit 0 ;;
    *https://*)
      echo "Sign in to add this box to your Tailscale network:"
      echo "  ${state#* }"
      echo "Then install Tailscale on your iPhone with the same account, and run this again for the address."
      exit 0 ;;
  esac
  sleep 2
done
echo "Tailscale isn't ready yet. See: docker logs sterling-tailscale"
exit 1
