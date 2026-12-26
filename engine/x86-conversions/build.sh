#!/usr/bin/env bash
# Builds the plugin for the arm64 compiler. Runs in the build container, from /repo. Output: build/x86-conversions/plugin.so
set -euo pipefail
OUT=build/x86-conversions; ROOT=/opt/gcc-plugin/usr
mkdir -p $OUT
ID=$(sha256sum engine/x86-conversions/plugin.cc | cut -c1-16)  # every object file names it; check.py compares
g++-13 -std=gnu++17 -O2 -fPIC -shared -fno-rtti -Wall -DPANDY_PLUGIN_ID="\"$ID\"" \
  -I$ROOT/lib/gcc-cross/aarch64-linux-gnu/13/plugin/include -I$ROOT/include -I$ROOT/include/x86_64-linux-gnu \
  engine/x86-conversions/plugin.cc -o $OUT/plugin.so
