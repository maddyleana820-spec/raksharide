#pragma once
#include "Arduino.h"
struct TinyGPSPlus { bool encode(char) { return false; }
  struct { bool isUpdated() { return false; } bool isValid() { return false; } unsigned long age() { return 0; } double lat() { return 0; } double lng() { return 0; } } location;
  struct { bool isValid() { return false; } double kmph() { return 0; } } speed;
  struct { bool isValid() { return false; } int hour() { return 0; } int minute() { return 0; } } time; };
