#pragma once
#include "Arduino.h"
struct WiFiClass { int status() { return 0; } void reconnect() {} void mode(int) {} void begin(const char*, const char*) {} };
extern WiFiClass WiFi;
