#!/usr/bin/env bash
# Refuses an image that isn't what this Dockerfile gives, such as one with the same name from before its packages were
# pinned: it keeps a copy of the Dockerfile it was built from, and has to have the packages in packages.txt, which also
# come with the image below it. More packages are fine, as in the image with the emulator.
# Usage: check.sh IMAGE, or check.sh inside a container for the image it runs in; check.sh --packages IMAGE prints packages.txt.
set -euo pipefail
export LC_ALL=C
HERE=$(cd "$(dirname "$0")" && pwd)
# A removed package is still listed if it left its settings behind, but not as installed.
LIST='dpkg-query -W -f "\${db:Status-Status} \${binary:Package} \${Version}\n" | sed -n "s/^installed //p" | LC_ALL=C sort'
if [ "${1:-}" = --packages ]; then
  [ $# = 2 ] || { echo "Usage: check.sh --packages IMAGE" >&2; exit 2; }
  exec sudo -n docker run --rm "$2" sh -c "$LIST"
fi
SHOW="{ sha256sum < /etc/pandy-orca-Dockerfile; } 2>/dev/null || echo unknown; $LIST"  # the first line is the Dockerfile's
if [ $# = 0 ]; then
  IMAGE="this container was made from"
  HAVE=$(sh -c "$SHOW")
else
  IMAGE=$1
  HAVE=$(sudo -n docker run --rm "$1" sh -c "$SHOW") || { echo "Couldn't look into the image $1; the reason is above." >&2; exit 1; }
fi
[ "$(head -1 <<< "$HAVE")" = "$(sha256sum < "$HERE/Dockerfile")" ] || {
  echo "The image $IMAGE wasn't built from the current engine/orca/docker/Dockerfile. Build it: engine/orca/README.md, Build." >&2
  exit 1; }
[ -s "$HERE/packages.txt" ] || { echo "engine/orca/docker/packages.txt is empty or missing." >&2; exit 1; }
MISSING=$(comm -23 "$HERE/packages.txt" <(tail -n +2 <<< "$HAVE"))
[ -z "$MISSING" ] || {
  echo "The image $IMAGE doesn't have these packages of engine/orca/docker/packages.txt. Build it and the one below it: engine/orca/README.md, Build." >&2
  head -5 <<< "$MISSING" >&2
  exit 1; }
