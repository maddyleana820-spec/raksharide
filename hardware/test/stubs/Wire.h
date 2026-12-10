#pragma once
#include "Arduino.h"
struct TwoWire { void begin(int, int) {} void beginTransmission(int) {} void write(int) {} int endTransmission(bool = true) { return 0; } int requestFrom(int, int) { return 0; } int read() { return 0; } };
extern TwoWire Wire;
