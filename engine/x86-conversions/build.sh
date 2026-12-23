#!/usr/bin/env bash
# Builds the plugin for the arm64 compiler. Runs in the build container, from /repo. Output: build/x86-conversions/plugin.so
set -euo pipefail
OUT=build/x86-conversions; ROOT=/opt/gcc-plugin/usr
mkdir -p $OUT
g++-13 -std=gnu++17 -O2 -fPIC -shared -fno-rtti -Wall \
  -I$ROOT/lib/gcc-cross/aarch64-linux-gnu/13/plugin/include -I$ROOT/include -I$ROOT/include/x86_64-linux-gnu \
  engine/x86-conversions/plugin.cc -o $OUT/plugin.new
# Only a plugin that really changed gets a new date: check.py refuses object files that are older than it.
if cmp -s $OUT/plugin.new $OUT/plugin.so; then rm $OUT/plugin.new; else mv $OUT/plugin.new $OUT/plugin.so; fi
