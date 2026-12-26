#!/usr/bin/env bash
# Fails when NLopt was built without random numbers of its own for each thread. Its CMake script finds the keyword only
# the first time it runs in a folder and silently leaves it out after that, as in a copied or moved build folder.
# Only reads. Usage: check-nlopt.sh <deps build folder>
set -euo pipefail
CONFIG=${1:?deps build folder}/dep_NLopt-prefix/src/dep_NLopt-build/nlopt_config.h
[ -f "$CONFIG" ] || { echo "NLopt's settings are missing: $CONFIG" >&2; exit 1; }
grep -qE '^#define THREADLOCAL +[^ ]' "$CONFIG" || {
  echo "NLopt was built without per-thread random numbers (THREADLOCAL is empty in $CONFIG)." >&2
  echo "It was configured twice in this folder, or the folder was copied or moved. Delete $1 and build the libraries again." >&2
  exit 1; }
