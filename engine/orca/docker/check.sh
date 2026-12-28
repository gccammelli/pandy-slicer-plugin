#!/usr/bin/env bash
# Refuses a build image that wasn't made from this Dockerfile's package versions, such as one with the same name from
# before they were pinned. Usage: check.sh IMAGE
set -euo pipefail
IMAGE=${1:?image}
WANT=$(sed -n 's/^ARG SNAPSHOT=//p' "$(dirname "$0")/Dockerfile")
HAVE=$(sudo -n docker run --rm "$IMAGE" cat /etc/pandy-orca-snapshot 2>/dev/null || true)
[ -n "$WANT" ] && [ "$HAVE" = "$WANT" ] || {
  echo "The image $IMAGE has the packages of ${HAVE:-an unknown day}, not of $WANT. Build it: engine/orca/README.md, Build." >&2
  exit 1; }
