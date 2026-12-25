#!/usr/bin/env bash
# Fails when wxWidgets was built without its web requests: it leaves them out, without a word, when curl isn't there yet,
# and its recipe doesn't wait for curl. The arm64 builds have no curl of their own, and don't need them.
# Only reads. Usage: check-wxwidgets.sh <deps build folder>
set -euo pipefail
SETUP=("${1:?deps build folder}"/destdir/usr/local/lib/wx/include/*/wx/setup.h)
[ -f "${SETUP[0]}" ] || { echo "wxWidgets isn't installed in $1" >&2; exit 1; }
grep -qE '^#define wxUSE_WEBREQUEST_CURL 1' "${SETUP[@]}" || {
  echo "wxWidgets was built before curl, without its web requests (${SETUP[*]}). Delete $1 and build the libraries again." >&2
  exit 1; }
