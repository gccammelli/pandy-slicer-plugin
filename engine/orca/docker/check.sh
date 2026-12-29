#!/usr/bin/env bash
# Refuses an image that wasn't built from this Dockerfile, such as one with the same name from before its packages were
# pinned. An image made from the right one, as the one with the emulator is, passes too.
# Usage: check.sh IMAGE, or check.sh inside a container for the image it runs in.
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
SHOW='cat /etc/pandy-orca-Dockerfile 2>/dev/null || echo unknown'
if [ $# = 0 ]; then
  IMAGE="this container was made from"
  HAVE=$(sh -c "$SHOW")
else
  IMAGE=$1
  HAVE=$(sudo -n docker run --rm "$1" sh -c "$SHOW") || { echo "Couldn't look into the image $1; the reason is above." >&2; exit 1; }
fi
[ "$HAVE" = "$(<"$HERE/Dockerfile")" ] || {
  echo "The image $IMAGE wasn't built from the current engine/orca/docker/Dockerfile. Build it: engine/orca/README.md, Build." >&2
  exit 1; }
