#!/usr/bin/env bash
# Refuses an image that wasn't built from this Dockerfile: the image keeps a copy of the one it was built from.
# Usage: check.sh IMAGE
set -euo pipefail
IMAGE=${1:?image}
HAVE=$(sudo -n docker run --rm "$IMAGE" sh -c "{ sha256sum < /etc/pandy-studio-Dockerfile; } 2>/dev/null || echo unknown") ||
  { echo "Couldn't look into the image $IMAGE; the reason is above." >&2; exit 1; }
[ "$HAVE" = "$(sha256sum < "$(dirname "$0")/Dockerfile")" ] || {
  echo "The image $IMAGE wasn't built from the current engine/docker/Dockerfile. Build it: engine/README.md, Build." >&2
  exit 1; }
