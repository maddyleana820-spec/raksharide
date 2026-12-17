#!/bin/sh
# Type-check the tracker sketch on a PC against minimal FAKE Arduino/ESP32 headers (hardware/test/stubs).
# This catches typos and type errors in OUR code. It does NOT prove the real libraries behave as the fakes assume,
# and it says nothing about timing, I2C, the relay, the modem, Bluetooth or the display. Real validation = bench test with the relay disconnected.
# It is checked twice: the default build, and with the optional Bluetooth proximity lock compiled in.
set -e
here=$(cd "$(dirname "$0")" && pwd)
tmp=$(mktemp -d)
cp "$here/../firmware/goldenhour_tracker/goldenhour_tracker.ino" "$tmp/sketch.cpp"
for flag in "-DGH_PROXIMITY_LOCK=0" "-DGH_PROXIMITY_LOCK=1"; do
  g++ -std=c++17 -fsyntax-only -Wall -Wextra -Wno-unused-parameter $flag -I"$here/stubs" -I"$here/../firmware/goldenhour_tracker" -x c++ "$tmp/sketch.cpp"
done
rm -rf "$tmp"
echo "sketch type-check OK (stub headers only; default build and GH_PROXIMITY_LOCK=1)"
