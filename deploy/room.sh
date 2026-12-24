#!/usr/bin/env bash
# Builds the 3D room from data/room/room.json, and works out how light falls in it. See room/README.md.
# It runs in a container of its own at low priority, for 15 to 20 minutes on the box. The screens pick it up by themselves.
#   ./deploy/room.sh            the finished room
#   ./deploy/room.sh look       just a quick picture, data/room-look.png, to check the shapes
set -euo pipefail
cd "$(dirname "$0")/.."
room=$PWD/data/room
[ -f "$room/room.json" ] || { echo "There's no data/room/room.json to build. room/README.md says what goes in it."; exit 1; }
docker build -q -t sterling-room room >/dev/null          # the first time, this fetches Blender (about 1.3 GB)
out=$(mktemp -d "$PWD/data/.room.XXXXXX")
trap 'rm -rf "$out"' EXIT
blender() {
  docker run --rm --network none --cpus "${CPUS:-4}" --user "$(id -u):$(id -g)" -e HOME=/tmp -v "$PWD/room:/work:ro" -v "$room/room.json:/room.json:ro" \
    -v "$out:/out" -w /work sterling-room nice -n 15 python build.py "$1" /room.json /out "${@:2}"
}
if [ "${1:-make}" = look ]; then
  blender look
  mv "$out"/look*.png data/room-look.png
  echo "It's in data/room-look.png"
  exit 0
fi
blender make 2048 72
for f in room.glb light_lamp.png light_rest.png; do [ -s "$out/$f" ] || { echo "$f wasn't made, so nothing has been changed."; exit 1; }; done
mv "$out"/{room.glb,light_lamp.png,light_rest.png} "$room/"
echo "Done. The wall and the phone load it within a minute."
